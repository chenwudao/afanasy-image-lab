"""Run fixed checks once per plan, outside the timed matrix."""
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time

from preset_archive import read_record, write_record


def execute(folder, checks, persist, stop_on_failure=False):
    from test_workload import Cancelled
    start = time.monotonic()
    events = []

    def emit(check, state, **details):
        events.append(dict(id=check["id"], ms=round(1000*(time.monotonic()-start)),
                           state=state, **details))
        write_record(folder/"verification.json", dict(checks=checks, events=events))
        persist(events)

    for check in checks:
        if (folder/"cancel").exists():
            raise Cancelled()
        key = check["id"]
        output = folder/"checks"/key
        output.mkdir(parents=True)
        write_record(output/"options.json", check.get("options", {}))
        emit(check, "running")
        cmd = [sys.executable, "-u", str(Path(__file__).with_name("preset_checks.py")), key, str(output)]
        env = {k:v for k,v in os.environ.items() if not k.startswith(("TILEFLOW_", "IMAGE_LAB_"))}
        deadline = time.monotonic()+1800
        error = ""
        previous = None
        seen = 0
        try:
            with (output/"check.log").open("wb") as log:
                proc = subprocess.Popen(cmd, stdout=log, stderr=subprocess.STDOUT,
                                        env=env, start_new_session=True)
                try:
                    while True:
                        code = proc.poll()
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
                            raise TimeoutError("专项验证超过 30 分钟")
                        time.sleep(.25)
                finally:
                    if proc.poll() is None:
                        proc.terminate()
                        try:
                            proc.wait(timeout=10)
                        except subprocess.TimeoutExpired:
                            os.killpg(proc.pid, signal.SIGKILL)
                            proc.wait()
            samples = output/"pss.json"
            if previous and previous.get("kind") == key and samples.exists():
                emit(check, "evidence", evidence={**previous, "samples":read_record(samples)})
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
