"""Isolated opt-in CUDA comparison, same inputs and CPU mask across modes."""

import hashlib
import json
import os
import sys
from pathlib import Path
from statistics import median

import cv2
import numpy as np

from filter_benchmark import benchmark_cluster
from image_acceptance import serial_reference
from memory_acceptance import ports
from single_profile import measure

ROOT = Path(__file__).resolve().parents[1]


def main(path):
    rows = []
    for mode, n, grid in (("cpu", 1, "1x1"), ("cuda", 1, "1x1"), ("pool", 1, "1x1"), ("cpu4", 4, "2x2")):
        args = ports()
        args.cores = len(os.sched_getaffinity(0))
        args.workers = n
        device = "cpu" if mode.startswith("cpu") else "cuda"
        flags = [
            "--grid",
            grid,
            "--pipeline",
            "fast",
            "--compute",
            "isolated" if mode == "cuda" else "resident",
        ]
        if mode == "pool":
            flags += ["--gpu-pool-mib", "64"]
        with benchmark_cluster(
            args, device, False, memory_limit="1536M", launcher_args=flags, profile=True
        ) as cluster:
            for size in (512, 1024, 2048):
                img = cv2.resize(
                    cv2.imread(str(ROOT / "dataset/kodim23.png")),
                    (size, size),
                    interpolation=cv2.INTER_CUBIC,
                )
                raw = cv2.imencode(".png", img)[1].tobytes()
                for op in ("gaussian", "sobel"):
                    info = dict(op=op, w=size, h=size, sha256=hashlib.sha256(raw).hexdigest())
                    expected = serial_reference(img, op)
                    trials = []
                    for rep in range(4):
                        sample = measure(cluster, (size, size, op), (raw, expected, info))
                        assert sample["cuda_tiles"] == (1 if device == "cuda" else 0)
                        assert sample["cpu_fallback"] == 0
                        trials.append(dict(sample, mode=mode, rep=rep))
                    if mode == "pool":
                        assert len({r["pids"][0] for r in trials}) == 1
                    rows.extend(trials)
                    path.write_text(json.dumps(rows, indent=2))
                    print(
                        mode,
                        size,
                        op,
                        *[
                            round(median(r[k] for r in trials[1:]), 2)
                            for k in ("wall_ms", "execution_ms")
                        ],
                        flush=True
                    )
            if mode == "pool":
                assert "CUDA buffers reused" in (cluster[0] / "image-render-0.log").read_text(
                    errors="replace"
                )
                assert len({r["pids"][0] for r in rows if r["mode"] == "pool"}) == 1


if __name__ == "__main__":
    main(Path(sys.argv[1]))
