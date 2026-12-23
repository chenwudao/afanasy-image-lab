"""Administrator routes. The console owns the run lock and child process."""
import fcntl
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time

from flask import Blueprint, abort, g, jsonify, request, send_from_directory

import replays
from check_catalog import PRESETS, directory, GROUPS
from cluster_driver import live_hardware
from preset_archive import read_record, write_record, runs
import resource_settings as settings
from test_plan import ENUM, BUDGETS, expand, presets
from test_runner import machine, new_run, record


def install(app, store, archive, lock, current, register, static):
    api = Blueprint("testing", __name__, url_prefix="/api/testing")

    @app.get("/assets/testing/<name>")
    def testing_asset(name):
        if name not in {"test_center.js", "test_center.css", "test_report.js", "observer.html", "observer.js", "playback.js", "observer.css", "verification.js", "favicon.svg"}:
            abort(404)
        return send_from_directory(static, name)

    @api.before_request
    def admin():
        if g.user["role"] != "admin":
            abort(403)

    def running():
        child = current()
        return child[1] if child and child[2].poll() is None else None

    def folder(key, *, include_deleted=False):
        if (not re.fullmatch(r"matrix-[a-z0-9_]+", key) or (archive/key).is_symlink()
                or not (archive/key/"plan.json").is_file()):
            abort(404)
        if not include_deleted and (archive/key/"record.deleted").exists():
            abort(404)
        return archive/key

    def status(path):
        result = record(path)
        plan = read_record(path / "plan.json")
        code = replays.category(plan)
        if result["status"]=="running":
            result["elapsed_s"]=round(max(0, time.time()-result["created"]), 2)
        result["category"] = code
        result["categoryName"] = next((p["plan"]["name"] for p in presets() if p["code"] == code), "自定义与多因素")
        if code=="special":
            result.update(categoryName=PRESETS[plan["special"]][0], special=plan["special"])
            if not result.get("replay") and result["status"]=="passed":
                result["replay"]=replays.entry(path)
        result["operator"] = settings.read_json(path / "operator.json", {}).get("operator", "未记录")
        result["caseSelected"] = replays.selected(path)
        result["stopping"] = (path/"cancel").exists() and result["status"] == "running"
        if result["status"] == "running" and running() != path:
            result.update(status="interrupted", error="执行进程已退出，保留已完成的轮次。")
        return result

    @api.get("/catalog")
    def catalog():
        templates = presets()
        for item in templates:
            item["defaultChecks"] = GROUPS.get(item["code"], ())
            for field in ("plan", "baseline"):
                if field in item:
                    item[field]["category"] = item["code"]
                    if not item.get("core"):
                        item[field]["checks"] = []
        groups = directory(templates)
        hidden = replays.removed(archive, "presets")
        return jsonify(workspaceVersion=4, templates=templates,
                       groups=[g for g in groups if g["code"] not in hidden],
                       deleted=[g for g in groups if g["code"] in hidden], budgets=BUDGETS, hardware=machine(),
                       ranges=settings.RANGES, choices=settings.VALUES,
                       datasets=ENUM["dataset"], operationWeights=True)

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
        return launch(plan)

    def launch(plan):
        with lock:
            if running() is not None:
                return jsonify(error="已有测试运行中，请先停止或等待完成。"), 409
            path = new_run(archive, plan, g.user["name"])
            script = Path(__file__).with_name("test_runner.py")
            env = {k: v for k, v in os.environ.items() if not k.startswith(("TILEFLOW_", "IMAGE_LAB_"))}
            with (path / "check.log").open("wb") as log:
                # The runner inherits stdout and its lock even if the web process restarts.
                fcntl.flock(log, fcntl.LOCK_EX)
                proc = subprocess.Popen([sys.executable, "-u", str(script), str(path)], env=env,
                                        stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
            register(("matrix", path, proc))
            return jsonify(record(path)), 202

    @api.get("/records")
    def records():
        active = running()
        history = [status(p) for p in runs(archive)
                   if p.name.startswith("matrix-") and not (p/"record.deleted").exists() and (p/"status.json").is_file() and (p/"plan.json").is_file()
                   and not p.is_symlink()]
        return jsonify(active=active.name if active else None,
                       records=sorted(history, key=lambda item: item["created"], reverse=True))

    @api.get("/samples/<name>")
    def sample_image(name):
        from dataset_catalog import ROOT, datasets, sources
        if name in sources():
            return send_from_directory(ROOT, sources()[name]["name"])
        if name in datasets()["SIPI70-v1"]:
            return send_from_directory(ROOT, name)
        abort(404)

    @api.get("/records/<key>/previews/<digest>")
    def result_preview(key, digest):
        if not re.fullmatch("[0-9a-f]{64}", digest):
            abort(404)
        if key.startswith("example-"):
            image = replays.preview(archive, key, digest)
            if not image:
                abort(404)
            return image, 200, {"Content-Type": "image/jpeg", "Cache-Control": "private, no-cache"}
        return send_from_directory(folder(key, include_deleted=True)/"previews", digest+".jpg", mimetype="image/jpeg")

    @api.get("/records/<key>/watch")
    def watch(key):
        path = folder(key)
        state=status(path)
        verification=settings.read_json(path / "verification.json")
        if state["status"]=="running" and verification and "started" in verification:
            verification["elapsedMs"]=max(0, round(1000*(time.time()-verification["started"])))
        return jsonify(status=state, live=settings.read_json(path / "live.json"), verification=verification)

    @api.get("/records/<key>")
    def report(key):
        path = folder(key)
        return jsonify(status=status(path), plan=read_record(path/"plan.json"),
                       report=settings.read_json(path/"report.json"))

    @api.post("/records/<key>/case")
    @api.post("/records/<key>/unlist")
    def curate(key):
        with lock:
            path = folder(key)
            try:
                replays.select_case(path, request.path.endswith("/case"))
            except ValueError as exc:
                return jsonify(error=str(exc)), 409
            return jsonify(caseSelected=replays.selected(path))

    @api.post("/<kind>/<key>/delete")
    @api.post("/<kind>/<key>/restore")
    def change_library(kind, key):
        restore = request.path.endswith("/restore")
        with lock:
            # Packaged resources belong to the installation. Only change this instance's catalog.
            if kind == "presets" or (kind == "replays" and key.startswith("example-")):
                keys = ({g["code"] for g in directory(presets())} if kind == "presets"
                        else {c["id"] for c in replays.developer_cases()})
                if key not in keys:
                    abort(404)
                marker = archive / ".removed" / kind / key
                if restore:
                    marker.unlink(missing_ok=True)
                else:
                    marker.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                    marker.touch(exist_ok=True)
                return jsonify(deleted=not restore)
            if restore or kind not in ("records", "replays"):
                abort(404)
            path = folder(key, include_deleted=kind=="replays")
            if path == running():
                return jsonify(error="测试仍在运行，请先停止并等待退出。"), 409
            if not (path/"status.json").is_file() or not (path/"check.log").is_file():
                abort(404)
            with (path/"check.log").open("rb") as log:
                try:
                    fcntl.flock(log, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    return jsonify(error="测试进程仍在写入，请稍后再试。"), 409
            # An offline replay and its record share one immutable report and preview directory.
            marker = path/"record.deleted"
            selected = replays.selected(path)
            expected = (request.get_json(silent=True) or {})
            if isinstance(expected, dict) and "keepOther" in expected:
                keep = selected if kind == "records" else not marker.exists()
                if expected["keepOther"] != keep:
                    return jsonify(error="关联记录已变化，请刷新后重新确认。"), 409
            if kind == "records" and selected:
                marker.touch()
            elif kind == "replays" and not selected:
                abort(404)
            elif kind == "replays" and not marker.exists():
                replays.select_case(path, False)
            else:
                shutil.rmtree(path)
            return jsonify(deleted=True)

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
                      effective=live_hardware(store))
        write_record(path / f"before-{time.time_ns()}.json", before)

    app.register_blueprint(api)
