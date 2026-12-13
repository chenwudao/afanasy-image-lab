"""Authenticated single-machine web console for the image_tile service."""
import argparse
import getpass
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import subprocess
import sys
import tempfile
from threading import Lock, Thread
from queue import Queue
import time
from contextlib import closing, ExitStack
from collections import Counter

# Apply the upload pixel limit before OpenCV initializes its decoder.
os.environ.setdefault("OPENCV_IO_MAX_IMAGE_PIXELS", str(16 * 1024 * 1024))
import cv2
import numpy as np
from flask import Flask, Response, abort, g, jsonify, request, send_from_directory
from werkzeug.exceptions import NotFound, default_exceptions
from werkzeug.security import generate_password_hash

from cluster_driver import POLICIES
import cluster_driver as driver
from control import directory, read_events, terminate_attempt
from image_job import submit_encoded
from resource_router import GOALS, current_goal, goal_capacity, cpu_capacity
from online_calibration import Calibration
import resource_api
from resource_settings import read_json
from placement import decide
from memory_manager import Admission, SourcePool, workspace_bytes, atomic_text
from submit import OPERATIONS, RegistrationUnconfirmed, dispatch_prepared
from image_store import names, read, fs, stream_file
from web_native import AccessError, native_request
from preset_checks import DATASET, PRESETS, PRESET_SAMPLES, SAMPLES, sample
from preset_archive import read_record, runs
import replays

BROWSER = Path(__file__).resolve().parents[1] / "afanasy/browser"
STATIC = BROWSER / "image_lab"
COOKIE = "image_lab_session"


def connect():
    default = Path(os.environ["IMAGE_LAB_ROOT"]) / "web.sqlite"
    db = sqlite3.connect(os.environ.get("IMAGE_LAB_AUTH_DB", default), timeout=10)
    db.row_factory = sqlite3.Row
    return db


def initialize(bootstrap=False):
    Path(os.environ["IMAGE_LAB_ROOT"]).mkdir(parents=True,exist_ok=True,mode=0o700)
    with closing(connect()) as db, db:
        db.executescript("""
            CREATE TABLE IF NOT EXISTS users(name TEXT PRIMARY KEY, password TEXT NOT NULL,
                role TEXT NOT NULL CHECK(role IN ('user','admin')));
            CREATE TABLE IF NOT EXISTS urgent_requests(owner TEXT NOT NULL, received INTEGER NOT NULL);
            CREATE INDEX IF NOT EXISTS urgent_requests_time ON urgent_requests(received);
            CREATE TABLE IF NOT EXISTS upload_budget(
                job_key TEXT PRIMARY KEY, owner TEXT NOT NULL, original_bytes INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS placement_preferences(owner TEXT PRIMARY KEY,value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS job_routes(job_key TEXT PRIMARY KEY, decision TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS paused_jobs(job_key TEXT PRIMARY KEY);
            CREATE TABLE IF NOT EXISTS removed_jobs(job_key TEXT PRIMARY KEY,owner TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS submissions(
                owner TEXT NOT NULL, request_id TEXT NOT NULL, fingerprint TEXT NOT NULL,
                job_key TEXT UNIQUE NOT NULL, side INTEGER NOT NULL, native_id INTEGER,
                PRIMARY KEY(owner, request_id));
            CREATE TABLE IF NOT EXISTS download_audit(admin TEXT NOT NULL, job_key TEXT NOT NULL, accessed INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS sessions(token TEXT PRIMARY KEY, name TEXT NOT NULL, expires INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS setup(id INTEGER PRIMARY KEY, token TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS invites(token TEXT PRIMARY KEY, expires INTEGER NOT NULL);
        """)
        db.execute("BEGIN IMMEDIATE")
        if bootstrap and not db.execute("SELECT 1 FROM users LIMIT 1").fetchone():
            prepare_setup(db)


def initialize_demo(managers, users):
    """Provision a fresh demo once. Ordinary stores and existing passwords are protected."""
    initialize()
    with closing(connect()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("CREATE TABLE IF NOT EXISTS demo_config(id INTEGER PRIMARY KEY, managers INTEGER, users INTEGER)")
        config = db.execute("SELECT managers,users FROM demo_config WHERE id=1").fetchone()
        if config:
            if tuple(config) != (managers,users):
                raise ValueError("Existing demo uses --managers %d --users %d" % tuple(config))
            return
        if db.execute("SELECT 1 FROM users LIMIT 1").fetchone():
            raise ValueError("Refusing to seed demo accounts in an existing account database")
        for prefix, count, role in (("manager",managers,"admin"),("user",users,"user")):
            for number in range(1,count+1):
                hashed = generate_password_hash("123456", method="pbkdf2:sha256:600000")
                db.execute("INSERT INTO users VALUES(?,?,?)", (prefix+str(number),hashed,role))
        db.execute("INSERT INTO demo_config VALUES(1,?,?)", (managers,users))


def prepare_setup(db):
    token = secrets.token_urlsafe(24)
    path = Path(os.environ["IMAGE_LAB_ROOT"]) / "setup-code"
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as f:
        f.write(token + "\n")
    os.replace(f.name, path)
    db.execute("INSERT OR REPLACE INTO setup VALUES(1,?)", (digest(token),))
    for name, role in (("manager", "admin"), ("user", "user")):
        db.execute("INSERT OR REPLACE INTO users VALUES(?,?,?)", (name, "", role))
    db.execute("DELETE FROM sessions WHERE name IN ('manager','user')")
    db.execute("DELETE FROM invites")


def account(name, password, role):
    if not re.fullmatch(r"[\w.-]{1,64}", name) or not password or role not in ("user", "admin"):
        raise ValueError("invalid account")
    initialize()
    with closing(connect()) as db, db:
        db.execute("INSERT OR REPLACE INTO users VALUES(?,?,?)",
                   (name, generate_password_hash(password, method="pbkdf2:sha256:600000"), role))
        db.execute("DELETE FROM sessions WHERE name=?", (name,))


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def manifest(key):
    if not re.fullmatch("[0-9a-f]{32}", key):
        abort(404)
    try:
        lines = native_request("manifest", request.cookies.get(COOKIE, ""), key=key).decode().split("\n", 1)
    except AccessError as error:
        abort(error.status)
    fields = lines[0].split()
    identity = json.loads(lines[1]) if len(lines) > 1 and lines[1].strip() else {}
    width, height, side = map(int, fields[:3])
    grid=dict(grid_x=int(fields[5]),grid_y=int(fields[6])) if len(fields)==7 else {}
    return dict(**grid,key=key, owner=identity.get("owner"), filename=identity.get("filename") or key,
                width=width, height=height, side=side, operation=fields[3],
                priority=fields[4] if len(fields)>4 else "normal")


def encoded_image(rgb):
    ok, buf = cv2.imencode(".png", cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR))
    if not ok:
        abort(500)
    return Response(buf.tobytes(), mimetype="image/png")


