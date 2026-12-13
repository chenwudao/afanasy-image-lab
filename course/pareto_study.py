"""Cross tile size with worker capacity under a two-CPU budget on Linux."""

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import time

import cv2
import numpy as np

from filter_benchmark import benchmark_cluster, cpu_seconds
from image_acceptance import serial_reference
from memory_acceptance import ports
from tile_layout import tile_count
from control import read_events
from workload_benchmark import storage_metrics

CASES = [
    (257, 193, "invert", (64, 128, 512)),
    (769, 641, "gaussian", (256, 512, 1024)),
    (769, 641, "median", (256, 512, 1024)),
]


def run(width, height, op, workers, side, auto=False, options=()):
    args = ports()
    args.side = side
    args.workers = workers
    image = np.random.default_rng(47).integers(0, 256, (height, width, 3), np.uint8)
    payload = cv2.imencode(".png", image)[1].tobytes()
    expected = serial_reference(image, op)
    flags = ["--route", "auto", "--auto-slots"] if auto else list(options)
    with benchmark_cluster(args, "cpu", False, memory_limit="768M", launcher_args=flags) as (
        root,
        client,
        cg,
        mask,
        url,
        unit,
    ):
        cpu0 = cpu_seconds(cg)
        start_ns = time.monotonic_ns()
        start = start_ns / 1e9
        reply = client.post(
            url + "jobs", files={"image": ("sample.png", payload)}, data={"operation": op}, timeout=30
        )
        reply.raise_for_status()
        key = reply.json()["key"]
        path = url + "jobs/" + key
        while True:
            state = client.get(path, timeout=8)
            state.raise_for_status()
            if state.json()["complete"]:
                break
            if time.monotonic() - start > 130:
                raise TimeoutError("job failed to drain")
            time.sleep(0.2)
        result = client.get(path + "/download", timeout=10)
        result.raise_for_status()
        end_ns = time.monotonic_ns()
        wall = (end_ns - start_ns) / 1e9
        cpu = cpu_seconds(cg) - cpu0
        actual = cv2.imdecode(np.frombuffer(result.content, np.uint8), cv2.IMREAD_COLOR)
        np.testing.assert_array_equal(actual, expected)
        events = read_events(key, root=root)[1]
        side = state.json()["side"]
        tiles = tile_count(width, height, side)
        assert Counter(e["tile"] for e in events if e["state"] == "committed") == Counter(range(tiles))
        sent = [e for e in events if e["state"] == "dispatched"]
        assert len(sent) == tiles
        counters = storage_metrics(root / "storage-metrics.tsv", start_ns, end_ns)["io"]
        return dict(
            io=counters,
            shared_tiles=sum(e["state"] == "source-shared" for e in events),
            route=state.json().get("route"),
            sha256=hashlib.sha256(payload).hexdigest(),
            side=side,
            tiles=tiles,
            workers_used=len({e["worker"] for e in sent}),
            wall_s=wall,
            cpu_s=cpu,
            cpu_pct=100 * cpu / (wall * len(mask.split(","))),
            mask=mask,
            peak_mib=int((cg / "memory.peak").read_text()) / 2**20,
            jobs_s=1 / wall,
            mpix_s=width * height / 1e6 / wall,
            wrong_pixels=0,
            largest_tile_pixels=min(side, width) * min(side, height),
        )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--rounds", type=int, default=3)
    p.add_argument("--lane", type=int, choices=range(4))
    p.add_argument("--auto", action="store_true")
    args = p.parse_args()
    if args.rounds <= 0 or (args.auto and args.lane not in (None, 0)):
        p.error("use positive rounds and lane 0 or no lane with auto")
    rows = []
    for r in range(args.rounds):
        for index, (w, h, op, sides) in enumerate(CASES):
            for j, side in enumerate((64,) if args.auto else sides):
                for lane in range(4):
                    if args.lane is not None and lane != args.lane:
                        continue
                    if args.auto and lane != 0:
                        continue
                    workers = 8 if args.auto else (1, 2, 4, 8)[(lane + r + index + j) % 4]
                    row = dict(
                        width=w,
                        height=h,
                        operation=op,
                        workers=workers,
                        requested_side=side,
                        round=r + 1,
                        auto=args.auto,
                    )
                    try:
                        row.update(run(w, h, op, workers, side, args.auto))
                    except Exception as error:
                        row["error"] = str(error)[:280]
                    rows.append(row)
                    args.output.parent.mkdir(parents=True, exist_ok=True)
                    args.output.write_text(json.dumps(rows, indent=2))
                    print(r + 1, op, side, workers, row.get("wall_s", row.get("error")), flush=True)
    return int(any("error" in row for row in rows))


if __name__ == "__main__":
    raise SystemExit(main())
