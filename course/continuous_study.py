"""Open-loop authenticated four-user workload with per-job correctness and fairness."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from collections import Counter
import hashlib
import json
from pathlib import Path
import random
import sqlite3
import time

import cv2
import numpy as np
import requests
from filter_benchmark import benchmark_cluster, cpu_seconds
from image_acceptance import serial_reference
from worker_scaling import login
from memory_acceptance import ports
from p1_study import SOURCES, ROOT, peak
from tile_layout import tile_count


def fixtures(pages, rep):
    examples = []
    for kind, op, length in (
        ("photo", "gaussian", 1120),
        ("document", "sobel", 768),
        ("screen", "median", 960),
        ("photo", "invert", 384),
    ):
        name = SOURCES[kind][rep % 3]
        image = cv2.imread(str((pages if kind == "document" else ROOT) / name))
        h, w = image.shape[:2]
        w, h = round(w * length / max(w, h)), round(h * length / max(w, h))
        data = cv2.imencode(
            ".jpg" if kind == "photo" else ".png", cv2.resize(image, (w, h), interpolation=cv2.INTER_AREA)
        )[1].tobytes()
        ref = serial_reference(cv2.imdecode(np.frombuffer(data, np.uint8), 1), op)
        examples.append(
            (data, ref, dict(w=w, h=h, kind=kind, op=op, sha=hashlib.sha256(data).hexdigest()))
        )
    return examples


def run(n, goal, mode, rep, period, pages, waves,pipeline="legacy"):
    args = ports()
    args.workers = n
    args.side = int(mode) if mode.isdigit() else 64
    flags = ["--goal", goal, "--scheduler", "priority","--pipeline",pipeline]
    if not mode.isdigit():
        flags += ["--route", "auto", "--compute", "auto"]
        if mode in ("baseline", "frozen"):
            flags += ["--no-online"]
        elif mode == "online":
            flags += ["--calibration","apply"]
    samples = fixtures(pages, rep)
    with benchmark_cluster(
        args,
        "cpu",
        False,
        memory_limit="768M",
        launcher_args=flags,
        profile=True,
        image_blocks=32768 if waves > 16 else 65536,
    ) as cluster:
        root, admin, cg, mask, url, _ = cluster
        cookies = []
        for u in range(4):
            with login(url, "client" + str(u)) as s:
                cookies.append(s.cookies.get_dict())

        def elapsed():
            return (time.monotonic_ns() - start) / 1e6

        def one(wave, u):
            # Each wave offers one job from every client. Rotate images and urgent owners.
            index = u ^ (0, 2, 3, 1)[wave % 4] ^ ((wave // 4) % 4) ^ (rep % 4)
            high = (wave % 3 == 0 and wave % 4 == u) if waves > 16 else (wave % 4 == u)
            payload, expected, info = samples[index]
            target = wave * period
            row = dict(info, user=u, high=high, wave=wave, scheduled=target)
            with requests.Session() as s:
                s.trust_env = False
                s.cookies.update(cookies[u])
                s.headers["X-Image-Lab"] = "1"
                time.sleep(max(0, (target - elapsed()) / 1000))
                row["sent"] = elapsed()
                r = s.post(
                    url + "jobs",
                    files={"image": ("sample.jpg" if info["kind"] == "photo" else "sample.png", payload)},
                    data=dict(operation=info["op"], priority="high" if high else "normal"),
                    headers={"Idempotency-Key": f"wave-{wave}-client-{u}"},
                    timeout=60,
                )
                row.update(ack=elapsed(), status=r.status_code)
                if r.status_code != 201:
                    row.update(error=r.text[:100])
                    return row
                key = r.json()["key"]
                with sqlite3.connect(root / "web.sqlite", timeout=10) as db:
                    plan = db.execute(
                        "SELECT decision FROM job_routes WHERE job_key=?", (key,)
                    ).fetchone()
                route = json.loads(plan[0]) if plan else {}
                side = route.get("side", args.side)
                count = route.get("tiles") or tile_count(info["w"], info["h"], side)
                trace = root / key / "profile.tsv"
                while True:
                    if trace.exists():
                        events = [
                            line.split("\t")
                            for line in trace.read_text().splitlines()
                            if line.count("\t") >= 5
                        ]
                        if sum(e[3] == "committed" for e in events) >= count:
                            break
                    if elapsed() - row["sent"] > 90000:
                        raise TimeoutError((key, events[-3:] if trace.exists() else []))
                    time.sleep(0.03)
                result = s.get(url + "jobs/" + key + "/download", timeout=40)
                done = elapsed()
                result.raise_for_status()
                np.testing.assert_array_equal(
                    cv2.imdecode(np.frombuffer(result.content, np.uint8), 1), expected
                )

                def when(state):
                    return [(int(e[0]) - start) / 1e6 for e in events if e[3] == state]

                assert Counter(int(e[1]) for e in events if e[3] == "committed") == Counter(range(count))
                row.update(
                    queued=min(when("queued")),
                    dispatch=min(when("dispatched")),
                    first=min(when("committed")),
                    commit=max(when("committed")),
                    done=done,
                    side=side,
                    tiles=count,
                    redo=min(side, info["w"]) * min(side, info["h"]),
                    slots=route.get("planned_slots"),
                    compute=route.get("compute", "isolated"),
                    policy=route.get("policy", "fixed"),
                    online=route.get("online"),
                    errors=0,
                )
                if waves > 16:
                    release = s.post(url + "jobs/" + key + "/delete", timeout=45)
                    release.raise_for_status()
                return row

        cpu0 = cpu_seconds(cg)
        with peak(cg) as memory, ThreadPoolExecutor(32) as pool:
            start = time.monotonic_ns() + 100_000_000
            pending = [
                pool.submit(one, wave, u)
                for wave in range(waves)
                for u in [(i + wave + rep) % 4 for i in range(4)]
            ]
            rows = [p.result() for p in pending]
        cpu = cpu_seconds(cg) - cpu0
        end = elapsed()
        calibration = root / "online.json"
        return dict(
            workers=n,
            goal=goal,
            mode=mode,
            rep=rep,
            mask=mask,
            period=period,
            wall=end,
            cpu=cpu,
            memory=int((cg / "memory.peak").read_text()) / 2**20,
            sampled=max(memory) / 2**20,
            calibration=json.loads(calibration.read_text()) if calibration.exists() else {},
            rows=rows,
        )


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("output", type=Path)
    p.add_argument("workers", type=int)
    p.add_argument("mode")
    p.add_argument("rep", type=int)
    p.add_argument("--period", type=int, default=1000)
    p.add_argument("--waves", type=int, default=48)
    p.add_argument("--goals", nargs="+", default=["eco", "balanced", "performance"])
    p.add_argument("--pages", type=Path, default=ROOT / "course-runtime/p1")
    p.add_argument("--pipeline",choices=["legacy","fast"],default="legacy")
    a = p.parse_args()
    random.Random(99 + a.rep + a.workers).shuffle(a.goals)
    records = []
    for goal in a.goals:
        r = run(a.workers, goal, a.mode, a.rep, a.period, a.pages, a.waves,a.pipeline)
        r["pipeline"]=a.pipeline
        records.append(r)
        a.output.write_text(json.dumps(records))
        print(goal, r["wall"], r["cpu"], r["memory"], Counter(i["status"] for i in r["rows"]), flush=True)
