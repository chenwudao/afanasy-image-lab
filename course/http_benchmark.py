"""Replay the same two-user HTTP trace under FIFO and strict tile priority on fresh farms."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from hashlib import sha256
from http.client import HTTPConnection
from http.cookies import SimpleCookie
from io import BytesIO
import json
import math
import os
from pathlib import Path
import platform
import secrets
import tempfile
import threading
import time

from integration import OUT, start, shutdown
from schedule_audit import audit_schedule
from tile_layout import tile_count
from workload_benchmark import latency_summary

OWNERS = ("alice", "bob")
FILENAME = "scan"  # Intentionally identical even for PNG and JPEG. The service detects the codec.


def check(condition, message):
    if not condition:
        raise ValueError(message)


class Client:
    """An ordinary signed-in user. Each request has its own real loopback connection."""
    def __init__(self, port):
        self.port = port
        self.cookie = ""

    def request(self, method, path, body=None, content_type=None, timeout=20):
        headers = {"Cookie": self.cookie, "X-Image-Lab": "1"}
        if content_type:
            headers["Content-Type"] = content_type
        connection = HTTPConnection("127.0.0.1", self.port, timeout=timeout)
        try:
            connection.request(method, path, body=body, headers=headers)
            response = connection.getresponse()
            return response.status, response.read(), response.getheader("Set-Cookie")
        finally:
            connection.close()

    def get(self, path):
        status, body, _ = self.request("GET", path)
        check(status == 200, f"GET {path}: HTTP {status}")
        return body

    def login(self, owner, password):
        body = json.dumps(dict(name=owner, password=password)).encode()
        code, reply, header = self.request("POST", "/api/login", body, "application/json")
        check(code == 200 and json.loads(reply) == dict(name=owner, role="user"), "login failed")
        cookie = SimpleCookie(header)
        self.cookie = "; ".join(f"{k}={v.value}" for k, v in cookie.items())
        check(json.loads(self.get("/api/me")) == dict(name=owner, role="user"), "wrong session identity")


@contextmanager
def serve():
    from werkzeug.serving import WSGIRequestHandler, make_server
    from web import account, create_app

    passwords = {owner: secrets.token_urlsafe(18) for owner in OWNERS}
    for owner, password in passwords.items():
        account(owner, password, "user")
    class QuietHandler(WSGIRequestHandler):
        def log_request(self, code="-", size="-"):
            pass
    server = make_server("127.0.0.1", 0, create_app(urgent_limit=None), threaded=True, request_handler=QuietHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        clients = {owner: Client(server.server_port) for owner in OWNERS}
        for owner, client in clients.items():
            client.login(owner, passwords[owner])
        yield clients
    finally:
        server.shutdown()
        thread.join()
        server.server_close()


def fixtures(args):
    import cv2
    import numpy as np
    from image_acceptance import serial_reference
    from werkzeug.datastructures import FileStorage
    from werkzeug.test import encode_multipart

    jobs = []
    trace = []
    if args.rates:
        for stage, rate in enumerate(args.rates):
            for index in range(math.ceil(args.stage_seconds * rate)):
                offset = (stage * args.stage_seconds + index / rate) * 1000
                uid = len(trace) % 2
                priority = "high" if (len(trace)//2 + uid) % 2 else "normal"
                trace.append((uid, priority, offset, 65, 63, len(trace)//2, stage + 1))
    else:
        for priority, count, offset in (("normal", args.background_per_user, 0),
                                        ("high", args.urgent_per_user, args.late_ms)):
            for batch in range(count):
                for uid in range(len(OWNERS)):
                    w, h = (257 + uid * 2, 193) if priority == "normal" else (65, 63 + uid * 2)
                    trace.append((uid, priority, offset, w, h, batch, 1 + int(priority == "high")))
    for uid, priority, offset, w, h, batch, stage in trace:
        index = len(jobs)
        variant = (uid + batch + (priority == "high" and not args.rates)) % 2
        codec, op, mime = ((".jpg", "invert", "image/jpeg") if variant
                           else (".png", "gray", "image/png"))
        rng = np.random.default_rng(args.seed + index)
        source = rng.integers(0, 256, (h, w, 3), dtype=np.uint8)
        ok, encoded = cv2.imencode(codec, source)
        check(ok, "could not encode fixture")
        data = encoded.tobytes()
        decoded = cv2.imdecode(encoded, cv2.IMREAD_COLOR)
        expected = serial_reference(decoded, op)
        upload = FileStorage(BytesIO(data), filename=FILENAME, content_type=mime)
        boundary, body = encode_multipart(dict(image=upload, operation=op, priority=priority))
        meta = dict(index=index, owner=OWNERS[uid], priority=priority, planned_ms=offset, stage=stage,
                    codec=codec, operation=op, width=w, height=h, filename=FILENAME,
                    input_sha256=sha256(data).hexdigest(), expected_pixel_sha256=sha256(expected.tobytes()).hexdigest())
        jobs.append((meta, body, f"multipart/form-data; boundary={boundary}", expected))
    return jobs


def submit_and_download(fixture, row, client, barrier, epoch, deadline, poll_ms):
    import cv2
    import numpy as np

    meta, body, mime, expected = fixture
    elapsed = lambda: round((time.monotonic() - epoch) * 1000, 3)
    try:
        barrier.wait(timeout=30)
        time.sleep(max(0, epoch + meta["planned_ms"]/1000 - time.monotonic()))
        row["http_send_ms"] = elapsed()
        status, response, _ = client.request("POST", "/api/jobs", body, mime)
        row.update(upload_http=status, http_ack_ms=elapsed())
        check(status == 201, f"POST /api/jobs: HTTP {status}")
        reply = json.loads(response)
        row.update(key=reply["key"], native_id=reply["id"], status="pending")
        path = "/api/jobs/" + row["key"]
        while time.monotonic() < deadline:
            detail = json.loads(client.get(path))
            for key in ("owner", "operation", "priority", "filename", "width", "height"):
                check(detail[key] == row[key], f"wrong job {key}")
            row["side"] = detail["side"]
            if detail["complete"]:
                result = client.get(path + "/download")
                row["download_received_ms"] = elapsed()
                actual = cv2.imdecode(np.frombuffer(result, np.uint8), cv2.IMREAD_UNCHANGED)
                check(actual is not None and actual.shape == expected.shape and actual.dtype == expected.dtype,
                      "wrong download shape or dtype")
                row["different_pixels"] = int(np.count_nonzero(np.any(actual != expected, axis=2)))
                check(row["different_pixels"] == 0, "download differs from whole-image serial reference")
                row["validated_ms"] = elapsed()
                row.update(status="validated", png_sha256=sha256(result).hexdigest(),
                           user_turnaround_ms=round(row["validated_ms"]-row["http_send_ms"], 3))
                return
            time.sleep(poll_ms / 1000)
        row["status"] = "pending_at_deadline"
    except Exception as exc:
        row.update(status="error", failed_ms=elapsed(), error=f"{type(exc).__name__}: {exc}")


def inspect_results(fixtures_, rows, clients, deadline):
    import cv2
    import numpy as np

    routes = ("", "/events", "/tiles/0", "/download")
    audit = []
    events = {}
    for owner, client in clients.items():
        expected_keys = {r["key"] for r in rows if r["owner"] == owner and "key" in r}
        listed = json.loads(client.get("/api/jobs"))
        admin_denials = {path: client.request("GET", path)[0] for path in ("/api/workers", "/api/queue")}
        if expected_keys:
            # Invalid attempt body cannot terminate a real process even if access control regresses.
            path = "/api/jobs/"+min(expected_keys)+"/terminate"
            admin_denials["terminate"] = client.request("POST", path, b"{}", "application/json")[0]
        audit.append(dict(owner=owner, own_list_exact={v["key"] for v in listed} == expected_keys
                          and all(v["owner"] == owner for v in listed), admin_denials=admin_denials))
        for row, fixture in zip(rows, fixtures_):
            if "key" not in row:
                continue
            path = "/api/jobs/" + row["key"]
            if row["owner"] != owner:
                codes = {route or "/detail": client.request("GET", path+route)[0] for route in routes}
                audit.append(dict(owner=owner, target=row["key"], cross_status=codes))
                continue
            if row["status"] == "pending_at_deadline":
                native = next((v["state"] for v in listed if v["key"] == row["key"]), "")
                row["native_state_at_inspection"] = native
                if "ERR" in native.split():
                    row.update(status="error", error="native job ended in ERR")
            if row["status"] == "validated":
                detail = json.loads(client.get(path))
                side = detail["side"]
                png = client.get(path+"/tiles/0")
                preview = cv2.imdecode(np.frombuffer(png, np.uint8), cv2.IMREAD_UNCHANGED)
                row["preview_matches"] = np.array_equal(preview, fixture[3][:side, :side])
            # The native server can acknowledge the final worker after result.png becomes downloadable.
            while True:
                records = json.loads(client.get(path+"/events"))["events"]
                expected_tiles = (math.ceil(row["width"] / row["side"]) * math.ceil(row["height"] / row["side"])
                                  if "side" in row else 0)
                commits = [e["tile"] for e in records if e["state"] == "committed"]
                if row["status"] != "validated" or len(commits) >= expected_tiles or time.monotonic() >= deadline:
                    break
                time.sleep(.1)
            dispatch = [e for e in records if e["state"] == "dispatched"]
            queued = [e for e in records if e["state"] == "queued"]
            row["unique_commits_ok"] = Counter(commits) == Counter(range(expected_tiles)) if expected_tiles else False
            if queued and dispatch:
                row["queue_to_first_dispatch_ms"] = min(e["time_ms"] for e in dispatch) - min(e["time_ms"] for e in queued)
            events[row["key"]] = records
    return audit, events


def pressure(rows, events, workers):
    """Use strict timestamp comparisons so events tied within one millisecond never prove overlap."""
    tiles = {}
    for row in rows:
        for e in events.get(row.get("key"), []):
            if e["state"] in ("queued", "dispatched", "committed"):
                tile = tiles.setdefault((row["index"], e["tile"]), {"priority": row["priority"]})
                tile[e["state"]] = e["time_ms"]
                if e["state"] == "dispatched":
                    tile["worker"] = e["worker"]
    high_admission = min((t["queued"] for t in tiles.values() if t["priority"] == "high" and "queued" in t),
                         default=None)
    low = [t for t in tiles.values() if t["priority"] == "normal"]
    ready, in_flight = [], []
    if high_admission is not None:
        ready = [t for t in low if t.get("queued", math.inf) < high_admission < t.get("dispatched", math.inf)]
        in_flight = [t for t in low if t.get("dispatched", math.inf) < high_admission < t.get("committed", math.inf)]
    early_workers = sorted({t["worker"] for t in low if t.get("worker") and high_admission is not None
                            and t["dispatched"] < high_admission})
    return dict(first_high_queued_epoch_ms=high_admission, older_normal_tiles_still_ready=len(ready),
                normal_tiles_dispatched_uncommitted=len(in_flight), workers_used_before_high=early_workers,
                all_slots_used_before_high=len(early_workers) == workers,
                queue_pressure_witness=bool(ready) and len(early_workers) == workers)


def summarize(rows):
    groups = {}
    for field in ("owner", "priority"):
        groups[field] = {}
        for value in sorted({r[field] for r in rows}):
            group = [r for r in rows if r[field] == value]
            outcomes = Counter(r["status"] for r in group)
            item = dict(planned=len(group), outcomes=dict(outcomes))
            for metric in ("queue_to_first_dispatch_ms", "user_turnaround_ms"):
                item[metric] = latency_summary([r[metric] for r in group if metric in r])
            groups[field][value] = item
    return groups


def rate_stages(rates, seconds, rows, events, epoch_wall_ms):
    """Reconstruct half-open observation windows; draining afterwards contributes no window throughput."""
    transitions = sorted((e["time_ms"] - epoch_wall_ms, 1 if e["state"] in ("queued", "requeued") else -1)
                         for records in events.values() for e in records
                         if e["state"] in ("queued", "requeued", "dispatched"))

    def accepted(r):
        return r["http_ack_ms"] if r.get("upload_http") == 201 else math.inf

    def backlog(at):
        return sum(accepted(r) < at <= min(r.get("validated_ms", math.inf), r.get("failed_ms", math.inf))
                   for r in rows)

    def window(begin, end):
        validated = [r for r in rows if begin <= r.get("validated_ms", math.inf) < end]
        sent = sum(begin <= r.get("http_send_ms", math.inf) < end for r in rows)
        planned = sum(begin <= r["planned_ms"] < end for r in rows)
        admitted = sum(begin <= accepted(r) < end for r in rows)
        start_backlog, end_backlog = backlog(begin), backlog(end)
        span = (end - begin)/1000
        return dict(begin_ms=begin, end_ms=end, planned=planned, sent=sent, admitted=admitted,
                    verified=len(validated), offered_jobs_s=sent/span, verified_jobs_s=len(validated)/span,
                    verified_mpix_s=sum(r["width"]*r["height"] for r in validated)/1e6/span,
                    validation_failures=sum(begin <= r.get("failed_ms", math.inf) < end for r in rows),
                    pending_http_start=start_backlog, pending_http_end=end_backlog,
                    pending_drift_jobs_s=(end_backlog-start_backlog)/span,
                    ready_tiles_start=sum(delta for t,delta in transitions if t < begin),
                    ready_tiles_end=sum(delta for t,delta in transitions if t < end))

    result = []
    for index, rate in enumerate(rates):
        begin = index*seconds*1000
        middle = begin + seconds*500
        end = (index+1)*seconds*1000
        windows = [window(begin, middle), window(middle, end)]
        total = window(begin, end)
        # Short stages, client-side pacing failures or a transient first burst cannot establish a knee.
        # Require enough observations in BOTH halves, with the offered trace actually reaching the service.
        adequate = all(w["planned"] >= 3 and abs(w["sent"]-w["planned"]) <= 1
                       and abs(w["admitted"]-w["sent"]) <= 1 and not w["validation_failures"] for w in windows)
        outcome = "inconclusive"
        if adequate and all(w["pending_drift_jobs_s"] > 0 for w in windows):
            outcome = "growing"
        elif adequate and all(w["pending_http_end"] <= 2 for w in windows) and total["pending_http_end"] <= total["pending_http_start"]+1:
            outcome = "kept_up"
        result.append(dict(stage=index+1, target_jobs_s=rate, classification=outcome, total=total, windows=windows))
    return result


def saturation(trials, planned_rounds):
    result = {}
    for policy in ("fifo", "priority"):
        selected = [t for t in trials if t["policy"] == policy]
        brackets = []
        for trial_ in selected:
            stages = trial_.get("rate_stages", [])
            adjacent = [(a["target_jobs_s"], b["target_jobs_s"]) for a,b in zip(stages, stages[1:])
                        if a["classification"] == "kept_up" and b["classification"] == "growing"]
            brackets.append(adjacent[0] if len(adjacent) == 1 and trial_["ok"] else None)
        replicated = (len(selected) == planned_rounds and len(selected) >= 2 and all(brackets)
                      and len(set(brackets)) == 1)
        result[policy] = dict(status="observed_interval" if replicated else "inconclusive",
                              jobs_per_second_interval=brackets[0] if replicated else None,
                              per_round_brackets=brackets)
    return result


def trial(args, folder, policy, fixtures_):
    rows = [dict(meta, status="not_sent") for meta, *_ in fixtures_]
    report = dict(directory=folder.name, policy=policy, jobs=rows, ok=False)
    try:
        os.environ.update(IMAGE_LAB_SCHEDULER=policy, IMAGE_LAB_DEMO_DELAY_MS="0")
        for variable in ("IMAGE_LAB_AUTH_DB", "IMAGE_LAB_PRESET_ROOT"):
            os.environ.pop(variable, None)
        start(folder, workers=4, image_blocks=args.image_blocks)
        with serve() as clients:
            epoch = time.monotonic() + .2
            epoch_wall_ms = time.time_ns()/1e6 + (epoch - time.monotonic())*1000
            duration = len(args.rates)*args.stage_seconds if args.rates else args.late_ms/1000
            deadline = epoch + duration + args.timeout
            barrier = threading.Barrier(len(rows))
            with ThreadPoolExecutor(max_workers=len(rows)) as pool:
                futures = [pool.submit(submit_and_download, f, r, clients[r["owner"]], barrier,
                                       epoch, deadline, args.poll_ms) for r, f in zip(rows, fixtures_)]
                for future in futures:
                    future.result()
            audit, events = inspect_results(fixtures_, rows, clients, deadline)
            report.update(access_checks=audit, native_events=events, pressure=pressure(rows, events, 4))
            report["schedule_audit"] = audit_schedule(policy, (
                (r["priority"], tile_count(r["width"], r["height"], r["side"]) if "side" in r else None,
                 events.get(r.get("key"), [])) for r in rows))
            normal = [r for r in rows if r["priority"] == "normal" and "http_ack_ms" in r]
            overlapped = any(a["owner"] != b["owner"] and
                             max(a["http_send_ms"], b["http_send_ms"]) < min(a["http_ack_ms"], b["http_ack_ms"])
                             for a in normal for b in normal)
            report["observed_cross_user_upload_overlap"] = overlapped
            if args.rates:
                report["rate_stages"] = rate_stages(args.rates, args.stage_seconds, rows, events, epoch_wall_ms)
            staged_ok = bool(args.rates) or (overlapped and report["pressure"]["queue_pressure_witness"])
            report["ok"] = (staged_ok and report["schedule_audit"]["ok"] is not False
                            and len({r.get("key") for r in rows}) == len(rows)
                            and all(r["status"] == "validated" and r.get("preview_matches")
                                    and r.get("unique_commits_ok") and r.get("queue_to_first_dispatch_ms", -1) >= 0
                                    for r in rows)
                            and all(a.get("own_list_exact", True) and
                                    all(code == 404 for code in a.get("cross_status", {}).values()) and
                                    all(code == 403 for code in a.get("admin_denials", {}).values()) for a in audit))
    except Exception as exc:
        report["error"] = f"{type(exc).__name__}: {exc}"
    finally:
        shutdown()
    report["groups"] = summarize(rows)
    return report


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--rounds", type=int, default=1)
    p.add_argument("--background-per-user", type=int, default=1)
    p.add_argument("--urgent-per-user", type=int, default=1)
    p.add_argument("--rates", nargs="+", type=float, help="run an open-loop staircase at these aggregate jobs/s")
    p.add_argument("--stage-seconds", type=float, default=12, help="duration at each rate")
    p.add_argument("--late-ms", type=int, default=2500, help="fixed open-loop high-priority send offset")
    p.add_argument("--timeout", type=int, default=240, help="seconds after the urgent wave to finish validation")
    p.add_argument("--poll-ms", type=int, default=300)
    p.add_argument("--image-blocks", type=int, default=16384)
    p.add_argument("--seed", type=int, default=47)
    p.add_argument("--output-parent", type=Path, default=OUT)
    args = p.parse_args()
    if min(args.background_per_user, args.urgent_per_user, args.rounds, args.late_ms, args.poll_ms, args.timeout) < 1:
        p.error("counts, offsets, polling interval and timeout must be positive")
    if args.background_per_user + args.urgent_per_user > 16 or not 16 <= args.image_blocks <= 262144 or args.seed < 0:
        p.error("use up to 16 jobs per user, 16..262144 disk blocks and a nonnegative seed")
    if args.rates and (not math.isfinite(args.stage_seconds) or args.stage_seconds <= 0
                       or any(not math.isfinite(r) or r <= 0 for r in args.rates)
                       or any(a >= b for a, b in zip(args.rates, args.rates[1:]))
                       or sum(math.ceil(args.stage_seconds*r) for r in args.rates) > 128):
        p.error("use increasing positive rates, positive finite duration and at most 128 jobs per staircase")
    args.output_parent.mkdir(parents=True, exist_ok=True)
    output = Path(tempfile.mkdtemp(prefix="http-", dir=args.output_parent)).resolve()
    summary = dict(settings=dict(vars(args), output_parent=str(args.output_parent), workers=4,
                                 demo_delay_ms=0, platform=platform.platform()), trials=[])
    fixtures_ = fixtures(args)
    print(f"HTTP benchmark evidence: {output}", flush=True)
    for n in range(1, args.rounds+1):
        for policy in (("fifo", "priority") if n % 2 else ("priority", "fifo")):
            folder = output / f"round-{n}-{policy}"
            folder.mkdir()
            result = trial(args, folder, policy, fixtures_)
            result["round"] = n
            summary["trials"].append(result)
            if args.rates:
                summary["saturation"] = saturation(summary["trials"], args.rounds)
            (output / "results.json").write_text(json.dumps(summary, indent=2)+"\n", encoding="utf-8")
            print(f"{folder.name}: {'PASS' if result['ok'] else 'FAIL'} {result.get('error', '')}", flush=True)
    return 0 if all(t["ok"] for t in summary["trials"]) else 1


if __name__ == "__main__":
    raise SystemExit(main())
