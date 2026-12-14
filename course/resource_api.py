"""Administrator-only resource settings and scoped disk inventory."""

import fcntl
import json
import os
import re
from contextlib import closing
from flask import abort, g, jsonify, request

import cluster_driver
import disk_budget
from memory_manager import atomic_text, MIB
from resource_settings import read_json, validate
from storage_view import snapshot

def install(app, store, connect, active_test):
    def hardware():
        result = json.loads(os.getenv("TILEFLOW_HARDWARE", "{}"))
        disk = store / "disk.img"
        if disk.exists():
            result["disk"] = disk.stat().st_size // MIB
        return result

    @app.before_request
    def protect_changes():
        if request.method != "POST" or not os.getenv("TILEFLOW_MANAGED"):
            return
        # Multiple uploads can proceed together. Reconfiguration must see a
        # quiescent system and excludes new submissions until the next exec.
        g.maintenance = (store / "settings.lock").open("a")
        flags = fcntl.LOCK_EX if request.endpoint in ("system_preferences","capacity") else fcntl.LOCK_SH
        try:
            fcntl.flock(g.maintenance, flags | fcntl.LOCK_NB)
        except BlockingIOError:
            return jsonify(error="settings_busy"), 409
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

    @app.route("/api/settings/system", methods=["GET", "POST"])
    def system_preferences():
        if g.user["role"] != "admin":
            abort(403)
        limits = json.loads(os.getenv("TILEFLOW_LIMITS", "{}"))
        if request.method == "GET":
            saved = read_json(store / "resources.json")
            return jsonify(
                settings=saved,
                limits=limits,
                effective=hardware(),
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
        inventory=snapshot(g.user["name"], g.user["role"] == "admin")
        if inventory["disk"]:
            inventory["disk"]["recommendation"]=disk_budget.initial(store)
        return jsonify(inventory)

    @app.get("/api/storage/<key>/<filename>")
    def allocation(key, filename):
        from image_store import fs
        if g.user["role"]!="admin":
            abort(403)
        if not re.fullmatch("[0-9a-f]{32}",key) or not re.fullmatch(r"[a-zA-Z0-9_.-]{1,63}",filename) or filename in (".",".."):
            abort(404)
        version,inode,length,*chain=map(int,fs("allocation",f"/{key}/{filename}").split())
        return jsonify(generation=version,inode=inode,length=length,chain=chain)
