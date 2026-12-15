"""Run each declared check in its own process and storage directory."""
import json
import hashlib
from check_catalog import TOPIC
from contextlib import suppress
import os
from pathlib import Path
import signal
import shutil
import uuid
import subprocess
import sys
import time

from preset_archive import read_record, write_record


def preview(folder, root, key, name, *, shape=None):
    """Read only the isolated image, never the production store or a user path."""
    import cv2
    import numpy as np
    from image_store import fs
    try:
        payload = fs("read", "/"+key+"/"+name, root=root, metrics=False)
        pixels = np.frombuffer(payload, np.uint8)
        if shape:
            height, width = shape
            if pixels.size != width*height*3:
                return None
            image = cv2.cvtColor(pixels.reshape(height, width, 3), cv2.COLOR_RGB2BGR)
        else:
            image = cv2.imdecode(pixels, cv2.IMREAD_COLOR | cv2.IMREAD_IGNORE_ORIENTATION)
        if image is None:
            return None
        scale = min(1, 960/max(image.shape[:2]))
        if scale < 1:
            image = cv2.resize(image, tuple(max(1,round(n*scale)) for n in image.shape[1::-1]),
                               interpolation=cv2.INTER_AREA)
        ok, data = cv2.imencode(".jpg", image)
        if ok:
            digest = hashlib.sha256(data).hexdigest()
            path = folder/"previews"/(digest+".jpg")
            path.parent.mkdir(exist_ok=True)
            if not path.exists():
                path.with_suffix(".part").write_bytes(data.tobytes())
                path.with_suffix(".part").replace(path)
            return digest
    except (OSError, subprocess.CalledProcessError, cv2.error):
        return None


