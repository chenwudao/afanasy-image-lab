"""Cross actual Linux CPU affinity with independently configured render counts."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import time
import tempfile
import cv2
import numpy as np
from image_acceptance import serial_reference
from filter_benchmark import benchmark_cluster
from memory_acceptance import ports
from single_profile import measure
from p1_study import ROOT, peak


def inputs():
    for op in ("median", "gaussian", "invert"):
        source = "docs/afanasy/images/afwatch_jobs.png" if op == "median" else "dataset/kodim23.png"
        img = cv2.imread(str(ROOT / source))
        h = 1580 if op == "median" else 1195
        img = cv2.resize(img, (1792, h), interpolation=cv2.INTER_CUBIC)
        payload = cv2.imencode(".png", img)[1].tobytes()
        yield payload, serial_reference(img, op), dict(
            w=1792, h=h, op=op, source=source, sha256=hashlib.sha256(payload).hexdigest()
        )


def library(cases, cores, rounds):
    from warm_vips import benchmark

    rows = benchmark(cases, cores, rounds)
    cv2.setNumThreads(cores)
    with tempfile.TemporaryDirectory() as tmp:
        src, dst = Path(tmp) / "in.png", Path(tmp) / "out.png"
        for data, ref, info in cases:
            src.write_bytes(data)
            for rep in range(-1, rounds):
                start = time.perf_counter_ns()
                image = cv2.imread(str(src))
                if info["op"] == "median":
                    output = cv2.medianBlur(image, 3)
                elif info["op"] == "gaussian":
                    output = cv2.GaussianBlur(image, (5, 5), 0, borderType=cv2.BORDER_REPLICATE)
                else:
                    output = cv2.bitwise_not(image)
                if not cv2.imwrite(str(dst), output, [cv2.IMWRITE_PNG_COMPRESSION, 6]):
                    raise RuntimeError("PNG save failed")
                wall = (time.perf_counter_ns() - start) / 1e6
                np.testing.assert_array_equal(cv2.imread(str(dst)), ref)
                if rep >= 0:
                    rows.append(
                        dict(
                            info,
                            mode="opencv-warm",
                            cores=cores,
                            rep=rep,
                            wall_ms=wall,
                            mask=sorted(os.sched_getaffinity(0)),
                            wrong_pixels=0,
                        )
                    )
    return rows


def run(a):
    samples = list(inputs())
    rows = []
    if a.mode == "libraries":
        rows = library(samples, a.cores, a.rounds)
        for r in rows:
            r["cores"] = a.cores
        a.out.write_text(json.dumps(rows))
        return
    for workers in a.workers:
        args = ports()
        args.cores = a.cores
        args.workers = workers
        args.side = 2048 if a.mode in ("whole", "oldwhole") else 1024
        flags = ["--compute", "resident"]
        if a.mode not in ("old", "oldwhole"):
            flags += ["--pipeline", a.mode if a.mode in ("async", "shared", "legacy") else "fast"]
            if a.mode == "auto":
                flags += ["--route", "auto", "--no-online"]
            elif a.mode != "whole":
                flags += ["--grid", a.grid]
        with benchmark_cluster(
            args, "cpu", False, memory_limit="768M", launcher_args=flags, profile=True
        ) as cluster:
            measure(cluster, (256, 256, "invert"))
            for rep in range(a.rounds):
                for item in samples[rep % 3 :] + samples[: rep % 3]:
                    with peak(cluster[2]) as mem:
                        trial = measure(cluster, (1792, item[2]["h"], item[2]["op"]), item)
                    trial.update(
                        mode=a.mode, cores=a.cores, workers=workers, rep=rep, sampled_mib=max(mem) / 2**20
                    )
                    rows.append(trial)
                    a.out.write_text(json.dumps(rows))
                    print(
                        a.mode,
                        a.cores,
                        workers,
                        rep,
                        trial["op"],
                        trial["tiles"],
                        round(trial["wall_ms"]),
                        flush=True,
                    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument(
        "mode",
        choices=["old", "oldwhole", "legacy", "whole", "shared", "async", "fast", "libraries", "auto"],
    )
    parser.add_argument("--workers", nargs="+", type=int, default=[1, 2, 4, 8])
    parser.add_argument("--rounds", type=int, default=3)
    parser.add_argument("--grid", default="2x2")
    args = parser.parse_args()
    args.cores = len(os.sched_getaffinity(0))
    run(args)
