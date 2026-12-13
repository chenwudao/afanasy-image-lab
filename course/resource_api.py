"""Server-wide settings and separate per-owner limits for authenticated HTTP clients."""

import fcntl
import json
import os
from contextlib import closing
from flask import abort, g, jsonify, request

import cluster_driver
from memory_manager import atomic_text, MIB
from resource_settings import read_json, validate
from storage_view import snapshot

PERSONAL_AUTO = dict(mode="auto", manual={})


def preferences(db, name):
    value = db.execute("SELECT value FROM placement_preferences WHERE owner=?", (name,)).fetchone()
    return json.loads(value[0]) if value else PERSONAL_AUTO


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
        flags = fcntl.LOCK_EX if request.endpoint == "system_preferences" else fcntl.LOCK_SH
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

    @app.route("/api/settings/me", methods=["GET", "POST"])
    def own_preferences():
        cap = hardware().get("configured_workers", 1)
        with closing(connect()) as db, db:
            if request.method == "GET":
                return jsonify(
                    settings=preferences(db, g.user["name"]),
                    workers=cap,
                    fixed_layout=bool(
                        read_json(store / "resources.json", {}).get("manual", {}).get("layout")
                        or os.getenv("TILEFLOW_GRID")
                    ),
                )
            try:
                choice = validate(request.get_json(silent=True), dict(workers=cap), personal=True)
            except ValueError as exc:
                return jsonify(error=str(exc)), 400
            if choice["manual"].get("layout") and (
                read_json(store / "resources.json", {}).get("manual", {}).get("layout")
                or os.getenv("TILEFLOW_GRID")
            ):
                return jsonify(error="layout_locked"), 409
            db.execute(
                "INSERT OR REPLACE INTO placement_preferences VALUES(?,?)",
                (g.user["name"], json.dumps(choice)),
            )
            return jsonify(settings=choice)

    @app.get("/api/storage")
    def storage():
        return jsonify(snapshot(g.user["name"], g.user["role"] == "admin"))
