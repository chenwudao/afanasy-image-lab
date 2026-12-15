"""Deterministic HTTP workloads over the project's isolated benchmark cluster."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, closing
import hashlib
import json
import os
from pathlib import Path
import random
import sqlite3
import statistics
from threading import Event, Lock, Thread
import time

import cv2
import numpy as np
import requests

from control import read_events
from endurance import check, quantile
from filter_benchmark import benchmark_cluster, cpu_seconds
from hardware_plan import cpu_groups
from image_acceptance import serial_reference
from memory_acceptance import ports
from photo_set import expanded, ROOT
from worker_scaling import login
from preset_archive import write_record
from test_plan import mixed_operations


class Cancelled(Exception):
    pass


def assigned_jobs(w):
    if "operationWeights" in w:
        return [(i % w["users"], op, None) for i, op in enumerate(mixed_operations(w))]
    batches = w.get("assignments")
    if not batches:
        return [(owner, w["operation"], None)
                for _ in range(w["jobsPerUser"]) for owner in range(w["users"])]
    return [(owner, batch[i]["operation"], batch[i]["priority"] == "high")
            for i in range(max(map(len, batches))) for owner, batch in enumerate(batches) if i < len(batch)]


def arrivals(w):
    assignments = assigned_jobs(w)
    jobs = len(assignments)
    rng = random.Random(w["seed"])
    images = list(range({"Natural120-v1": 120, "Kodak24-v1": 24, "SIPI70-v1": 70}[w["dataset"]]))
    if w["selection"] == "shuffle":
        rng.shuffle(images)
    urgent = set(rng.sample(range(jobs), round(w["urgentRatio"] * jobs)))
    at = 0
    for i in range(jobs):
        if w["arrival"] == "fixed-rate":
            at = i / w["rate"]
        if w["arrival"] == "random" and i:
            at += rng.expovariate(w["rate"])
        if w["arrival"] == "periodic":
            at = (i // w["batchSize"]) * w["periodMs"] / 1000
        owner, _, high = assignments[i]
        yield i, owner, images[0 if w["selection"] == "repeat" else i % len(images)], i in urgent if high is None else high, at


def fixture(w, index, verify):
    if w["dataset"] == "SIPI70-v1":
        item = json.loads((ROOT / "sipi70.json").read_bytes())[index]
        name, expected_hash = item["name"], item["sha256"]
        raw = (ROOT / name).read_bytes()
    else:
        name, raw = expanded(index)
        expected_hash = json.loads((ROOT / "natural120.json").read_bytes())["photos"][index]["sha256"]
    if hashlib.sha256(raw).hexdigest() != expected_hash:
        raise ValueError("样本哈希不符 " + name)
    img = cv2.imdecode(np.frombuffer(raw, np.uint8), 1)
    img = cv2.resize(img, tuple(w["resolution"]), interpolation=cv2.INTER_AREA)
    return name, cv2.imencode(".png", img)[1].tobytes(), serial_reference(img, w["operation"]) if verify else None


def verify_events(route, events, backend):
    committed = [e for e in events if e["state"] == "committed"]
    if Counter(e["tile"] for e in committed) != Counter(range(route["tiles"])):
        raise ValueError("缺块或重复提交")
    if backend == "cuda":
        gpu = {(e["tile"], e["attempt"]) for e in events if e["state"] == "cuda-computed"}
        if (route.get("backend") != "cuda" or any(e["state"] == "cuda-fallback" for e in events)
                or any((e["tile"], e["attempt"]) not in gpu for e in committed)):
            raise RuntimeError("未全程使用 CUDA，不计入测试结果")


def panel_sample(root):
    """Read only the fields displayed in replay, from the existing monitor's atomic snapshot."""
    try:
        info = json.loads((root / "memory.json").read_bytes())
    except (OSError, ValueError):
        return None
    keys = ("time_ms", "cpu_pct", "host_memory_pct", "service_cpu_pct", "pss",
            "active_limit", "maximum", "open_fds", "busy", "ready")
    panel = {k: info[k] for k in keys if k in info}
    panel["processes"] = [{k: r.get(k) for k in ("pid", "name", "cpu_pct", "pss")}
                          for r in info.get("process_rows", ())]
    return panel


