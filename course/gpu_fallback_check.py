"""Run the CUDA-capable worker with an intact and a deliberately absent PTX file."""

import argparse
import json
import os
from pathlib import Path
import shutil
import tempfile
from unittest.mock import patch

import cv2
import numpy as np

from control import read_events
from filter_benchmark import benchmark_cluster
from image_acceptance import serial_reference
from integration import until
from memory_acceptance import ports


def verify(missing):
    binary = Path(shutil.which("af-image-worker"))
    with tempfile.TemporaryDirectory() as folder:
        shutil.copy2(binary, folder)
        if not missing:
            shutil.copy2(binary.with_name("image-filter.ptx"), folder)
        args = ports()
        args.side = 1024
        image = np.random.default_rng(7).integers(0, 256, (2048, 2048, 3), np.uint8)
        data = cv2.imencode(".png", image)[1].tobytes()
        with patch.dict(os.environ, PATH=folder + ":" + os.environ["PATH"]):
            with benchmark_cluster(
                args, "auto", False, launcher_args=["--route", "auto", "--memory-mib", "1536"]
            ) as (root, session, cgroup, mask, url, unit):
                until(
                    "GPU telemetry", lambda: session.get(url + "memory", timeout=5).json().get("gpu"), 15
                )
                reply = session.post(
                    url + "jobs",
                    files={"image": ("probe.png", data)},
                    data={"operation": "gaussian"},
                    timeout=30,
                )
                reply.raise_for_status()
                key = reply.json()["key"]
                path = url + "jobs/" + key
                until("GPU trial complete", lambda: session.get(path, timeout=10).json()["complete"], 90)
                result = cv2.imdecode(
                    np.frombuffer(session.get(path + "/download", timeout=20).content, np.uint8),
                    cv2.IMREAD_COLOR,
                )
                np.testing.assert_array_equal(result, serial_reference(image, "gaussian"))
                events = read_events(key, root=root)[1]
                counts = {
                    s: sum(e["state"] == s for e in events)
                    for s in ("cuda-computed", "cuda-fallback", "committed")
                }
                print(missing, counts, flush=True)
                assert (
                    counts["committed"] == 4
                    and counts["cuda-fallback" if missing else "cuda-computed"] == 4
                )
                return dict(missing_ptx=missing, counts=counts, wrong_pixels=0)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    records = [verify(False), verify(True)]
    args.output.write_text(json.dumps(records, indent=2))
