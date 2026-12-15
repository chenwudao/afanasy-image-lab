"""One execution path for standard templates, edited plans and local scripts."""
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import signal
import subprocess
import tempfile
import time

from preset_archive import write_record, read_record
import resource_settings as settings
from replays import publication
from test_analysis import analyse
from test_plan import expand, schedule


def machine():
    hw = settings.limits()
    hw.setdefault("logical", len(os.sched_getaffinity(0)))
    return hw


def new_run(archive, plan, operator="CLI"):
    archive.mkdir(mode=0o700, exist_ok=True, parents=True)
    folder = Path(tempfile.mkdtemp(prefix="matrix-", dir=archive)).resolve()
    write_record(folder / "operator.json", {"operator": operator})
    write_record(folder / "plan.json", plan)
    write_record(folder / "status.json", dict(status="running", name=plan["name"], completed=0))
    (folder / "check.log").touch()
    return folder


def record(folder):
    value = read_record(folder / "status.json")
    value.update(id=folder.name, created=(folder / "plan.json").stat().st_mtime)
    return value


def metadata():
    source = Path(__file__).resolve().parent
    files = [source / (name + ".py") for name in ("test_runner", "test_plan", "test_workload", "test_analysis",
                                                  "verification", "submit", "preset_archive", "policy_acceptance", "memory_acceptance", "special_checks", "deadlock", "experiments", "crash_acceptance", "check_catalog", "preset_checks", "core_checks",
                                                  "filter_benchmark", "resource_settings", "placement", "console_cluster")]
    files.extend(source.parent / "dataset" / name for name in ("natural120.json", "sipi70.json"))
    binaries = [shutil.which(name) for name in ("afserver", "afrender", "af-image-worker", "af-image-fs")]
    files.extend(Path(p) for p in binaries if p)
    try:
        revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=source,
                                           stderr=subprocess.DEVNULL, text=True).strip()
    except (OSError, subprocess.CalledProcessError):
        revision = None
    return dict(dispatchVersion=2, time=datetime.now(timezone.utc).isoformat(), host=platform.platform(),
                version=revision, hardware=machine(), load=os.getloadavg(),
                hashes={p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in files})


def run(folder):
    from test_workload import Cancelled, trial
    os.environ["no_proxy"] = os.environ["NO_PROXY"] = "localhost,127.0.0.1"
    started = time.monotonic()
    plan = read_record(folder / "plan.json")
    trials = []
    state = dict(name=plan["name"], status="running", completed=0)
    report = dict(id=folder.name, plan=plan, trials=trials)

    def save(**values):
        state.update(values, elapsed_s=round(time.monotonic()-started, 2))
        write_record(folder / "status.json", state)

    def persist():
        report["analysis"] = dict(groups=[]) if special or matrix.get("core") else analyse(matrix, trials)
        write_record(folder / "report.json", report)

    def partial(status, error):
        # Preserve the last observed state without treating unfinished jobs as successful measurements.
        data = dict(status=status, error=error)
        if (folder/"live.json").is_file():
            live = read_record(folder/"live.json")
            data.update(partial=True, rows=live["jobs"], elapsed=live["elapsed"],
                        effective=live["effective"], epochMs=live["epochMs"], trace=live["trace"],
                        injections=live["faults"])
        return data

    def cancel(*_):
        (folder / "cancel").touch()

    signal.signal(signal.SIGTERM, cancel)
    signal.signal(signal.SIGINT, cancel)
    try:
        report["environment"] = metadata()
        matrix = report["matrix"] = expand(plan, report["environment"]["hardware"])
        special = matrix.get("single", False)
        if special:
            state.update(total=1, special=plan["special"])
        elif matrix.get("core"):
            state.update(total=matrix["trials"], core=matrix["core"])
        persist()
        for rep, row in ([] if special else schedule(matrix)):
            if (folder / "cancel").exists():
                raise Cancelled()
            (folder / "live.json").unlink(missing_ok=True)
            save(group=row["id"], rep=rep, jobs=row["jobs"], processed=0, total=matrix["trials"])
            print(f"方案 {row['id']} · 第 {rep} 轮", flush=True)
            try:
                data = trial(row, matrix["execution"], folder, lambda n: save(processed=n))
            except Cancelled:
                if (folder/"live.json").is_file():
                    trials.append(dict(partial("cancelled", "测试已停止"), rep=rep, id=row["id"]))
                    persist()
                raise
            except Exception as error:
                data = partial("failed", str(error)[:300] or type(error).__name__)
            data.update(rep=rep, id=row["id"])
            trials.append(data)
            persist()
            save(completed=len(trials))
            if data["status"] != "passed":
                print(data["error"], flush=True)
                if matrix["execution"]["failure"] == "stop":
                    break
        if (folder / "cancel").exists():
            raise Cancelled()
        failed = [t for t in trials if t["status"] != "passed"]
        if matrix["checks"] and not (failed and matrix["execution"]["failure"] == "stop"):
            from verification import execute
            (folder/"live.json").unlink(missing_ok=True)
            save(phase="verification")
            def update(events):
                report["verification"] = events
                if special or matrix.get("core"):
                    state["completed"] = sum(e["state"] in ("failed","passed") for e in events)
                save()
                write_record(folder/"report.json", report)
            failed.extend(execute(folder, matrix["checks"], update, matrix["execution"]["failure"] == "stop"))
            if (folder/"cancel").exists():
                raise Cancelled()
        if matrix.get("core"):
            from experiments import summaries
            report["analysis"]["measurements"] = summaries(matrix, report.get("verification", []))
            write_record(folder/"report.json", report)
        save(status="failed" if failed else "passed", error=failed[0]["error"] if failed else "",
             replay=None if failed else publication(report, folder))
    except Cancelled:
        save(status="cancelled")
    except Exception as error:
        save(status="failed", error=str(error)[:300] or type(error).__name__)
    return state["status"] == "passed"


if __name__ == "__main__":
    import sys
    sys.exit(0 if run(Path(sys.argv[1])) else 1)