def trial(row, options, output, progress):
    w, fault = row["workload"], row["fault"]
    m = row["settings"]["manual"]
    args = ports()
    args.live_root = output
    args.test_settings = row["settings"]
    args.test_timeout = options["timeout"]
    args.workers = m.get("workers", "auto")
    allowed = os.sched_getaffinity(0)
    groups = cpu_groups(allowed)
    cpus = [g[0] for g in groups]
    if m.get("cpuMode") == "logical":
        cpus = [g[i] for i in range(max(map(len, groups))) for g in groups if i < len(g)]
    args.test_cpus = cpus[:m.get("cpu", len(cpus))]
    args.cores = len(args.test_cpus)
    jobs = list(arrivals(w))
    deadline = time.monotonic() + options["timeout"]
    ended = Event()

    def guard():
        if ended.is_set() or (output / "cancel").exists():
            raise Cancelled()
        if time.monotonic() >= deadline:
            raise TimeoutError("本组超过设置的超时")

    def wait(until):
        while time.monotonic() < until:
            guard()
            ended.wait(min(.05, max(0, until-time.monotonic())))
        guard()

    args.test_guard = guard
    operations = [op for _, op, _ in assigned_jobs(w)]
    samples = {}
    for i, _, index, _, _ in jobs:
        guard()
        key = (index, operations[i])
        if key not in samples:
            samples[key] = fixture(dict(w, operation=operations[i]), index, options["verifyPixels"])
    flags = ["--attempt-delay-ms", str(fault["delayMs"])]
    with ExitStack() as stack:
        root, admin, cg, mask, url, _ = stack.enter_context(benchmark_cluster(
            args, m.get("backend", "cpu"), False, launcher_args=flags,
            memory_limit=str(m.get("memory", 768))+"M", storage_metrics=True))
        guard()
        effective = check(admin.get(url+"settings/system", timeout=5)).json()["effective"]
        for key in ("workers", "memory", "disk", "pipeline", "scheduler", "cache", "cacheBlocks", "backend", "compute"):
            if key in m and effective.get(key) != m[key]:
                raise RuntimeError(f"{key} 实际值 {effective.get(key)} 不等于请求值 {m[key]}")
        if set(effective["affinity"]) != set(args.test_cpus):
            raise RuntimeError("实际 CPU 绑定与计划不一致")
        if int((cg/"memory.max").read_text()) != m.get("memory", 768)*2**20:
            raise RuntimeError("内存硬上限未生效")
        clients = []
        for i in range(w["users"]):
            guard()
            clients.append(stack.enter_context(login(url, f"client{i}")))
        lock = Lock()
        results, injections, trace = [], [], []
        previews = {}
        live = [dict(user=owner, index=i, operation=operations[i], urgent=high, state="waiting",
                     filename=samples[index, operations[i]][0]) for i,owner,index,high,_ in jobs]
        def snapshot():
            # The viewer can seek inside the current trial without polling the cluster.
            write_record(output / "live.json", dict(group=row["id"], jobs=live, verifyPixels=options["verifyPixels"],
                         faultCount=fault["count"], injections=len(injections), faults=list(injections),
                         epochMs=epoch_ms, trace=trace, effective=effective,
                         elapsed=round(time.monotonic()-origin, 3), memory=trace[-1]["mib"] if trace else None))

        origin = time.monotonic()
        epoch_ms = time.time_ns() // 1_000_000
        cpu = cpu_seconds(cg)

        last_panel = None

        def sample():
            nonlocal last_panel
            now = round((time.monotonic()-origin)*1000)
            used = round(cpu_seconds(cg)-cpu, 6)
            point = dict(ms=now, mib=round(int((cg/"memory.current").read_text())/2**20, 2), cpuSeconds=used)
            if trace and now > trace[-1]["ms"]:
                delta = used-trace[-1]["cpuSeconds"]
                point["cpuPct"] = round(delta*100_000/((now-trace[-1]["ms"])*args.cores), 2)
            panel = panel_sample(root)
            if panel and panel.get("time_ms") != last_panel:
                point["panel"] = panel
                last_panel = panel["time_ms"]
            trace.append(point)

        def monitor():
            last = -1
            while not ended.is_set():
                sample()
                if trace[-1]["ms"] - last >= 300 or last < 0:
                    snapshot()
                    last = trace[-1]["ms"]
                ended.wait(options["sampleMs"]/1000)

        def send(job):
            i, owner, index, high, target = job
            op = operations[i]
            filename, payload, expected = samples[index, op]
            wait(origin + target)
            with requests.Session() as session:
                session.trust_env = False
                session.cookies.update(clients[owner].cookies)
                session.headers["X-Image-Lab"] = "1"
                start = time.monotonic()
                live[i].update(state="sending", sent_ms=(start-origin)*1000)
                response = session.post(url+"jobs", files={"image": (Path(filename).name, payload)},
                                        data=dict(operation=op, priority="high" if high else "normal"),
                                        timeout=30)
                if response.status_code == 429:
                    live[i].update(state="rejected", rejected=True, reason=response.json().get("error"),
                                   done_ms=(time.monotonic()-origin)*1000)
                    return dict(live[i])
                key = check(response).json()["key"]
                # The isolated console records the actual route before returning the key.
                # Poll its event stream, without issuing extra HTTP requests per tile.
                with closing(sqlite3.connect((root/"web.sqlite").as_uri()+"?mode=ro", uri=True)) as db:
                    route = json.loads(db.execute("SELECT decision FROM job_routes WHERE job_key=?", (key,)).fetchone()[0])
                route = {k: route[k] for k in ("mode", "tiles", "side", "rows", "cols", "backend", "compute", "planned_slots", "explanation", "goal") if k in route}
                events = []
                live[i].update(state="queued", key=key, tiles=route["tiles"], committed=0, route=route, events=events)
                cursor = 0
                committed = 0
                while True:
                    guard()
                    cursor, delta = read_events(key, cursor, root=root)
                    events.extend(delta)
                    if len(injections) < fault["count"] and (time.monotonic()-origin)*1000 >= fault["afterMs"]:
                        with lock:
                            for event in reversed(events):
                                if len(injections) >= fault["count"]:
                                    break
                                if event["state"] != "started" or any(
                                    e["tile"] == event["tile"] and e["attempt"] == event["attempt"]
                                    and e["state"] in ("committed", "failed") for e in events):
                                    continue
                                body = {k: event[k] for k in ("tile", "attempt", "pid")}
                                if any(all(old[k] == v for k, v in body.items()) for old in injections):
                                    continue
                                reply = admin.post(url+"jobs/"+key+"/terminate", json=body, timeout=5)
                                if reply.ok:
                                    injections.append(dict(body, key=key, ms=round((time.monotonic()-origin)*1000)))
                                elif reply.status_code != 409:
                                    check(reply)
                                break
                    committed += sum(e["state"] == "committed" for e in delta)
                    if delta:
                        for inj in injections:
                            if inj["key"] != key or "recoveredMs" in inj:
                                continue
                            if any(e["state"]=="committed" and e["tile"]==inj["tile"]
                                   and e["attempt"]>inj["attempt"] for e in delta):
                                inj["recoveredMs"] = round((time.monotonic()-origin)*1000)
                        live[i].update(state="running", committed=committed, pid=next((e["pid"] for e in reversed(events) if e.get("pid")), None),
                                       attempt=max(e["attempt"] for e in events))
                    if committed >= route["tiles"]:
                        break
                    ended.wait(.02)
                png = check(session.get(url+"jobs/"+key+"/download", timeout=20)).content
                end = time.monotonic()
                events.extend(read_events(key, cursor, root=root)[1])
            verify_events(route, events, m.get("backend"))
            errors = None
            if expected is not None:
                actual = cv2.imdecode(np.frombuffer(png, np.uint8), 1)
                if actual is None or actual.shape != expected.shape:
                    raise ValueError("成品尺寸异常")
                errors = int(np.count_nonzero(np.any(actual != expected, axis=2)))
            first = min(e["time_ms"] for e in events if e["state"] == "queued")
            dispatch = min(e["time_ms"] for e in events if e["state"] == "dispatched")
            # Only store a small rendering of the actual downloaded result, never a simulated filter.
            preview = hashlib.sha256(png).hexdigest()
            if preview not in previews and not (output/"previews"/(preview+".jpg")).is_file():
                image = actual if expected is not None else cv2.imdecode(np.frombuffer(png, np.uint8), 1)
                if image is not None:
                    ratio = min(1, 384/max(image.shape[:2]))
                    previews[preview] = cv2.resize(image, (max(1, round(image.shape[1]*ratio)),
                                                          max(1, round(image.shape[0]*ratio))), interpolation=cv2.INTER_AREA)
            live[i].update(state="error" if errors else "done", committed=committed,
                           done_ms=(end-origin)*1000, pixelErrors=errors)
            return dict(index=i, user=owner, key=key, operation=op, filename=filename, urgent=high, route=route, events=events,
                        target_ms=round(target*1000), sent_ms=(start-origin)*1000, done_ms=(end-origin)*1000,
                        preview=preview, wait_ms=dispatch-first, wall_ms=round((end-start)*1000, 3), pixelErrors=errors)

        def stream(batch):
            try:
                for job in batch:
                    result = send(job)
                    with lock:
                        results.append(result)
                        progress(len(results))
                    if w["arrival"] == "closed-loop" and job != batch[-1]:
                        wait(time.monotonic()+w["thinkMs"]/1000)
            except Exception:
                ended.set()
                raise

        chunks = ([[job for job in jobs if job[1] == i] for i in range(w["users"])] if w["arrival"] == "closed-loop"
                  else [[job] for job in jobs])
        sampler = Thread(target=monitor)
        sampler.start()
        try:
            with ThreadPoolExecutor(max_workers=min(32, len(chunks))) as pool:
                futures = [pool.submit(stream, chunk) for chunk in chunks]
                errors = [f.exception() for f in futures if f.exception()]
                if errors:
                    raise next((e for e in errors if not isinstance(e, Cancelled)), errors[0])
        finally:
            ended.set()
            sampler.join()
            sample()
            snapshot()
        good = [r for r in results if not r.get("rejected")]
        if not good:
            raise ValueError("所有作业均被拒绝")
        duration = (max(r["done_ms"] for r in good)-min(r["sent_ms"] for r in good))/1000
        verified = sum(r["pixelErrors"] for r in good) if options["verifyPixels"] else None
        waits = [r["wait_ms"] for r in good if not r["urgent"]]
        urgent = [r["wait_ms"] for r in good if r["urgent"]]
        recovery = len(injections) == fault["count"] and all(
            any(e["state"] == "committed" and e["tile"] == inj["tile"] and e["attempt"] > inj["attempt"]
                for r in good if r["key"] == inj["key"] for e in r["events"]) for inj in injections)
        failure = ("故障次数或重派未验证" if not recovery else "像素不一致" if verified
                   else "存在未受理作业" if len(good) != len(jobs) else "")
        result = dict(status="failed" if failure else "passed", error=failure, mask=mask, effective=effective, epochMs=epoch_ms,
                    rejected=len(jobs)-len(good), maxLagMs=round(max(r["sent_ms"]-r["target_ms"] for r in good), 2)
                    if w["arrival"] != "closed-loop" else None,
                    cpu=round(cpu_seconds(cg)-cpu, 3), memory=round(int((cg/"memory.peak").read_text())/2**20, 2),
                    completion=round(len(good)/len(jobs), 4), pixelErrors=verified, verified=len(good) if verified == 0 else 0,
                    wait=max(waits, default=None), urgentWait=statistics.median(urgent) if urgent else None,
                    throughput=round(len(good)/duration, 3), p95=quantile([r["wall_ms"] for r in good], .95),
                    trace=trace, injections=injections, rows=sorted(results, key=lambda r: r["index"]))
        # Encoding and writing previews is outside the measured interval. Reuse identical results across rounds.
        for digest, image in previews.items():
            path = output/"previews"/(digest+".jpg")
            if path.exists():
                continue
            try:
                path.parent.mkdir(exist_ok=True)
                saved = cv2.imwrite(str(path), image, [cv2.IMWRITE_JPEG_QUALITY, 85])
            except (OSError, cv2.error):
                saved = False
            if not saved:
                for item in results:
                    if item.get("preview") == digest:
                        item.pop("preview")
        return result
