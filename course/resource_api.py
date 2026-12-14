"""Administrator-only resource settings and scoped disk inventory."""

import fcntl
import json
import os
import re
import secrets
from contextlib import closing
from flask import abort, g, jsonify, request

import cluster_driver
import disk_budget
import disk_vault
from memory_manager import atomic_text, MIB
from resource_settings import read_json, validate, worker_limit
from resource_router import Resources
from storage_view import snapshot

def install(app, store, connect, active_test, pool=None):
    disk_vault.install(app, store, connect, active_test, pool)

    def hardware():
        result = cluster_driver.live_hardware(store)
        if pool is not None:
            cache = pool.snapshot()
            result.update(pool=cache["capacity"]//MIB, poolUser=cache["owner_capacity"]//MIB)
        disk = store / "disk.img"
        if disk.exists():
            result["disk"] = disk.stat().st_size // MIB
        return result

    @app.before_request
    def protect_changes():
        if request.method != "POST":
            return
        # Multiple uploads can proceed together. Reconfiguration must see a
        # quiescent system and excludes new submissions until the next exec.
        g.maintenance = (store / "settings.lock").open("a")
        exclusive = request.endpoint in ("system_preferences","capacity","resize_workers") or (
            request.endpoint=="vault_action" and request.view_args["action"]=="restore")
        flags = fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH
        try:
            fcntl.flock(g.maintenance, flags | fcntl.LOCK_NB)
        except BlockingIOError:
            return jsonify(error="settings_busy"), 409
        if (store / "workers.pending").exists() and (exclusive or request.endpoint in ("hold_worker","set_goal","set_slots")):
            return jsonify(error="workers_pending"), 409
        if (store / "resources.pending").exists():
            return jsonify(error="settings_pending"), 409

    @app.teardown_request
    def release_change_lock(_error):
        lock = g.pop("maintenance", None)
        if lock:
            lock.close()

    @app.route("/api/capacity",methods=["GET","POST"])
    def capacity():
        if g.user["role"]!="admin":
            abort(403)
        with closing(connect()) as db, db:
            state=disk_budget.pending(db,store)
            if request.method=="GET":
                return jsonify(state)
            body=request.get_json()
            if not isinstance(body,dict):
                abort(400)
            if not state and body.get("action")=="recommend":
                current=(store/"disk.img").stat().st_size//MIB
                target=disk_budget.initial(store)
                if target<=current:
                    abort(409)
                db.execute("INSERT OR REPLACE INTO request_origin VALUES(1,?)",(current*256,))
                db.execute("INSERT OR REPLACE INTO disk_request VALUES(1,?,0)",(target,))
                return jsonify(disk_budget.pending(db,store))
            if not state:
                abort(409)
            if body.get("action")=="decline":
                db.execute("DELETE FROM disk_request")
                return jsonify(ok=True)
            if body.get("action")!="approve" or body.get("target")!=state["target"] or not state["allowed"]:
                abort(409)
            if not os.getenv("TILEFLOW_MANAGED") or (store/"cpu-fallback").exists():
                abort(409)
            desired=read_json(store/"resources.json",dict(mode="auto",manual={},goal="balanced"))
            desired["approved_disk"]=state["target"]
            if "disk" in desired["manual"]:
                desired["manual"]["disk"]=state["target"]
            return schedule(desired)

    @app.post("/api/workers/resize")
    def resize_workers():
        if g.user["role"] != "admin":
            abort(403)
        data = request.get_json(silent=True)
        limits = json.loads(os.getenv("TILEFLOW_LIMITS", "{}"))
        if not limits or (store / "cpu-fallback").exists():
            return jsonify(error="maintenance_required"), 409
        if not isinstance(data, dict) or type(data.get("workers")) is not int:
            return jsonify(error="invalid_workers"), 400
        target = data["workers"]
        actual = hardware()
        if type(data.get("previous")) is not int or data["previous"] != actual["workers"]:
            return jsonify(error="workers_changed"), 409
        limits["available"] = Resources().sample()[0]["headroom"] // MIB
        cap = worker_limit(limits, actual.get("memory") or 768)
        if not 1 <= target <= 4096 or (target > actual["workers"] and target > cap):
            return jsonify(error="worker_budget", limit=cap), 400
        if active_test():
            return jsonify(error="settings_busy"), 409
        token = secrets.token_hex(12)
        atomic_text(store / "workers.pending", json.dumps(dict(token=token, workers=target)))
        return jsonify(token=token), 202

    @app.route("/api/settings/system", methods=["GET", "POST"])
    def system_preferences():
        if g.user["role"] != "admin":
            abort(403)
        limits = json.loads(os.getenv("TILEFLOW_LIMITS", "{}"))
        if limits:
            state, _ = Resources().sample()
            limits["available"] = state["headroom"] // MIB
            limits["workers"] = worker_limit(limits)
        if request.method == "GET":
            saved = read_json(store / "resources.json")
            return jsonify(
                settings=saved,
                limits=limits,
                effective=hardware(),
                resize=read_json(store / "workers.result"),
                resizing=(store / "workers.pending").exists(),
                mode=os.getenv("TILEFLOW_RESOURCE_MODE", "manual"),
                pending=(store / "resources.pending").exists(),
                managed=bool(limits),
                last=read_json(store / "resources-result.json"),
                goal=(
                    (store / "route-goal").read_text().strip()
                    if (store / "route-goal").exists()
                    else "balanced"
                ),
            )
        if not limits or (store / "cpu-fallback").exists():
            return jsonify(error="maintenance_required"), 409
        try:
            if request.content_length and request.content_length > 16384:
                return jsonify(error="invalid_policy"), 413
            desired = validate(request.get_json(silent=True), limits)
        except ValueError as exc:
            return jsonify(error=str(exc)), 400
        return schedule(desired)

    def schedule(desired):
        jobs = cluster_driver.jobs()
        if jobs is None:
            abort(503)
        with closing(connect()) as db:
            handoff = db.execute("SELECT 1 FROM submissions WHERE native_id IS NULL LIMIT 1").fetchone()
            paused = db.execute("SELECT 1 FROM paused_jobs LIMIT 1").fetchone()
        if (
            active_test()
            or handoff
            or paused
            or any(
                not set(j.get("state", "").split()).intersection({"DON", "ERR", "OFF"})
                or "RUN" in j.get("state", "").split()
                for j in jobs
                if j.get("name", "").startswith("Image ")
            )
        ):
            return jsonify(error="settings_busy"), 409
        atomic_text(store / "resources.pending", json.dumps(desired))
        return jsonify(pending=True), 202

    @app.get("/api/storage")
    def storage():
        admin = g.user["role"] == "admin"
        owner = request.args.get("owner", g.user["name"])
        accounts = [g.user["name"]]
        if admin:
            with closing(connect()) as db:
                accounts = [r[0] for r in db.execute("SELECT name FROM users ORDER BY name")]
        if owner not in accounts:
            abort(404 if admin else 403)
        inventory=snapshot(owner, admin, accounts)
        inventory.update(accounts=accounts, file_owner=owner)
        if inventory["disk"]:
            inventory["disk"]["recommendation"]=disk_budget.initial(store)
        return jsonify(inventory)

    @app.get("/api/storage/<key>/<filename>")
    def allocation(key, filename):
        from image_store import fs
        if g.user["role"]!="admin":
            abort(403)
        if key=="inode" and re.fullmatch(r"[0-9]{1,10}",filename):
            volume = snapshot("",True,[])
            generation = request.args.get("generation", type=int)
            if generation != volume["disk"]["generation"]:
                abort(409)
            pending = [("", n) for n in volume["roots"]]
            while pending:
                parent, node = pending.pop()
                path = parent + "/" + node["name"]
                if node["kind"] == 2 and node["inode"] == int(filename):
                    version,inode,length,*chain=map(int,fs("allocation",path).split())
                    if version!=generation or inode!=node["inode"] or length!=node["size"]:
                        abort(409)
                    return jsonify(generation=version,inode=inode,length=length,chain=chain)
                pending.extend((path,c) for c in node.get("children",[]))
            abort(404)
        if not re.fullmatch("[0-9a-f]{32}",key) or not re.fullmatch(r"[a-zA-Z0-9_.-]{1,63}",filename) or filename in (".",".."):
            abort(404)
        version,inode,length,*chain=map(int,fs("allocation",f"/{key}/{filename}").split())
        return jsonify(generation=version,inode=inode,length=length,chain=chain)