def execute(folder, checks, persist, stop_on_failure=False):
    from test_workload import Cancelled
    started = time.time()
    start = time.monotonic()
    events = []

    def emit(check, state, **details):
        events.append(dict(id=check["id"], ms=round(1000*(time.monotonic()-start)),
                           state=state, **details))
        write_record(folder/"verification.json", dict(checks=checks, events=events, started=started))
        persist(events)

    for check in checks:
        if (folder/"cancel").exists():
            raise Cancelled()
        key = check.get("source", check["id"])
        output = folder/"checks"/check["id"]
        output.mkdir(parents=True)
        options = dict(check.get("options", {}))
        if key == "contention":
            options["round"] = check.get("rep",1)
        write_record(output/"options.json", options)
        cmd = [sys.executable, "-u", str(Path(__file__).with_name("preset_checks.py")), key, str(output)]
        env = {k:v for k,v in os.environ.items() if not k.startswith(("TILEFLOW_", "IMAGE_LAB_"))}
        timeout = check.get("timeout",1800)
        deadline = time.monotonic()+timeout
        cpus = sorted(os.sched_getaffinity(0))[:4]
        cmd = ["taskset", "-c", ",".join(map(str,cpus)), *cmd]
        scope = None
        if shutil.which("systemd-run") and Path(f"/run/user/{os.getuid()}/bus").is_socket():
            scope = "imagenexus-check-" + uuid.uuid4().hex + ".scope"
            cmd = ["systemd-run","--user","--scope","--quiet","--unit",scope,
                   "-p","MemoryMax=2048M","-p","MemorySwapMax=0",
                   "-p",f"CPUQuota={len(cpus)*100}%",*cmd]
        emit(check, "running", topic=TOPIC.get(key), epochMs=round(started*1000), isolation=dict(cpus=cpus, memoryMiB=2048 if scope else None,
                                              timeout=timeout, scope=scope))
        code = None
        error = ""
        previous = None
        cursors = {}
        committed = {}
        originals = {}
        results = {}
        indexes = {}
        def observe_jobs(final=False):
            from control import read_events
            updates=[]
            for file in sorted((output/"jobs").glob("*.json")):
                if file.stem in results:
                    continue
                # Short-lived benchmark instances retire their indexes on shutdown.
                if file not in indexes:
                    try:
                        indexes[file] = read_record(file)
                    except FileNotFoundError:
                        continue
                j = indexes[file]
                root=(output/j["root"]).resolve()
                if output.resolve() not in root.parents or not (root/file.stem/"events.tsv").is_file():
                    continue
                cursor,delta=read_events(file.stem,cursors.get(file.stem,0),root=root)
                cursors[file.stem]=cursor
                job = file.stem
                cols = j.get("cols") or (j["width"]+j["side"]-1)//j["side"]
                rows = j.get("rows") or (j["height"]+j["side"]-1)//j["side"]
                done = committed.setdefault(job, set())
                done.update(e["tile"] for e in delta if e["state"] in ("committed", "recovered"))
                if not delta and not (job not in results and len(done)==cols*rows and (final or key=="memory")):
                    continue
                if key!="baseline" and job not in originals and j.get("suffix") in ("jpg","png"):
                    originals[job] = preview(folder,root,job,"original."+j["suffix"])
                elif job not in originals and j.get("suffix") == "-":
                    originals[job] = preview(folder,root,job,"source.rgb",shape=(j["height"],j["width"]))
                if key=="baseline" and len(done)==cols*rows:
                    results[job] = None
                elif len(done)==cols*rows and not results.get(job):
                    digest = preview(folder,root,job,"result.png")
                    if digest:
                        results[job] = digest
                if delta or results.get(job):
                    updates.append(dict(key=job, name=j.get("filename") or "#"+str(j["id"]),
                                        nativeId=j["id"], owner=j.get("owner"), cols=j.get("cols"), rows=j.get("rows"),
                                        original=originals.get(job), preview=results.get(job),
                                        dataset=key=="baseline", companion=root.name=="photo-workload",
                                        high=j.get("priority")=="high", width=j["width"], height=j["height"],
                                        side=j["side"], operation=j.get("operation"), events=delta))
            if updates:
                emit(check,"tiles",updates=updates)

        seen = sampled = actions_seen = 0
        sample_time = None
        try:
            with (output/"check.log").open("wb") as log:
                proc = subprocess.Popen(cmd, stdout=log, stderr=subprocess.STDOUT,
                                        env=env, start_new_session=True)
                try:
                    while True:
                        code = proc.poll()
                        observe_jobs(final=code is not None)
                        actions = output/"actions.jsonl"
                        if actions.exists():
                            for line in actions.read_bytes().splitlines(keepends=True)[actions_seen:]:
                                if line.endswith(b"\n"):
                                    action = json.loads(line)
                                    emit(check, "step", control=action,
                                         text={"pause":"暂停作业", "resume":"恢复作业", "cancel":"取消作业"}[action["action"]])
                                    actions_seen += 1
                        samples = output/"pss.json"
                        if samples.exists() and (mtime := samples.stat().st_mtime_ns) != sample_time:
                            points = read_record(samples)
                            if len(points) > sampled:
                                emit(check, "sample", samples=points[sampled:])
                                sampled = len(points)
                            sample_time = mtime
                        steps = output/"steps.jsonl"
                        if steps.exists():
                            lines = steps.read_bytes().splitlines(keepends=True)
                            for line in lines[seen:]:
                                if line.endswith(b"\n"):
                                    emit(check, "step", text=json.loads(line))
                                    seen += 1
                        evidence = output/"evidence.json"
                        if evidence.exists():
                            data = read_record(evidence)
                            if data != previous:
                                emit(check, "evidence", evidence=data)
                                previous = data
                        if code is not None:
                            break
                        if (folder/"cancel").exists():
                            raise Cancelled()
                        if time.monotonic() > deadline:
                            raise TimeoutError(f"实验超过 {timeout} 秒")
                        time.sleep(.25)
                finally:
                    if proc.poll() is None:
                        proc.terminate()
                        try:
                            proc.wait(timeout=10)
                        except subprocess.TimeoutExpired:
                            os.killpg(proc.pid, signal.SIGKILL)
                            proc.wait()
                    if scope and (code is None or code):
                        # Cleanup must not replace a cancellation or timeout exception.
                        with suppress(OSError, subprocess.TimeoutExpired):
                            subprocess.run(["systemctl","--user","stop",scope], stderr=subprocess.DEVNULL,
                                           stdout=subprocess.DEVNULL, timeout=10)
            if code or read_record(output/"status.json").get("status") != "passed":
                lines = (output/"check.log").read_text(errors="replace").splitlines()
                error = next((s for s in reversed(lines) if s.startswith("验证失败")),
                             lines[-1] if lines else f"进程退出码 {code}")[:300] or "专项未通过"
        except Cancelled:
            emit(check, "cancelled")
            raise
        except Exception as exc:
            error = str(exc)[:300] or type(exc).__name__
        emit(check, "failed" if error else "passed", error=error)
        if error and stop_on_failure:
            break
    return [e for e in events if e["state"] == "failed"]
