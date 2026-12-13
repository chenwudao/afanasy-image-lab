"""Compare local PNG-to-PNG processes with the same CPU-only HTTP image task."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

import cv2
import numpy as np

from filter_benchmark import benchmark_cluster, cpu_seconds


def run(args):
    results = []
    with tempfile.TemporaryDirectory() as path:
        folder = Path(path)
        src, dst = folder / "in.png", folder / "out.png"
        for width, height in [(257, 193), (1025, 769), (2048, 2048)]:
            image = np.random.default_rng(47).integers(0, 256, (height, width, 3), np.uint8)
            cv2.imwrite(str(src), image)
            encoded = src.read_bytes()
            for n in range(3):
                with benchmark_cluster(args, "cpu", False, memory_limit="1024M") as (
                    _,
                    session,
                    cg,
                    mask,
                    url,
                    _,
                ):
                    commands = {
                        "libvips": [
                            "vips",
                            "invert",
                            str(src),
                            str(dst) + "[compression=6]",
                            "--vips-concurrency=2",
                        ],
                        "opencv": [
                            sys.executable,
                            "-c",
                            "import cv2,sys; cv2.setNumThreads(2); assert cv2.imwrite(sys.argv[2],cv2.bitwise_not(cv2.imread(sys.argv[1])),[cv2.IMWRITE_PNG_COMPRESSION,6])",
                            str(src),
                            str(dst),
                        ],
                    }
                    order = ["opencv", "libvips", "image_lab"]
                    for backend in order[n:] + order[:n]:
                        if backend == "image_lab":
                            cpu0 = cpu_seconds(cg)
                            start = time.monotonic()
                            response = session.post(
                                url + "jobs",
                                files={"image": ("in.png", encoded)},
                                data={"operation": "invert"},
                                timeout=60,
                            )
                            response.raise_for_status()
                            job = url + "jobs/" + response.json()["key"]
                            while time.monotonic() - start < 120:
                                response = session.get(job, timeout=10)
                                response.raise_for_status()
                                if response.json()["complete"]:
                                    break
                                time.sleep(0.1)
                            response = session.get(job + "/download", timeout=30)
                            response.raise_for_status()
                            elapsed = time.monotonic() - start
                            cpu = cpu_seconds(cg) - cpu0
                            memory = int((cg / "memory.peak").read_text()) / 2**20
                            output = response.content
                        else:
                            met = folder / "time"
                            start = time.monotonic()
                            subprocess.run(
                                [
                                    "/usr/bin/time",
                                    "-o",
                                    str(met),
                                    "-f",
                                    "%U %S %M",
                                    "taskset",
                                    "-c",
                                    mask,
                                    *commands[backend],
                                ],
                                check=True,
                            )
                            elapsed = time.monotonic() - start
                            user, system, rss = map(float, met.read_text().split())
                            cpu = user + system
                            memory = rss / 1024
                            output = dst.read_bytes()
                        decoded = cv2.imdecode(np.frombuffer(output, np.uint8), cv2.IMREAD_COLOR)
                        np.testing.assert_array_equal(decoded, 255 - image)
                        results.append(
                            dict(
                                width=width,
                                height=height,
                                backend=backend,
                                round=n + 1,
                                seconds=elapsed,
                                cpu_seconds=cpu,
                                peak_mib=memory,
                                peak_source="cgroup" if backend == "image_lab" else "max_rss",
                                cpu_mask=mask,
                                sha256=hashlib.sha256(encoded).hexdigest(),
                                pixel_errors=0,
                            )
                        )
                        args.output.write_text(json.dumps(results, indent=2))
                        print(width, backend, round(elapsed, 3), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.set_defaults(workers=4, side=1024, port=18549, native_port=51549)
    args = parser.parse_args()
    args.output.parent.mkdir(exist_ok=True, parents=True)
    run(args)