def reserve_urgent(owner, limit, now):
    with closing(connect()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        return charge_urgent(db, owner, limit, now)


def charge_urgent(db, owner, limit, now):
    db.execute("DELETE FROM urgent_requests WHERE received <= ?", (now - 60,))
    count = db.execute("SELECT count(*) FROM urgent_requests WHERE owner=?", (owner,)).fetchone()[0]
    if count >= limit:
        return False
    db.execute("INSERT INTO urgent_requests VALUES (?, ?)", (owner, now))
    return True


def create_app(*, urgent_limit=4, recovery=None):
    tile_side = int(os.getenv("IMAGE_LAB_TILE_SIDE", "64"))
    if not 1 <= tile_side <= 4096:
        raise ValueError("IMAGE_LAB_TILE_SIDE must be in 1..4096")
    initialize(bootstrap=True)
    app = Flask(__name__, static_folder=None)
    app.config["MAX_CONTENT_LENGTH"] = 16 * 1024 * 1024
    max_active = int(os.getenv("IMAGE_LAB_MAX_ACTIVE", "32"))
    owner_active = int(os.getenv("IMAGE_LAB_OWNER_ACTIVE", "0"))
    max_bytes = int(os.getenv("IMAGE_LAB_USER_UPLOAD_BYTES", "0"))
    if min(max_active,owner_active,max_bytes)<0:
        raise ValueError("admission limits must be nonnegative")
    store = Path(os.environ["IMAGE_LAB_ROOT"])
    pool = SourcePool(int(os.getenv("TILEFLOW_POOL_BYTES","0")),int(os.getenv("TILEFLOW_POOL_USER","0")))
    if os.getenv("TILEFLOW_POOL") and pool.capacity:
        pool.start(os.environ["TILEFLOW_POOL"])
    budget = Admission(int(os.getenv("TILEFLOW_BUDGET","0")),int(os.getenv("TILEFLOW_USER_BUDGET","0")),pool)
    calibration=Calibration(store) if os.getenv("TILEFLOW_ONLINE") else None
    lifecycle_lock = Lock()
    run_lock = Lock()
    queue_lock = Lock()
    queue_cache = {}
    worker_lock = Lock()
    worker_events = {}
    current_run = None
    archive = Path(os.environ["IMAGE_LAB_ROOT"]).resolve() / "preset-runs"

    def run_summary(folder):
        status = "archived"
        elapsed = None
        if current_run is not None and current_run[1] == folder:
            code = current_run[2].poll()
            status = "running" if code is None else "passed" if code == 0 else "failed"
        elif (folder / "status.json").is_file():
            status = read_record(folder / "status.json")["status"]
        if status in ("passed","failed") and (folder/"status.json").is_file():
            elapsed = read_record(folder/"status.json").get("elapsed_s")
        return dict(id=folder.name, preset=folder.name.split("-", 1)[0], status=status, elapsed_s=elapsed,
                    updated_ms=(folder / "check.log").stat().st_mtime_ns // 1_000_000)

    def preset_status(selected=None):
        history = [run_summary(folder) for folder in runs(archive)]
        run = next((item for item in history if selected is None or item["id"] == selected), None)
        if run is None:
            return None
        folder = archive / run["id"]
        with (folder / "check.log").open("rb") as log:
            log.seek(max(0, log.seek(0, os.SEEK_END) - 16000))
            evidence = log.read().decode("utf-8", errors="replace")
        files = [name for name in ("result.png", "report.json", "check.log")
                 if run["status"] != "running" and (folder / name).is_file()]
        report = folder / "evidence.json"
        return dict(run, log=evidence, files=files, history=history,
                    evidence=read_record(report) if report.is_file() else None,
                    active=any(item["status"] == "running" for item in history))

    def test_records(key=None):
        pattern = f"{key}.json" if key else "*.json"
        for folder in runs(archive):
            for path in (folder / "jobs").glob(pattern):
                record = read_record(path)
                runtime = (folder / record["root"]).resolve()
                if runtime.is_relative_to(folder) and (runtime / "disk.img").is_file():
                    yield record, runtime

    def public_test_job(record):
        info = {name: value for name, value in record.items() if name != "root"}
        info["filename"] = info["filename"] or f'{info["width"]}×{info["height"]}  作业 #{info["id"]}'
        info["trial"] = Path(record["root"]).name
        info["preset"] = record["run_id"].split("-", 1)[0]
        return info

    def job_for_session(key):
        if not re.fullmatch("[0-9a-f]{32}", key):
            abort(404)
        test = next(test_records(key), None) if g.user["role"] == "admin" else None
        if test:
            record, runtime = test
            return public_test_job(record), runtime
        return manifest(key), None

    @app.before_request
    def authorize():
        if (store/"trim-pool").exists():
            pool.trim()
            (store/"trim-pool").unlink(missing_ok=True)
        if request.host.split(":")[0] not in ("localhost","127.0.0.1"):
            abort(400)
        if request.method == "POST":
            if request.headers.get("X-Image-Lab") != "1" or request.headers.get("Origin",request.host_url.rstrip("/")) != request.host_url.rstrip("/"):
                abort(403)
        if request.path.startswith("/api/") and request.path not in ("/api/login", "/api/setup", "/api/register"):
            token = request.cookies.get(COOKIE,"")
            admin_endpoints = {"invite", "presets", "preset_sample", "start_preset", "latest_preset",
                               "replay_catalog", "replay_data",
                               "preset_file", "workers", "queue", "manual_demo", "terminate", "set_slots", "scheduler", "memory_status", "service_history","set_goal","performance_results"}
            operation = "admin" if request.endpoint in admin_endpoints else "session"
            g.user = json.loads(native_request(operation, token))

    resource_api.install(app,store,connect,lambda: current_run is not None and current_run[2].poll() is None)

    @app.errorhandler(subprocess.CalledProcessError)
    def storage_failure(error):
        return jsonify(error="storage_unavailable"),503

    @app.errorhandler(AccessError)
    def native_error(error):
        return default_exceptions[error.status]()

    @app.after_request
    def headers(response):
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Content-Security-Policy"] = "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self'; frame-ancestors 'none'; form-action 'self'"
        return response

    @app.get("/")
    def page():
        return send_from_directory(STATIC, "index.html")

    @app.get("/assets/<name>")
    def assets(name):
        if name in ("common.js","tasks.js","style.css"):
            return send_from_directory(BROWSER, name)
        if name in ("console.js","console.css","timeline.js","worker_panel.js","memory.js","performance.js","control_panel.js","control_panel.css","replay.js","studio.css"):
            return send_from_directory(STATIC, name)
        abort(404)

    @app.route("/api/setup", methods=["GET", "POST"])
    def setup_accounts():
        with closing(connect()) as db, db:
            if request.method == "GET":
                if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='demo_config'").fetchone():
                    demo = db.execute("SELECT managers,users FROM demo_config WHERE id=1").fetchone()
                    if demo:
                        return jsonify(pending=False,demo=dict(demo))
                return jsonify(pending=bool(db.execute("SELECT 1 FROM setup").fetchone()))
            body = request.get_json()
            if not isinstance(body, dict) or not all(isinstance(body.get(k), str) and body[k]
                    for k in ("code", "manager", "user")):
                abort(400)
            db.execute("BEGIN IMMEDIATE")
            if not db.execute("DELETE FROM setup WHERE token=?", (digest(body["code"]),)).rowcount:
                abort(403)
            for name in ("manager", "user"):
                db.execute("UPDATE users SET password=? WHERE name=?",
                           (generate_password_hash(body[name], method="pbkdf2:sha256:600000"), name))
                db.execute("DELETE FROM sessions WHERE name=?", (name,))
        return jsonify(ok=True)

    @app.post("/api/invite")
    def invite():
        token = secrets.token_urlsafe(24)
        with closing(connect()) as db, db:
            db.execute("DELETE FROM invites WHERE expires<=?", (int(time.time()),))
            db.execute("INSERT INTO invites VALUES(?,?)", (digest(token), int(time.time()) + 3600))
        return jsonify(code=token)

    @app.post("/api/register")
    def register():
        body = request.get_json()
        if not isinstance(body, dict):
            abort(400)
        name, password, role = (body.get(k) for k in ("name", "password", "role"))
        if not isinstance(name, str) or not re.fullmatch(r"[\w.-]{1,64}", name) or not isinstance(password, str) or not password or role not in ("admin", "user"):
            abort(400)
        with closing(connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT 1 FROM setup").fetchone():
                abort(409)
            if role == "admin":
                code = body.get("code")
                if not isinstance(code, str) or not db.execute("DELETE FROM invites WHERE token=? AND expires>?",
                        (digest(code), int(time.time()))).rowcount:
                    abort(403)
            try:
                db.execute("INSERT INTO users VALUES(?,?,?)", (name, generate_password_hash(password, method="pbkdf2:sha256:600000"), role))
            except sqlite3.IntegrityError:
                abort(409)
        return jsonify(ok=True), 201

    @app.post("/api/login")
    def login():
        form = request.get_json()
        if not isinstance(form, dict) or not isinstance(form.get("name"), str) or not isinstance(form.get("password"), str):
            abort(401)
        principal = json.loads(native_request("login", request.cookies.get(COOKIE, ""),
                                              name=form["name"], password=form["password"]))
        token = principal.pop("token")
        response = jsonify(principal)
        response.set_cookie(COOKIE,token,max_age=28800,httponly=True,samesite="Strict")
        return response

    @app.get("/api/me")
    def me():
        return jsonify(dict(g.user))

    @app.post("/api/logout")
    def logout():
        native_request("logout", request.cookies[COOKIE])
        response = jsonify(ok=True)
        response.delete_cookie(COOKIE)
        return response

    @app.get("/api/replays")
    def replay_catalog():
        return jsonify(groups=replays.GROUPS, cases=replays.CATALOG)

    @app.get("/api/replays/<name>")
    def replay_data(name):
        entry = replays.BY_ID.get(name)
        if not entry:
            abort(404)
        if "download" in request.args:
            path = entry["path"]
            if request.args["download"] == "trials" and entry["raw"]:
                path = "results/" + entry["raw"] + ".json.gz"
            return send_from_directory(replays.ROOT, path, as_attachment=True)
        if "detail" in request.args and entry["raw"]:
            return jsonify(series=list(replays.detailed(entry).items()))
        return jsonify(series=list(replays.series(entry).items()))

    @app.get("/api/presets")
    def presets():
        cards = [dict(id=key, title=title, category=category, scenario=scenario, expected=expected,
                      samples=[dict(id=index, label=SAMPLES[index][0]) for index in PRESET_SAMPLES.get(key, ())])
                 for key, (title, category, scenario, expected) in PRESETS.items()]
        return jsonify(cards=cards, samples=[label for label, _ in SAMPLES])

    @app.get("/api/presets/samples/<int:index>")
    def preset_sample(index):
        if index >= len(SAMPLES):
            abort(404)
        return send_from_directory(DATASET, SAMPLES[index][1])

    @app.post("/api/presets/<preset>")
    def start_preset(preset):
        nonlocal current_run
        if preset not in PRESETS:
            abort(404)
        with run_lock:
            if current_run is not None and current_run[2].poll() is None:
                abort(409)
            archive.mkdir(mode=0o700, exist_ok=True)
            folder = Path(tempfile.mkdtemp(prefix=preset + "-", dir=archive))
            script = Path(__file__).with_name("preset_checks.py").resolve()
            isolated = {k:v for k,v in os.environ.items() if not k.startswith("TILEFLOW_")}
            with (folder / "check.log").open("wb") as log:
                process = subprocess.Popen([sys.executable, "-u", str(script), preset, str(folder.resolve())],
                                           stdout=log, stderr=subprocess.STDOUT,
                                           env=dict(isolated, PYTHONIOENCODING="utf-8"))
            current_run = (preset, folder, process)
            return jsonify(preset_status(folder.name)), 202

    @app.get("/api/presets/run")
    def latest_preset():
        with run_lock:
            return jsonify(preset_status(request.args.get("id")))

    @app.get("/api/presets/run/<run_id>/<name>")
    def preset_file(run_id, name):
        with run_lock:
            run = preset_status(run_id)
            if run is None or name not in run["files"]:
                abort(404)
            return send_from_directory(archive / run_id, name, as_attachment=name != "result.png")

    @app.get("/api/jobs")
    def jobs():
        regular = visible_jobs()
        if g.user["role"] != "admin" or request.args.get("scope") == "regular":
            return jsonify(regular)
        tests = []
        with run_lock:
            states = {folder.name: run_summary(folder)["status"] for folder in runs(archive)}
        for record, runtime in test_records():
            info = public_test_job(record)
            info["run_status"] = states.get(record["run_id"], "archived")
            tests.append(info)
        return jsonify(sorted(tests, key=lambda item: item["created"], reverse=True) + regular)

    def visible_jobs():
        result = []
        native_jobs = driver.jobs()
        if native_jobs is None:
            abort(503)
        with closing(connect()) as db:
            paused = {r[0] for r in db.execute("SELECT job_key FROM paused_jobs")}
        for native in native_jobs:
            match = re.fullmatch(r"Image ([0-9a-f]{32})",native.get("name",""))
            if not match:
                continue
            try:
                item = manifest(match[1])
            except NotFound:
                continue
            state=native.get("state","")
            if match[1] in paused and "OFF" in state.split() and not {"DON","ERR"}.intersection(state.split()):
                item["paused"]=True
            result.append(dict(item, state=state, id=native["id"]))
        return sorted(result,key=lambda j:j["id"],reverse=True)

    def latest_memory():
        try:
            return read_record(store/"memory.json")
        except FileNotFoundError:
            return {}

    @app.get("/api/health/history")
    def service_history():
        path=store/"service-events.jsonl"
        if not path.exists():
            return jsonify([])
        with path.open("rb") as f:
            f.seek(max(0,path.stat().st_size-16384))
            lines=f.readlines()
        return jsonify([json.loads(line) for line in lines[-30:] if line.startswith(b"{") and line.endswith(b"\n")])

    @app.get("/api/performance")
    def performance_results():
        name="continuous-summary.json" if request.args.get("scope")=="load" else "p1-summary.json"
        return send_from_directory(Path(__file__).parent/"results",name)

    @app.get("/api/memory")
    def memory_status():
        return jsonify(**latest_memory(),managed_settings=(store/"resources.json").exists(),pool=pool.snapshot(),budget=budget.snapshot(),goal=current_goal(store),
                       hardware=json.loads(os.getenv("TILEFLOW_HARDWARE","{}")),
                       resource_mode=os.getenv("TILEFLOW_RESOURCE_MODE","manual"),
                       calibration_mode=os.getenv("TILEFLOW_CALIBRATION","observe"),
                       online=calibration.snapshot() if calibration else None,
                       compute=os.getenv("TILEFLOW_COMPUTE","isolated"),
                       disk_bytes=(store/"disk.img").stat().st_size if (store/"disk.img").exists() else 0,
                       cache_policy=os.getenv("IMAGE_LAB_CACHE_POLICY","lru"),
                       cache_blocks=int(os.getenv("IMAGE_LAB_CACHE_BLOCKS","64")))

    @app.post("/api/route-goal")
    def set_goal():
        if os.getenv("TILEFLOW_RESOURCE_MODE")=="manual" or os.getenv("TILEFLOW_ROUTE")!="auto" or (store/"cpu-fallback").exists():
            abort(409)
        body=request.get_json(silent=True)
        if not isinstance(body,dict) or body.get("goal") not in GOALS:
            abort(400)
        saved=read_json(store/"resources.json")
        if saved and saved["mode"]=="auto":
            atomic_text(store/"resources.json",json.dumps(dict(saved,goal=body["goal"])))
        atomic_text(store/"route-goal",body["goal"])
        return jsonify(goal=body["goal"])

    @app.post("/api/slots")
    def set_slots():
        body = request.get_json(silent=True)
        count = body.get("count") if isinstance(body,dict) else None
        if (store/"cpu-fallback").exists() and count!=1:
            return jsonify(error="memory_protection"),409
        if count!="auto" and (store/"resources.json").exists():
            return jsonify(error="dynamic_slots"),409
        if count=="auto":
            if not (store/"slot-mode").is_file():
                abort(409)
            atomic_text(store/"slot-mode","auto")
            return jsonify(automatic=True)
        snapshot = workers().get_json()
        online = {item["worker"] for item in snapshot if item["state"] != "offline"}
        if type(count) is not int or not 1 <= count <= len(online):
            abort(400)
        if not all(f"image-render-{i}" in online for i in range(count)):
            abort(409)
        root = Path(os.environ["IMAGE_LAB_ROOT"])
        atomic_text(root/"slot-mode","fixed")
        atomic_text(root/"active-slots",count)
        return jsonify(active_slots=count)

    @app.get("/api/workers")
    def workers():
        workers=driver.worker_snapshot(store)
        if workers is None:
            abort(503)

        with worker_lock:
            assigned = {worker["key"] for worker in workers if "key" in worker}
            for key in worker_events.keys() - assigned:
                del worker_events[key]
            for key in assigned:
                cursor, latest = worker_events.get(key, (0, {}))
                cursor, delta = read_events(key, cursor)
                for event in delta:
                    tile, attempt = event["tile"], event["attempt"]
                    if event["state"] == "started":
                        latest[tile] = (attempt, event["pid"])
                    elif event["state"].startswith(("exit-", "signal-")) and latest.get(tile, (None,))[0] == attempt:
                        latest[tile] = (attempt, None)
                worker_events[key] = cursor, latest
            for worker in workers:
                if "key" not in worker:
                    continue
                _, latest = worker_events[worker["key"]]
                attempt, pid = latest.get(worker["tile"], (None, None))
                if attempt == worker["attempt"]:
                    worker.update(pid=pid, state="running" if pid else "finishing")

        return jsonify(sorted(workers, key=lambda worker: int(worker["worker"].rsplit("-", 1)[1])))

    mode_file = Path(os.environ["IMAGE_LAB_ROOT"]) / "scheduler-mode"

    def current_policy():
        try:
            policy = mode_file.read_text().strip()
            if policy in POLICIES:
                return policy
        except FileNotFoundError:
            pass
        return os.getenv("IMAGE_LAB_SCHEDULER", "priority")

    @app.route("/api/scheduler", methods=["GET","POST"])
    def scheduler():
        if request.method == "POST":
            body = request.get_json(silent=True)
            if (store/"resources.json").exists():
                return jsonify(error="managed_scheduler"),409
            policy = body.get("policy") if isinstance(body,dict) else None
            if policy not in POLICIES:
                abort(400)
            with tempfile.NamedTemporaryFile("w",dir=mode_file.parent,delete=False) as stream:
                stream.write(policy)
            os.replace(stream.name,mode_file)
        return jsonify(policy=current_policy(),aging_ms=int(os.getenv("IMAGE_LAB_AGING_MS","30000")))

    @app.get("/api/queue")
    def queue():
        ready = []
        scope = request.args.get("scope")
        runtime = None
        if scope:
            _, runtime = job_for_session(scope)
            if runtime is None:
                abort(404)
            active = {record["key"]: public_test_job(record) for record, location in test_records()
                      if location == runtime}
        else:
            active = {job["key"]: job for job in visible_jobs() if "OFF" not in job["state"].split() and {"RUN", "RDY"} & set(job["state"].split())}
        with queue_lock:
            if runtime is None:
                for key in queue_cache.keys() - active.keys():
                    del queue_cache[key]
            for key, job in active.items():
                cursor, pending = queue_cache.get(key, (0, {})) if runtime is None else (0, {})
                cursor, delta = read_events(key, cursor, root=runtime)
                for event in delta:
                    if event["state"] in ("queued", "requeued"):
                        pending[event["tile"]] = (event["dispatch_sequence"], event["time_ms"])
                    elif event["state"] in ("dispatched", "committed", "recovered"):
                        pending.pop(event["tile"], None)
                if runtime is None:
                    queue_cache[key] = cursor, pending
                ready.extend(dict(key=key, filename=job["filename"], priority=job["priority"],
                                  tile=tile, sequence=seq, queued_ms=stamp)
                             for tile, (seq, stamp) in pending.items())
        policy = current_policy()
        threshold = int(os.getenv("IMAGE_LAB_AGING_MS","30000"))
        now = time.time_ns() // 1_000_000
        waits = [max(0, now-item["queued_ms"]) for item in ready if item["priority"] == "normal"]
        if runtime:
            policy = runtime.name if runtime.name in ("priority","weighted","aging") else (
                "fifo" if runtime.name.endswith("-fifo") else "priority")
        # Weighted mode lists each class in FIFO order. Only afserver knows
        # which tasks are eligible for the next render and its current quota.
        ready.sort(key=lambda e: (policy in ("weighted","priority") and e["priority"] != "high", e["sequence"]))
        groups = Counter(item["key"] for item in ready)
        requested = request.args.get("job")
        rows = [item for item in ready if not requested or item["key"] == requested]
        limit = 16
        offset = min(max(request.args.get("offset", 0, type=int), 0), max(0, (len(rows)-1)//limit*limit))
        return jsonify(scope="test" if runtime else "regular", policy=policy,managed_settings=(store/"resources.json").exists(),
                       aging_ms=threshold, total=len(ready),
                       normal_wait=None if runtime else dict(oldest_ms=max(waits, default=0),
                           over=sum(wait >= threshold for wait in waits), count=len(waits)),
                       high=sum(item["priority"] == "high" for item in ready),
                       groups=[dict(key=key, filename=active[key]["filename"], count=count)
                               for key, count in groups.items()],
                       count=len(rows), offset=offset, rows=rows[offset:offset+limit])

    def admission(db, owner):
        # Caller holds BEGIN IMMEDIATE so uploads and resumes consume the same capacity.
        if not (max_active or owner_active):
            return set(), None
        native = driver.jobs()
        if native is None:
            abort(503)
        active = {j["name"][6:] for j in native if j.get("name","").startswith("Image ")
                  and not {"DON","ERR","OFF"}.intersection(j.get("state","").split())}
        active.update(r[0] for r in db.execute(
            "SELECT job_key FROM submissions WHERE native_id IS NULL "
            "AND job_key NOT IN (SELECT job_key FROM removed_jobs)"))
        if max_active and len(active) >= max_active:
            return active, "queue_full"
        if owner_active and len(active) >= owner_active:
            own = sum(k in active for (k,) in db.execute(
                "SELECT job_key FROM upload_budget WHERE owner=?", (owner,)))
            if own >= owner_active:
                return active, "owner_queue_full"
        return active, None

    @app.post("/api/jobs")
    def upload():
        upload = request.files.get("image")
        if upload is None or not upload.filename:
            abort(400)
        op,priority = request.form.get("operation","gray"), request.form.get("priority","normal")
        if op not in OPERATIONS or priority not in ("normal","high"):
            abort(400)
        encoded = upload.read()
        if budget.limit or budget.owner_limit or os.getenv("TILEFLOW_ROUTE")=="auto" or os.getenv("TILEFLOW_GRID"):
            try:
                estimate=workspace_bytes(encoded)
            except OverflowError:
                abort(413)
            except (ValueError,OSError):
                abort(400)
        else:
            estimate=0
        filename = Path(upload.filename).name[:160]
        fields = json.dumps([op, priority, filename, hashlib.sha256(encoded).hexdigest()])
        fingerprint = digest(fields)
        supplied = request.headers.get("Idempotency-Key", request.form.get("request_id"))
        if supplied is not None and not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", supplied):
            abort(400)
        # Older clients can retry an unconfirmed send; explicit keys also cover lost HTTP replies.
        rid = supplied if supplied is not None else "pending:" + fingerprint
        owner = g.user["name"]
        with ExitStack() as resources:
            with closing(connect()) as db, db:
                db.execute("BEGIN IMMEDIATE")
                active=set()
                row = db.execute("SELECT * FROM submissions WHERE owner=? AND request_id=?", (owner,rid)).fetchone()
                if row:
                    if row["fingerprint"] != fingerprint:
                        return jsonify(error="request_id_conflict"), 409
                    if db.execute("SELECT 1 FROM removed_jobs WHERE job_key=?", (row["job_key"],)).fetchone():
                        abort(410)
                    if row["native_id"] is not None:
                        if supplied is None:
                            db.execute("DELETE FROM submissions WHERE job_key=?",(row["job_key"],))
                        return jsonify(id=row["native_id"], key=row["job_key"]), 201
                    key, side = row["job_key"], row["side"]
                else:
                    active, refusal = admission(db, owner)
                    if refusal:
                        return jsonify(error=refusal),429,{"Retry-After":"2"}
                    if max_bytes:
                        used = db.execute("SELECT COALESCE(SUM(original_bytes),0) FROM upload_budget WHERE owner=?", (owner,)).fetchone()[0]
                        if used + len(encoded) > max_bytes:
                            return jsonify(error="upload_quota"), 413
                sample_now=latest_memory()
                resident = sample_now.get("pss", 0)
                if sample_now.get("headroom") is not None and estimate > sample_now["headroom"]:
                    return jsonify(error="host_memory_pressure",estimated_bytes=estimate),429
                try:
                    resources.enter_context(budget.reserve(owner, estimate, resident))
                except MemoryError:
                    return jsonify(error="memory_budget", estimated_bytes=estimate), 429
                if row is None:
                    if priority == "high" and urgent_limit is not None:
                        if not charge_urgent(db, owner, urgent_limit, int(time.time())):
                            return jsonify(error="urgent_limit"), 429
                    key, side = secrets.token_hex(16), tile_side
                    try:
                        decision=decide(encoded,op,sample_now,budget.limit,store,active,calibration,
                                        resource_api.preferences(db,owner),read_json(store/"resources.json",{}),tile_side)
                    except (OSError,ValueError):
                        return jsonify(error="invalid_layout"),400
                    if decision:
                        side=decision["side"]
                        db.execute("INSERT INTO job_routes VALUES(?,?)",(key,json.dumps(decision)))
                    db.execute("INSERT INTO upload_budget VALUES(?,?,?)",(key,owner,len(encoded)))
                    db.execute("INSERT INTO submissions VALUES(?,?,?,?,?,NULL)",(owner,rid,fingerprint,key,side))
                plan=db.execute("SELECT decision FROM job_routes WHERE job_key=?",(key,)).fetchone()
                backend=None
                placement=None
                if plan:
                    placement=json.loads(plan[0])
                    backend=placement["backend"]
                    # Wake the first wave before registration. A manual cap takes precedence.
                    if (store/"slot-mode").is_file() and (store/"slot-mode").read_text().strip()=="auto":
                        current=int((store/"active-slots").read_text()) if (store/"active-slots").exists() else 1
                        count=min(sample_now.get("maximum",1),placement["planned_slots"])
                        if calibration and active and placement.get("policy")=="profile":
                            limit=goal_capacity(cpu_capacity(sample_now.get("maximum",1),sample_now),
                                                placement["goal"],sample_now.get("cpu_budget"))
                            per_slot=128 if os.getenv("IMAGE_LAB_BACKEND") in ("auto","cuda") else 16
                            extra=min(limit,len(active)+1,placement["headroom_mib"]//per_slot)
                            count=max(count,extra)
                        if count>current and not (store/"cpu-fallback").exists():
                            atomic_text(store/"active-slots",count)
                if (store/"cpu-fallback").exists():
                    backend="cpu"
            try:
                profile = {} if os.getenv('TILEFLOW_PROFILE') else None
                job,d = submit_encoded(encoded,op,priority,session_token=request.cookies[COOKIE], adaptive=True,
                                       side=side, filename=filename, job_key=key, pool=pool if pool.capacity else None, backend=backend, profile=profile, placement=placement,
                                       delay_ms=int(os.getenv("IMAGE_LAB_DEMO_DELAY_MS","0")))
            except (ValueError,cv2.error,AccessError) as exc:
                # Decode failures occur before the mirror or scheduler are touched.
                with closing(connect()) as db, db:
                    db.execute("DELETE FROM submissions WHERE job_key=? AND native_id IS NULL",(key,))
                    db.execute("DELETE FROM upload_budget WHERE job_key=?", (key,))
                    db.execute("DELETE FROM job_routes WHERE job_key=?", (key,))
                if isinstance(exc,AccessError) and exc.status==507:
                    try:
                        directory(key).rmdir()
                    except OSError:
                        pass
                    return jsonify(error="image_full"),507
                abort(exc.status if isinstance(exc,AccessError) else 400)
            except RegistrationUnconfirmed:
                if recovery is not None:
                    recovery.put(key)
                return jsonify(error="registration_unconfirmed", key=key), 503
            if calibration and row is None and placement and not int(os.getenv("IMAGE_LAB_DEMO_DELAY_MS","0")):
                calibration.track(key,op,*placement["dimensions"],placement)
            with closing(connect()) as db, db:
                if supplied is None:
                    db.execute("DELETE FROM submissions WHERE job_key=?", (key,))
                else:
                    db.execute("UPDATE submissions SET native_id=? WHERE job_key=?", (job,key))
            if profile is not None:
                return jsonify(id=job,key=d.name,profile=profile),201
            return jsonify(id=job,key=d.name),201


    @app.post("/api/jobs/demo")
    def manual_demo():
        job, path = submit_encoded(sample(0, 192, 192), "gray", session_token=request.cookies[COOKIE],
                                   filename="鹦鹉（手动演示）.png", delay_ms=6500)
        return jsonify(id=job, key=path.name), 201

    @app.get("/api/jobs/<key>")
    def detail(key):
        job, root = job_for_session(key)
        files = names(directory(key), root=root)
        job["committed"] = sorted(int(n[5:-4]) for n in files if re.fullmatch(r"tile-\d+\.rgb",n))
        job["complete"] = "result.png" in files
        if root is None:
            with closing(connect()) as db:
                plan = db.execute("SELECT decision FROM job_routes WHERE job_key=?", (key,)).fetchone()
            if plan:
                decision=json.loads(plan[0])
                job["route"]={k:decision[k] for k in ("mode","tiles","backend","planned_slots")}
                if decision["mode"]=="auto":job["route"]["goal"]=decision.get("goal","balanced")
                job["route"].update({k:decision[k] for k in ("compute","policy","basis","layout_reason") if k in decision})
        if root is not None:
            job["related"] = [public_test_job(record) for record, location in test_records()
                              if location == root and record["key"] != key]
        return jsonify(job)

    @app.get("/api/jobs/<key>/events")
    def events(key):
        _, root = job_for_session(key)
        cursor = request.args.get("cursor",0,type=int)
        if not 0 <= cursor < 2**63:
            abort(400)
        offset, records = read_events(key,cursor,root=root)
        return jsonify(cursor=offset,events=records)

    @app.get("/api/jobs/<key>/tiles/<int:tile>")
    def preview(key,tile):
        job, root = job_for_session(key)
        w,h,side = job["width"],job["height"],job["side"]
        cols=(w+side-1)//side
        x,y=(tile%cols)*side,(tile//cols)*side
        if "grid_x" in job:
            from hardware_plan import bounds
            try:
                x,y,tw,th=bounds(w,h,job["grid_x"],job["grid_y"],tile)
            except ValueError:
                abort(404)
        else:
            if y>=h:
                abort(404)
            tw,th=min(side,w-x),min(side,h-y)
        try:
            payload = read(directory(key),f"tile-{tile}.rgb",root=root)
        except subprocess.CalledProcessError:
            abort(404)
        return encoded_image(np.frombuffer(payload,np.uint8).reshape(th,tw,3))

    @app.post("/api/jobs/<key>/verify")
    def verify_pixels(key):
        from output_check import compare
        job, root = job_for_session(key)
        if root is not None:
            abort(409)
        folder=directory(key)
        files=names(folder)
        original=next((f for f in ("original.png","original.jpg") if f in files),None)
        if not original or "result.png" not in files:
            abort(409)
        estimate=job["width"]*job["height"]*16 + 48*1024**2
        memory=latest_memory()
        if estimate>memory.get("headroom",estimate):
            return jsonify(error="host_memory_pressure"),429
        try:
            with budget.reserve(g.user["name"],estimate,memory.get("pss",0)):
                return jsonify(compare(read(folder,original),read(folder,"result.png"),job))
        except MemoryError:
            return jsonify(error="memory_budget",estimated_bytes=estimate),429
        except (ValueError,cv2.error,subprocess.CalledProcessError):
            return jsonify(error="result_integrity"),503

    @app.get("/api/jobs/<key>/download")
    def download(key):
        job, root = job_for_session(key)
        stream = None
        try:
            if os.getenv("TILEFLOW_STREAM")=="1" and hasattr(os,"memfd_create"):
                # No headers before the native reader has checked the entire CRC chain.
                stream=os.fdopen(os.memfd_create("tileflow-download",os.MFD_CLOEXEC),"w+b")
                try:
                    stream_file(key, "result.png", stream, root=root)
                    size=stream.seek(0,os.SEEK_END)
                    stream.seek(0)
                except BaseException:
                    stream.close()
                    raise
            else:
                data = read(directory(key),"result.png",root=root)
        except subprocess.CalledProcessError:
            if "result.png" in names(directory(key),root=root):
                return jsonify(error="result_integrity"),503
            abort(409)
        if g.user["role"] == "admin" and job.get("owner") != g.user["name"]:
            with closing(connect()) as db, db:
                db.execute("INSERT INTO download_audit VALUES(?,?,?)", (g.user["name"], key, int(time.time())))
        headers={"Content-Disposition":f'attachment; filename="{key}.png"'}
        if stream is not None:
            from werkzeug.wsgi import FileWrapper
            headers["Content-Length"]=str(size)
            return Response(FileWrapper(stream,buffer_size=256*1024),mimetype="image/png",
                            direct_passthrough=True,headers=headers)
        return Response(data,mimetype="image/png",headers=headers)

    @app.post("/api/jobs/<key>/pause")
    @app.post("/api/jobs/<key>/resume")
    @app.post("/api/jobs/<key>/cancel")
    @app.post("/api/jobs/<key>/delete")
    def change_own_job(key):
        with lifecycle_lock:
            return update_job(key)

    def update_job(key):
        if not re.fullmatch("[a-f0-9]{32}", key):
            abort(404)
        action = request.path.rsplit("/",1)[1]
        deleting = action=="delete"
        owner = g.user["name"]
        with closing(connect()) as db, db:
            removed = db.execute("SELECT owner FROM removed_jobs WHERE job_key=?", (key,)).fetchone()
            if removed:
                if not deleting or removed["owner"] != owner:
                    abort(404)
            elif manifest(key)["owner"] != owner:
                abort(403)

        def lookup():
            jobs = driver.jobs()
            if jobs is None:
                abort(503)
            return next((j for j in jobs if j.get("name")=="Image "+key), None)

        job = lookup()
        if not job and not removed:
            abort(404)
        if job:
            states = set(job.get("state","").split())
            with closing(connect()) as db:
                paused = db.execute("SELECT 1 FROM paused_jobs WHERE job_key=?", (key,)).fetchone()
            if action in ("pause", "resume"):
                if states.intersection({"DON","ERR"}) or ("OFF" in states and not paused):
                    abort(409)
                if action=="pause":
                    if calibration:
                        calibration.exclude(key)
                    if paused and "OFF" in states:
                        return jsonify(ok=True,state="paused")
                    with closing(connect()) as db, db:
                        db.execute("INSERT OR IGNORE INTO paused_jobs VALUES(?)",(key,))
                    driver.control(job["id"],"pause")
                else:
                    if not paused and "OFF" not in states:
                        return jsonify(ok=True,state="active")
                    with closing(connect()) as db, db:
                        db.execute("BEGIN IMMEDIATE")
                        _, refusal = admission(db, owner)
                        if refusal:
                            return jsonify(error=refusal),429,{"Retry-After":"2"}
                        driver.control(job["id"],"start")
                        for _ in range(50):
                            current = lookup()
                            if current and "OFF" not in current["state"].split():
                                db.execute("DELETE FROM paused_jobs WHERE job_key=?", (key,))
                                return jsonify(ok=True,state="active")
                            time.sleep(.1)
                        abort(503)
                for _ in range(50):
                    current=lookup()
                    if current and "OFF" in current["state"].split():
                        return jsonify(ok=True,state="paused")
                    time.sleep(.1)
                abort(503)
            if deleting:
                if paused and "DON" not in states and "ERR" not in states:
                    abort(409)
                if not states.intersection({"DON","ERR","OFF"}) or "RUN" in states:
                    abort(409)
                with closing(connect()) as db, db:
                    db.execute("INSERT OR IGNORE INTO removed_jobs VALUES(?,?)",(key,owner))
                driver.control(job["id"],"delete")
            else:
                if states.intersection({"DON","ERR"}):
                    abort(409)
                if calibration:
                    calibration.exclude(key)
                driver.control(job["id"],"stop")
            for _ in range(50):
                current = lookup()
                if deleting and not current:
                    break
                if not deleting and current and "OFF" in current["state"].split():
                    with closing(connect()) as db, db:
                        db.execute("DELETE FROM paused_jobs WHERE job_key=?",(key,))
                    pool.discard(key)
                    return jsonify(ok=True, state="cancelled")
                time.sleep(.1)
            else:
                abort(503)
        pool.discard(key)
        if calibration:
            calibration.collect(key)
        fs("remove-job", "/"+key)
        folder = directory(key)
        (folder/"events.tsv").unlink(missing_ok=True)
        (folder/"profile.tsv").unlink(missing_ok=True)
        if folder.exists() and not any(folder.iterdir()):
            folder.rmdir()
        with closing(connect()) as db, db:
            db.execute("DELETE FROM upload_budget WHERE job_key=?", (key,))
            db.execute("DELETE FROM paused_jobs WHERE job_key=?",(key,))
            db.execute("DELETE FROM job_routes WHERE job_key=?",(key,))
        return jsonify(ok=True, state="deleted")

    @app.post("/api/jobs/<key>/terminate")
    def terminate(key):
        _, root = job_for_session(key)
        if root is not None:
            abort(409)
        body = request.get_json(silent=True)
        if not isinstance(body, dict) or not all(type(body.get(k)) is int for k in ("tile","attempt","pid")):
            abort(400)
        try:
            terminate_attempt(key,body["tile"],body["attempt"],body["pid"])
        except (ValueError,OSError,OverflowError):
            abort(409)
        return jsonify(ok=True)

    return app


def reconcile_prepared(only=None):
    """Recover an interrupted handoff on the same database, image and scheduler."""
    from tile_layout import tile_count
    with closing(connect()) as db, db:
        pending=db.execute("""SELECT job_key, owner FROM submissions
            WHERE native_id IS NULL AND job_key NOT IN (SELECT job_key FROM removed_jobs)""").fetchall()
        if only is not None:
            pending=[row for row in pending if row["job_key"] == only]
        if not pending:
            return
        stored=set(fs("list","/").decode().splitlines())
        for key,owner in pending:
            if not re.fullmatch("[0-9a-f]{32}",key):
                continue
            if key not in stored:
                # No mirror transaction committed. A client can now retry from scratch.
                db.execute("DELETE FROM submissions WHERE job_key=? AND native_id IS NULL",(key,))
                db.execute("DELETE FROM upload_budget WHERE job_key=?",(key,))
                db.execute("DELETE FROM job_routes WHERE job_key=?",(key,))
                if directory(key).is_dir() and not any(directory(key).iterdir()):
                    directory(key).rmdir()
                continue
            manifest_bytes=read(directory(key),"manifest")
            header,identity=manifest_bytes.decode().split("\n",1)
            width,height,side,operation,priority,*grid=header.split()
            if json.loads(identity).get("owner")!=owner or operation not in OPERATIONS:
                raise RuntimeError("prepared owner or operator mismatch")
            directory(key).mkdir(mode=0o700,exist_ok=True)
            count=int(grid[0])*int(grid[1]) if grid else tile_count(int(width),int(height),int(side))
            plan=db.execute("SELECT decision FROM job_routes WHERE job_key=?",(key,)).fetchone()
            native_id=dispatch_prepared(key,count,{"high":100,"normal":50}[priority],owner,backend="cpu",
                                        placement=json.loads(plan[0]) if plan else None)
            db.execute("UPDATE submissions SET native_id=? WHERE job_key=?",(native_id,key))
            print(f"Recovered admission {key} as job {native_id}",flush=True)


def retry_unconfirmed(queue, delay=time.sleep):
    """Recover a lost scheduler acknowledgement even if the client goes away."""
    while True:
        key = queue.get()
        try:
            if key is None:
                return
            for backoff in (1, 2, 4, 8):
                delay(backoff)
                try:
                    # Limit live recovery to a finished upload. Other requests may
                    # still be decoding and have no on-disk manifest yet.
                    reconcile_prepared(only=key)
                    break
                except (RegistrationUnconfirmed, sqlite3.OperationalError, OSError,
                        subprocess.CalledProcessError) as exc:
                    print(f"Admission {key} still pending: {exc}", file=sys.stderr, flush=True)
                except (ValueError, KeyError, RuntimeError) as exc:
                    print(f"Admission {key} needs inspection: {exc}", file=sys.stderr, flush=True)
                    break
        finally:
            queue.task_done()


if __name__ == "__main__":
    parser=argparse.ArgumentParser()
    cmds=parser.add_subparsers(dest="command",required=True)
    add=cmds.add_parser("account")
    add.add_argument("name")
    add.add_argument("--role",choices=["user","admin"],default="user")
    serve=cmds.add_parser("serve")
    serve.add_argument("--port",type=int,default=8080)
    args=parser.parse_args()
    if args.command=="account":
        account(args.name,getpass.getpass(),args.role)
    else:
        recovery = Queue() if os.getenv("TILEFLOW_MANAGED")=="1" else None
        app=create_app(recovery=recovery)
        if recovery is not None:
            reconcile_prepared()
            Thread(target=retry_unconfirmed, args=(recovery,), daemon=True).start()
        app.run(host="127.0.0.1",port=args.port,threaded=True)
