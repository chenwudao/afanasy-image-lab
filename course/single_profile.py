"""Single-image HTTP timing, isolated cgroup and verified outputs."""

import argparse
import hashlib
import json
from pathlib import Path
import time
import cv2
import numpy as np
from memory_acceptance import ports
from filter_benchmark import benchmark_cluster, cpu_seconds
from image_acceptance import serial_reference
from control import read_events
from workload_benchmark import storage_metrics
from tile_layout import tile_count

CASES = [(257, 193, "invert"), (769, 641, "invert"), (769, 641, "gaussian"), (2048, 2048, "invert")]


def sample(w, h, op):
    img = np.random.default_rng(47).integers(0, 256, (h, w, 3), np.uint8)
    payload = cv2.imencode(".png", img)[1].tobytes()
    return (
        payload,
        serial_reference(img, op),
        dict(w=w, h=h, op=op, sha256=hashlib.sha256(payload).hexdigest()),
    )


def measure(cluster, case, prepared=None):
    root, c, cg, mask, url, _ = cluster
    payload, expected, info = prepared if prepared is not None else sample(*case)
    row = dict(info)
    cpu = cpu_seconds(cg)
    start = time.monotonic_ns()
    epoch = start / 1e6
    r = c.post(
        url + "jobs", files={"image": ("single.png", payload)}, data={"operation": row["op"]}, timeout=30
    )
    upload = time.monotonic_ns()
    r.raise_for_status()
    job = r.json()
    path = url + "jobs/" + job["key"]
    while True:
        reply = c.get(path, timeout=10)
        if not reply.ok:
            print((root / "image-web.log").read_text()[-2000:])
            reply.raise_for_status()
        state = reply.json()
        if state["complete"]:
            break
        if time.monotonic_ns() - start > 150e9:
            raise TimeoutError(state)
        time.sleep(0.025)
    ready = time.monotonic_ns()
    result = c.get(path + "/download", timeout=20)
    result.raise_for_status()
    end = time.monotonic_ns()
    used = cpu_seconds(cg) - cpu
    np.testing.assert_array_equal(cv2.imdecode(np.frombuffer(result.content, np.uint8), 1), expected)
    events = read_events(job["key"], root=root)[1]
    trace = (root / job["key"] / "profile.tsv").read_text().splitlines()
    samples = {}
    for line in trace:
        ns, tile, attempt, label, *_ = line.split("\t")
        samples[int(tile), label] = int(ns) / 1e6
    side = state["side"]
    count = state.get("grid_x", 0) * state.get("grid_y", 0) or tile_count(row["w"], row["h"], side)
    per = []
    for i in range(count):
        records = [e for e in events if e["tile"] == i]
        t = {e["state"]: samples[i, e["state"]] for e in records}
        assert sum(e["state"] == "committed" for e in records) == 1
        assert sum(e["state"] == "dispatched" for e in records) == 1
        per.append(
            dict(
                dispatch=t["dispatched"],
                start=t["started"],
                read=t["input-ready"] - t["started"],
                compute=t["computed"] - t["input-ready"],
                stage=t["staged"] - t["computed"],
                reap=t["exit-0"] - t["staged"],
                ack=t["committed"] - t["exit-0"],
                commit=t["committed"],
                exit=t["exit-0"],
            )
        )
    first = min(x["dispatch"] for x in per)
    last = max(x["commit"] for x in per)
    intervals = sorted(
        (t[field], change) for t in per for field, change in (("dispatch", 1), ("exit", -1))
    )
    running = peak = 0
    for _, change in intervals:
        running += change
        peak = max(peak, running)
    if state.get("route", {}).get("policy") == "profile":
        assert peak <= state["route"]["planned_slots"], (peak, state["route"])
    metrics = storage_metrics(root / "storage-metrics.tsv", start, end)
    final = [f for f in metrics["finalizations"] if f["job_key"] == job["key"]]
    row.update(job["profile"])
    row.update(
        cuda_tiles=sum(e["state"]=="cuda-computed" for e in events),
        cpu_fallback=sum(e["state"]=="cuda-fallback" for e in events),
        decision=state.get("route"),
        shared_tiles=sum(e["state"] == "saving" for e in events),
        batched_tiles=sum(e["state"] == "batch-saved" for e in events),
        overlapped=any(a["exit"] < b["dispatch"] < a["commit"] for a in per for b in per),
        grid=[state.get("grid_x"), state.get("grid_y")],
        peak_concurrent=peak,
        png_bytes=len(result.content),
        pids=[e["pid"] for e in events if e["state"] == "started"],
        mask=mask,
        side=side,
        tiles=count,
        upload_ms=(upload - start) / 1e6,
        to_dispatch_ms=first - epoch,
        execution_ms=last - first,
        visibility_ms=(ready - start) / 1e6 - (last - epoch),
        download_ms=(end - ready) / 1e6,
        wall_ms=(end - start) / 1e6,
        cpu_ms=used * 1000,
        peak_mib=int((cg / "memory.peak").read_text()) / 2**20,
        workers_used=len({e["worker"] for e in events if e["state"] == "dispatched"}),
        final_ms={k: sum(f[k + "_ns"] for f in final) / 1e6 for k in ("assemble", "persist")},
        mean_tile_ms={
            k: sum(x[k] for x in per) / count for k in ("read", "compute", "stage", "reap", "ack")
        },
        launch_ms=sum(x["start"] - x["dispatch"] for x in per) / count,
        wrong_pixels=0,
    )
    assert row["visibility_ms"] >= 0 and min(row["mean_tile_ms"].values()) >= 0
    c.post(path + "/delete", timeout=20).raise_for_status()
    return row


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("output", type=Path)
    p.add_argument("workers", type=int)
    p.add_argument("modes", nargs="+")
    p.add_argument("--rounds", type=int, default=3)
    p.add_argument("--compute", choices=["resident", "isolated"], default="isolated")
    p.add_argument("--png", choices=["compact", "fast", "auto", "store"], default="auto")
    p.add_argument("--legacy-io", action="store_true")
    p.add_argument("--pipeline", choices=("legacy", "shared", "async", "fast"), default="legacy")
    p.add_argument("--goal", choices=["eco", "balanced", "performance"], default="balanced")
    a = p.parse_args()
    rows = []
    for mode in a.modes:
        cfg = ports()
        cfg.workers = a.workers
        legacy = mode.startswith("old")
        size = mode.removeprefix("old")
        cfg.side = 64 if size == "auto" else int(size)
        flags = ["--legacy-heartbeat"] if legacy else []
        flags += ["--pipeline", a.pipeline]
        flags += ["--compute", a.compute, "--png", a.png, "--goal", a.goal]
        if a.legacy_io:
            flags.append("--legacy-io")
        if size == "auto":
            flags += ["--route", "auto"]
        with benchmark_cluster(
            cfg, "cpu", False, memory_limit="768M", launcher_args=flags, profile=True
        ) as cluster:
            for rep in range(a.rounds):
                for case in CASES[rep % 4 :] + CASES[: rep % 4]:
                    if size == "256" and case[0] != 769:
                        continue
                    if size == "64" and case[0] != 257:
                        continue
                    row = measure(cluster, case)
                    rows.append(
                        dict(
                            row,
                            mode=mode,
                            workers=a.workers,
                            rep=rep,
                            compute=a.compute,
                            png=a.png,
                            goal=a.goal,
                            legacy_io=a.legacy_io,
                        )
                    )
                    print(mode, case, round(row["wall_ms"]), row["tiles"], flush=True)
                    a.output.write_text(json.dumps(rows, indent=2))
