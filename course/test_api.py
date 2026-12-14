"""Administrator routes. The console owns the run lock and child process."""
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
from functools import lru_cache

from flask import Blueprint, abort, g, jsonify, request, send_from_directory

from preset_archive import read_record, write_record, runs
import resource_settings as settings
from web_native import native_request
from test_plan import BUDGETS, expand, presets
from test_runner import machine, new_run, record


@lru_cache(maxsize=1)
def baseline():
    path = Path(__file__).with_name("results") / "core120.json"
    if not path.is_file():
        return []
    return read_record(path)["cases"]["baseline"]["series"]["三轮中位数"]


COMMANDS = {
    "GET testing/catalog": "test-catalog",
    "POST testing/preview": "test-preview",
    "POST testing/run": "test-run",
    "GET testing/records": "test-records",
    "GET testing/records/<key>": "test-report",
    "POST testing/records/<key>/stop": "test-stop",
}


def install(app, store, archive, lock, current, register, static, cookie_name):
    # The newer console uses a central rule registry. On older releases the
    # blueprint performs the same native admin check after session validation.
    registry = Path(__file__).with_name("command_access.py").is_file()
    if registry:
        from command_access import ADMIN, ACCESS
        ADMIN.update(COMMANDS)
        ACCESS.update(dict.fromkeys(COMMANDS, "admin"))

    api = Blueprint("testing", __name__, url_prefix="/api/testing")

    @app.get("/assets/testing/<name>")
    def testing_asset(name):
        if name not in {"test_center.js", "test_center.css", "test_report.js"}:
            abort(404)
        return send_from_directory(static, name)

    @api.before_request
    def admin():
        if not registry:
            native_request("admin", request.cookies.get(cookie_name(), ""))
        if g.user["role"] != "admin":
            abort(403)

    def running():
        child = current()
        return child[1] if child and child[2].poll() is None else None

    def folder(key):
        if not re.fullmatch(r"matrix-[a-z0-9_]+", key) or not (archive/key/"plan.json").is_file():
            abort(404)
        return archive/key

    def status(path):
        result = record(path)
        result["stopping"] = (path/"cancel").exists() and result["status"] == "running"
        if result["status"] == "running" and running() != path:
            result.update(status="interrupted", error="执行进程已退出，保留已完成的轮次。")
        return result

    @api.get("/catalog")
    def catalog():
        return jsonify(templates=presets(), budgets=BUDGETS, hardware=machine(),
                       ranges=settings.RANGES, choices=settings.VALUES,
                       baseline=baseline())

    @api.post("/preview", defaults={"action": "preview"})
    @api.post("/run", defaults={"action": "run"})
    def plan_request(action):
        if not request.content_length or request.content_length > 65536:
            abort(413)
        try:
            plan = request.get_json(silent=True)
            matrix = expand(plan, machine())
        except (ValueError, RecursionError, TypeError, OverflowError) as exc:
            return jsonify(error=str(exc)), 400
        if action == "preview":
            return jsonify(matrix)
        with lock:
            if running() is not None:
                return jsonify(error="已有测试运行中，请先停止或等待完成。"), 409
            path = new_run(archive, plan)
            script = Path(__file__).with_name("test_runner.py")
            env = {k: v for k, v in os.environ.items() if not k.startswith(("TILEFLOW_", "IMAGE_LAB_"))}
            with (path / "check.log").open("wb") as log:
                proc = subprocess.Popen([sys.executable, "-u", str(script), str(path)], env=env,
                                        stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
            register(("matrix", path, proc))
            return jsonify(record(path)), 202

    @api.get("/records")
    def records():
        active = running()
        return jsonify(active=active.name if active else None, records=[
            status(p) for p in runs(archive) if p.name.startswith("matrix-") and (p/"status.json").exists()])

    @api.get("/records/<key>")
    def report(key):
        path = folder(key)
        return jsonify(status=status(path), plan=read_record(path/"plan.json"),
                       report=settings.read_json(path/"report.json"))

    @api.post("/records/<key>/stop")
    def stop(key):
        with lock:
            path = folder(key)
            if running() != path:
                abort(409)
            (path/"cancel").touch()
            return jsonify(stopping=True), 202

    @app.before_request
    def snapshot_recommendation():
        key = request.headers.get("X-Test-Run")
        if not key or request.method != "POST" or request.endpoint != "system_preferences":
            return
        if g.user["role"] != "admin":
            abort(403)
        path = folder(key)
        data = settings.read_json(path/"report.json", {})
        chosen = data.get("analysis", {}).get("recommendation")
        if status(path)["status"] != "passed" or not chosen or data.get("id") != key:
            abort(409)
        candidate = data["matrix"]["rows"][chosen-1]["settings"]
        candidate["manual"].pop("disk", None)
        if request.get_json() != candidate:
            abort(400)
        # Already under resource_api's exclusive settings lock. Keep the old
        # configuration before the existing validation and safe handoff.
        before = dict(saved=settings.read_json(store/"resources.json"),
                      effective=json.loads(os.getenv("TILEFLOW_HARDWARE", "{}")))
        write_record(path / f"before-{time.time_ns()}.json", before)

    app.register_blueprint(api)
