"""Sustained, two-user image workload with two real failures on the same tile."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import hashlib
import io
import json
import math
import os
from pathlib import Path
from statistics import median
import platform
import tempfile
import time

import cv2
import numpy as np

from control import read_events, terminate_attempt
from image_acceptance import serial_reference
from image_store import fs, names, read
from integration import OUT, processes, shutdown, start, until
from preset_archive import write_record
from preset_checks import session_clients
from web import create_app


def check(condition, message):
    if not condition:
        raise RuntimeError(message)


def fixture(index):
    width, height = ((193, 129) if index == 0 else (32, 32) if index in (1, 2)
                     else [(130, 129), (193, 97), (127, 130), (129, 129)][index % 4])
    y, x = np.indices((height, width))
    bgr = np.stack(((x * 7 + y + index) % 256, (y * 9 + index * 3) % 256,
                    (x * y + 19 * index) % 256), axis=2).astype(np.uint8)
    extension = ".jpg" if index % 3 == 0 else ".png"
    ok, data = cv2.imencode(extension, bgr)
    check(ok, "fixture encoding failed")
    operation = "gray" if index % 4 in (0, 3) else "invert"
    priority = "high" if index in (1, 2) or index % 5 in (2, 3) else "normal"
    return data.tobytes(), extension, width, height, operation, priority


def upload(client, index, owner):
    data, extension, width, height, operation, priority = fixture(index)
    response = client.post("/api/jobs", data={"image": (io.BytesIO(data), f"soak-{index}{extension}"),
                           "operation": operation, "priority": priority}, headers={"X-Image-Lab": "1"})
    check(response.status_code == 201, f"upload {index} HTTP {response.status_code}")
    return dict(index=index, owner=owner, width=width, height=height, operation=operation,
                priority=priority, **response.get_json())


def kill_attempt(key, attempt):
    def started():
        return next((event for event in read_events(key)[1] if event["tile"] == 0
                     and event["attempt"] == attempt and event["state"] == "started"), None)
    event = until(f"tile 0 attempt {attempt}", started, 180)
    terminate_attempt(key, 0, attempt, event["pid"])
    print(f"Injected SIGTERM: tile 0 attempt {attempt} PID {event['pid']}", flush=True)


def resources(phase, elapsed):
    # Include the five native daemons and their descendants, even if a child
    # changes its process group. A daemon's private session also catches orphans.
    roots = {p.pid for p in processes}
    table = {}
    for path in Path("/proc").glob("[0-9]*/stat"):
        try:
            fields = path.read_text().rsplit(")", 1)[1].split()
        except (FileNotFoundError, ProcessLookupError):
            continue
        table[int(path.parent.name)] = (int(fields[1]), int(fields[3]), fields[0])
    members = roots | {pid for pid, (_, session, _) in table.items() if session in roots}
    while True:
        children = {pid for pid, (parent, _, _) in table.items() if parent in members}
        if children <= members:
            break
        members |= children

    rows = []
    for pid in sorted(members):
        node = Path("/proc") / str(pid)
        try:
            status = dict(line.split(":", 1) for line in (node / "status").read_text().splitlines())
            try:
                fds = len(list((node / "fd").iterdir()))
            except PermissionError:
                # Linux can revoke /proc/PID/fd access while a child exits.
                if pid in roots:
                    raise
                fds = None
            rows.append(dict(pid=pid, ppid=int(status["PPid"]), name=status["Name"].strip(), zombie=status["State"].strip().startswith("Z"),
                             fds=fds, rss_kib=int(status.get("VmRSS", "0").split()[0])))
        except (FileNotFoundError, ProcessLookupError):
            continue
    check(roots <= {r["pid"] for r in rows if not r["zombie"]}, "a persistent native daemon exited")
    return dict(phase=phase, elapsed_s=round(elapsed, 2), processes=len(rows),
                workers=sum(r["name"] == "af-image-worker" for r in rows),
                zombies=sum(r["zombie"] for r in rows), fds=sum(r["fds"] for r in rows if r["fds"] is not None),
                unreadable_fd_counts=sum(r["fds"] is None for r in rows),
                rss_kib=sum(r["rss_kib"] for r in rows), daemons=[r for r in rows if r["pid"] in roots],
                descendants=[r for r in rows if r["pid"] not in roots])


def verify_output(job, result_png, root):
    data, extension, width, height, operation, _ = fixture(job["index"])
    key = job["key"]
    decoded = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
    expected = serial_reference(decoded, operation)
    actual = cv2.imdecode(np.frombuffer(result_png, np.uint8), cv2.IMREAD_UNCHANGED)
    shape_ok = actual is not None and actual.shape == expected.shape and actual.dtype == expected.dtype
    differences = int(np.count_nonzero(np.any(actual != expected, axis=2))) if shape_ok else width * height
    events = read_events(key, root=root)[1]
    tiles = math.ceil(width / 64) * math.ceil(height / 64)
    commits = [e for e in events if e["state"] == "committed"]
    counts = Counter(e["tile"] for e in commits)
    target = job["index"] == 0
    expected_files = {"manifest", "source.rgb", "result.png", "attempts.bin", "original" + extension}
    expected_files.update(f"tile-{i}.rgb" for i in range(tiles))
    files = set(names(root / key, root=root))
    expected_attempts = [1] * tiles
    if target:
        expected_attempts[0] = 3
    # The native store uses a packed table of host-native int32 attempt numbers.
    table = read(root / key, "attempts.bin", root=root) if "attempts.bin" in files else b""
    attempt_table_ok = (len(table) == tiles * 4 and
                        np.frombuffer(table, dtype="=i4").tolist() == expected_attempts)
    job.update(tiles=tiles, pixels=width * height, different_pixels=differences, shape_ok=shape_ok,
               missing_tiles=sorted(set(range(tiles)) - counts.keys()),
               unexpected_tiles=sorted(counts.keys() - set(range(tiles))),
               duplicate_commits=sum(n - 1 for n in counts.values()), commits=len(commits),
               incorrect_commit_attempts=sum(e["attempt"] != (3 if target and e["tile"] == 0 else 1) for e in commits),
               requeues=sum(e["state"] == "requeued" for e in events),
               unexpected_files=sorted(files - expected_files), missing_files=sorted(expected_files - files),
               attempt_table_ok=attempt_table_ok, sha256=hashlib.sha256(result_png).hexdigest(),
               last_commit_ms=max((e["time_ms"] for e in commits), default=None))


def recovery_evidence(jobs):
    records = read_events(jobs[0]["key"])[1]
    tile = [e for e in records if e["tile"] == 0]
    starts = [e for e in tile if e["state"] == "started"]
    exits = [e for e in tile if e["state"] == "signal-15"]
    commits = [e for e in tile if e["state"] == "committed"]
    required = []
    for attempt in (1, 2, 3):
        required += [(attempt, s) for s in (("dispatched", "started", "signal-15", "requeued") if attempt < 3
                                            else ("dispatched", "started", "exit-0", "committed"))]
    states = {s for _, s in required}
    chain_ok = [(e["attempt"], e["state"]) for e in tile if e["state"] in states] == required
    peers = []
    if len(exits) == 2 and len(commits) == 1:
        for j in jobs[1:]:
            window = [e for e in read_events(j["key"])[1] if e["state"] == "committed"
                      and exits[0]["time_ms"] < e["time_ms"] < commits[0]["time_ms"]]
            if window:
                peers.append(dict(index=j["index"], key=j["key"], commits=len(window),
                                  first_ms=window[0]["time_ms"], last_ms=window[-1]["time_ms"],
                                  finished_before_target=exits[0]["time_ms"] < (j.get("last_commit_ms") or 0) < commits[0]["time_ms"]))
    windows = []
    if len(exits) == 2 and len(commits) == 1:
        for exit_event, before in zip(exits, (exits[1], commits[0])):
            start_ms = exit_event["time_ms"]
            end_ms = before["time_ms"]
            finished = sorted((j["last_commit_ms"], j["index"]) for j in jobs[1:]
                              if start_ms < (j.get("last_commit_ms") or 0) < end_ms)
            windows.append(dict(failed_attempt=exit_event["attempt"], duration_ms=end_ms - start_ms,
                                completed_peer_indices=[index for _, index in finished],
                                first_peer_completion_ms=finished[0][0] - start_ms if finished else None))
    return dict(key=jobs[0]["key"], tile=0, events=tile, pids=[e["pid"] for e in starts],
                valid_chain=chain_ok and len({e["pid"] for e in starts}) == 3
                and [e["pid"] for e in exits] == [e["pid"] for e in starts[:2]],
                peer_progress=peers, windows_after_failures=windows)


def exercise(root, args, report):
    import af

    clients = session_clients(create_app(), ("alice", "user"), ("bob", "user"), ("manager", "admin"))
    jobs = report["jobs"]
    pending = {}
    owners = ("alice", "bob")
    samples = report["resources"]
    clock = time.monotonic()
    elapsed = lambda: time.monotonic() - clock

    def observe(phase):
        row = resources(phase, elapsed())
        samples.append(row)
        with (root / "resources.jsonl").open("a") as stream:
            stream.write(json.dumps(row) + "\n")

    def admit(job):
        pending[job["id"]] = job
        jobs.append(job)
        with (root / "admissions.jsonl").open("a") as stream:
            stream.write(json.dumps(job) + "\n")

    for i in range(3):
        observe("baseline")
        time.sleep(1)
    report["initial_free_blocks"] = int(fs("free"))
    os.environ["IMAGE_LAB_DEMO_DELAY_MS"] = "6000"
    admit(upload(clients[0], 0, owners[0]))
    os.environ["IMAGE_LAB_DEMO_DELAY_MS"] = "0"
    for attempt in (1, 2):
        kill_attempt(jobs[0]["key"], attempt)
        observe("injection")
        admit(upload(clients[1], attempt, owners[1]))
    ids = {j["id"] for j in jobs}
    last_sample = elapsed()
    next_progress = 20
    schedule = time.monotonic()
    # Release pairs throughout the requested window. Limit in-flight jobs
    # rather than accumulating an unbounded queue on a slower host.
    pairs = math.ceil((args.jobs - 3) / 2)
    period = args.minutes * 60 / max(1, pairs - 1)
    deadline = schedule + args.minutes * 60 + args.drain_timeout
    with ThreadPoolExecutor(max_workers=2) as pool:
        while pending or len(jobs) < args.jobs:
            now = time.monotonic()
            check(now < deadline, f"workload timed out with {len(pending)} active, {len(jobs)} submitted")
            if elapsed() - last_sample >= 5:
                observe("load")
                last_sample = elapsed()
            index = len(jobs)
            if index < args.jobs and len(pending) <= 10 and now >= schedule + ((index - 3) // 2) * period:
                requests = [pool.submit(upload, clients[i], index + i, owners[i])
                            for i in range(min(2, args.jobs - index))]
                for request in requests:
                    j = request.result()
                    check(j["id"] not in ids, f"duplicate native job ID {j['id']}")
                    ids.add(j["id"])
                    admit(j)
            if pending:
                response = af.Cmd().getJobList(ids=list(pending))
                check(response is not None, "native job query failed")
                for item in response:
                    state = item.get("state", "").split()
                    if "DON" in state or "ERR" in state:
                        job = pending.pop(item["id"])
                        job["state"] = state
                        if "DON" in state:
                            response = clients[owners.index(job["owner"])].get(f"/api/jobs/{job['key']}/download")
                            check(response.status_code == 200, f"{job['key']} owner download HTTP {response.status_code}")
                            verify_output(job, response.data, root)
                        with (root / "outcomes.jsonl").open("a") as stream:
                            stream.write(json.dumps(job) + "\n")
            completed = len(jobs) - len(pending)
            if completed >= next_progress:
                print(f"{elapsed():.0f}s: {completed}/{args.jobs} terminal, {len(pending)} in flight", flush=True)
                next_progress += 20
            if len(jobs) < args.jobs or pending:
                time.sleep(min(1, max(0.15, period)))
    report["load_elapsed_s"] = round(elapsed(), 2)
    report["recovery"] = recovery_evidence(jobs)
    queue = clients[2].get("/api/queue")
    check(queue.status_code == 200, "could not inspect scheduler queue")
    report["ready_tiles_after"] = queue.get_json()["total"]

    def workers_idle():
        response = clients[2].get("/api/workers")
        if response.status_code == 200:
            rows = response.get_json()
            if len(rows) == 4 and all(row["state"] == "idle" for row in rows):
                return rows
    report["idle_workers"] = until("four idle native renders after drain", workers_idle, 40)
    observe("drained")
    for _ in range(3):
        time.sleep(5)
        observe("settled")
    report["retained_free_blocks"] = int(fs("free"))


def verify_reclamation(root, report):
    # Erase only known job files on a restored private COPY of this run.
    # Keep the original mirror, event logs, and retained results available for review.
    with tempfile.TemporaryDirectory(dir=root) as scratch:
        copy = Path(scratch) / "restored"
        copy.mkdir()
        backup = Path(scratch) / "backup.img"
        fs("backup", backup)
        fs("restore", backup, copy)
        for job in report["jobs"]:
            directory = root / job["key"]
            for name in names(directory, root=copy):
                fs("rm", f"/{directory.name}/{name}", root=copy)
            fs("rm", f"/{directory.name}", root=copy)
        report["copy_remaining_entries"] = fs("list", "/", root=copy).decode().splitlines()
        report["copy_free_blocks_after_cleanup"] = int(fs("free", root=copy))


def summarize(report):
    """Use the same observed idle ranges for repeat runs, without assuming RSS must shrink."""
    jobs = report["jobs"]
    samples = report["resources"]
    resources_by_metric = {}
    for metric in ("processes", "workers", "zombies", "fds", "rss_kib"):
        baseline = [r[metric] for r in samples if r["phase"] == "baseline"]
        settled = [r[metric] for r in samples if r["phase"] == "settled"]
        peak = max(r[metric] for r in samples if r["phase"] in ("injection", "load"))
        resources_by_metric[metric] = {
            "baseline_range": [min(baseline), max(baseline)], "peak_sampled": peak,
            "settled_range": [min(settled), max(settled)], "median_change": median(settled) - median(baseline),
            "settled_median_at_or_below_baseline_max": median(settled) <= max(baseline),
        }
    return {
        "checks": report["checks"], "load_elapsed_s": report["load_elapsed_s"],
        "jobs": len(jobs), "done": sum("DON" in j["state"] for j in jobs),
        "by_owner": dict(Counter(j["owner"] for j in jobs)),
        "by_priority": dict(Counter(j["priority"] for j in jobs)),
        "pixels_checked": sum(j.get("pixels", 0) for j in jobs),
        "wrong_pixels": sum(j.get("different_pixels", 0) for j in jobs),
        "tiles_checked": sum(j.get("tiles", 0) for j in jobs),
        "commits": sum(j.get("commits", 0) for j in jobs),
        "duplicates": sum(j.get("duplicate_commits", 0) for j in jobs),
        "missing": sum(len(j.get("missing_tiles", [])) for j in jobs),
        "requeues": sum(j.get("requeues", 0) for j in jobs),
        "recovery": report["recovery"], "ready_after_drain": report["ready_tiles_after"],
        "resource_samples": len(samples), "native_resources": resources_by_metric,
        "samples_with_unreadable_child_fds": sum(bool(r["unreadable_fd_counts"]) for r in samples),
        "free_image_blocks": {name: report[name] for name in
                              ("initial_free_blocks", "retained_free_blocks", "copy_free_blocks_after_cleanup")},
    }


def verdict(report):
    jobs = report["jobs"]
    recovery = report["recovery"]
    settled = [r for r in report["resources"] if r["phase"] == "settled"]
    checks = dict(unique_jobs=len({j["key"] for j in jobs}) == len({j["id"] for j in jobs}) == len(jobs),
                  attempt_tables=all(j.get("attempt_table_ok") for j in jobs),
                  all_done=len(jobs) == report["settings"]["jobs"] and all("DON" in j["state"] and "ERR" not in j["state"] for j in jobs),
                  pixels=all(j.get("shape_ok") and j["different_pixels"] == 0 for j in jobs),
                  exactly_once=all(j.get("commits") == j.get("tiles") and not any(j.get(field, True) for field in
                                   ("missing_tiles", "unexpected_tiles", "duplicate_commits", "incorrect_commit_attempts",
                                    "unexpected_files", "missing_files")) for j in jobs),
                  isolated_retries=recovery["valid_chain"] and all(j["requeues"] == (2 if j["index"] == 0 else 0)
                                                                   for j in jobs if "requeues" in j),
                  peer_progress=len(recovery["windows_after_failures"]) == 2
                                and all(w["completed_peer_indices"] for w in recovery["windows_after_failures"]),
                  queue_empty=report["ready_tiles_after"] == 0,
                  children_reaped=all(r["processes"] == 5 and not r["workers"] and not r["zombies"] for r in settled),
                  disk_reclaimed=report["copy_free_blocks_after_cleanup"] == report["initial_free_blocks"]
                                 and not report["copy_remaining_entries"])
    return checks


def recheck(root):
    """Replay stored pixels, files and events; keep the initial run record intact."""
    source = root / "report.json"
    report = json.loads(source.read_text())
    check("checks" in report, "the original run did not reach its final checks")
    os.environ["IMAGE_LAB_ROOT"] = str(root)
    matching = True
    for job in report["jobs"]:
        if "DON" in job["state"]:
            original_hash = job["sha256"]
            verify_output(job, read(root / job["key"], "result.png", root=root), root)
            matching = matching and job["sha256"] == original_hash
    report["recovery"] = recovery_evidence(report["jobs"])
    checks = verdict(report)
    checks["matches_owner_downloads"] = matching
    report.update(checks=checks, passed=all(checks.values()),
                  original_report_sha256=hashlib.sha256(source.read_bytes()).hexdigest())
    write_record(root / "audit.json", report)
    write_record(root / "summary.json", summarize(report))
    print(json.dumps(checks), flush=True)
    return 0 if report["passed"] else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--jobs", type=int, default=200)
    parser.add_argument("--minutes", type=float, default=30, help="arrival window for paired submissions")
    parser.add_argument("--drain-timeout", type=int, default=900, help="extra seconds for slower hosts")
    parser.add_argument("--recheck", type=Path, metavar="RUN_DIR", help="re-audit the retained mirror and TSV logs")
    args = parser.parse_args()
    if args.recheck is not None:
        return recheck(args.recheck.resolve())
    if args.jobs < 6 or not math.isfinite(args.minutes) or args.minutes < 0 or args.drain_timeout < 1:
        parser.error("need at least 6 jobs, a nonnegative finite window, and a positive drain timeout")
    OUT.mkdir(exist_ok=True)
    root = Path(tempfile.mkdtemp(prefix="fault-soak-", dir=OUT))
    print(f"Evidence: {root}", flush=True)
    blocks = max(2048, args.jobs * 96)
    if blocks > 262144:
        parser.error("workload exceeds supported image capacity")
    report = dict(settings=dict(jobs=args.jobs, minutes=args.minutes, renders=4, image_blocks=blocks,
                                max_in_flight=12, policy="priority", target_delay_ms=6000, other_delay_ms=0,
                                kernel=platform.release(), cpus=len(os.sched_getaffinity(0))),
                  jobs=[], resources=[], passed=False)
    os.environ.update(IMAGE_LAB_SCHEDULER="priority", IMAGE_LAB_AUTH_DB=str(root / "auth.sqlite"))
    os.environ.pop("IMAGE_LAB_PRESET_ROOT", None)
    try:
        start(root, workers=4, image_blocks=blocks)
        exercise(root, args, report)
        verify_reclamation(root, report)
        checks = verdict(report)
        report.update(checks=checks, passed=all(checks.values()))
        write_record(root / "summary.json", summarize(report))
        print(json.dumps(checks), flush=True)
    except Exception as error:
        report["error"] = str(error)
        raise
    finally:
        try:
            write_record(root / "report.json", report)
        finally:
            shutdown()
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
