"""HTTP regression for stopped, suspended and priority work using the fast pipeline."""

import json
from collections import Counter
from pathlib import Path
import sys

import cv2
import numpy as np
from control import read_events
from filter_benchmark import benchmark_cluster
from integration import until
from memory_acceptance import ports
from worker_scaling import login


def check():
    args = ports()
    args.workers = 2
    options = [
        "--pipeline",
        "fast",
        "--grid",
        "5x4",
        "--compute",
        "resident",
        "--attempt-delay-ms",
        "120",
    ]
    with benchmark_cluster(args, "cpu", False, memory_limit="768M", launcher_args=options) as (
        root,
        admin,
        _,
        _,
        url,
        _,
    ):
        with login(url, "first") as a, login(url, "second") as b:
            image = np.random.default_rng(3).integers(0, 256, (193, 257, 3), dtype=np.uint8)
            encoded = cv2.imencode(".png", image)[1].tobytes()

            def submit(client, priority):
                response = client.post(
                    url + "jobs",
                    files={"image": ("check.png", encoded)},
                    data=dict(operation="invert", priority=priority),
                    timeout=8,
                )
                response.raise_for_status()
                return response.json()["key"]

            def logs(key, state):
                return [e for e in read_events(key, root=root)[1] if e["state"] == state]

            def result(client, key):
                path = url + "jobs/" + key
                until("all committed", lambda: len(logs(key, "committed")) == 20, 45)
                content = client.get(path + "/download", timeout=10).content
                np.testing.assert_array_equal(
                    cv2.imdecode(np.frombuffer(content, np.uint8), 1), 255 - image
                )
                assert Counter(e["tile"] for e in logs(key, "committed")) == Counter(range(20))

            normal = submit(a, "normal")
            until("normal running", lambda: len(logs(normal, "committed")) >= 2)
            urgent = submit(b, "high")
            result(b, urgent)
            assert len(logs(normal, "committed")) < 20
            normal_path = url + "jobs/" + normal
            a.post(normal_path + "/pause", timeout=10).raise_for_status()
            until(
                "drain",
                lambda: all(r["state"] == "idle" for r in admin.get(url + "workers", timeout=5).json()),
                20,
            )
            before = len(logs(normal, "committed"))
            assert 0 < before < 20
            canceled = submit(b, "normal")
            until("second active", lambda: len(logs(canceled, "committed")) >= 1)
            assert len(logs(normal, "committed")) == before
            b.post(url + "jobs/" + canceled + "/cancel", timeout=10).raise_for_status()
            a.post(normal_path + "/resume", timeout=10).raise_for_status()
            result(a, normal)
            assert len(logs(normal, "dispatched")) == 20
            assert not b.get(url + "jobs/" + canceled, timeout=5).json()["complete"]
            assert b.post(url + "jobs/" + canceled + "/resume", timeout=5).status_code == 409
            return dict(
                urgent_finished_first=True,
                retained=before,
                normal_commits=20,
                cancel_terminal=True,
                wrong_pixels=0,
            )


if __name__ == "__main__":
    Path(sys.argv[1]).write_text(json.dumps(check(), indent=2))
