"""Verify source sharing, turn-taking after a pause, quotas and resource accounting."""

import argparse
from collections import Counter
import json
from pathlib import Path
import socket
import time
from types import SimpleNamespace

import cv2
from photo_set import photo
from preset_archive import record_action
import numpy as np

from filter_benchmark import benchmark_cluster, cpu_seconds
from image_acceptance import serial_reference
from integration import until
from worker_scaling import login


def ports():
    with socket.socket() as web, socket.socket() as native:
        for sock in (web, native):
            sock.bind(("127.0.0.1", 0))
        return SimpleNamespace(
            port=web.getsockname()[1], native_port=native.getsockname()[1], workers=4, side=128
        )


def check(pool_mib, lifecycle, *, live_root=None):
    options = ["--pool-mib", str(pool_mib), "--user-memory-mib", "16"]
    if lifecycle:
        options.append("--auto-slots")
    args = ports()
    args.live_root = live_root
    with benchmark_cluster(args, "cpu", False, storage_metrics=True, launcher_args=options) as (
        root,
        admin,
        cg,
        mask,
        url,
        unit,
    ):
        with login(url, "alice") as alice, login(url, "bob") as bob:

            def memory():
                response = admin.get(url + "memory", timeout=4)
                response.raise_for_status()
                return response.json()

            def send(client, image):
                payload = cv2.imencode(".png", image)[1].tobytes()
                name = "input.png"
                if live_root:
                    name = f"共享池 {pool_mib} MiB.png" if pool_mib else "共享池关闭.png"
                return client.post(
                    url + "jobs",
                    files={"image": (name, payload)},
                    data={"operation": "gaussian"},
                    timeout=20,
                )

            def command(client, key, action, status=200):
                resp = client.post(f"{url}jobs/{key}/{action}", json={}, timeout=15)
                assert resp.status_code == status, (action, resp.status_code, resp.text)
                if live_root and status == 200 and action in ("pause", "resume", "cancel"):
                    record_action(live_root, key, action)

            def detail(client, key):
                response = client.get(url + "jobs/" + key, timeout=10)
                response.raise_for_status()
                return response.json()

            def verify(client, key, image):
                until("result ready", lambda: detail(client, key)["complete"])
                response = client.get(url + "jobs/" + key + "/download", timeout=10)
                response.raise_for_status()
                return cv2.imdecode(np.frombuffer(response.content, np.uint8), cv2.IMREAD_COLOR)

            until("metrics", lambda: memory().get("processes"))
            assert alice.get(url + "memory").status_code == 403
            image = photo(47, 513, 385)
            reference = serial_reference(image, "gaussian")
            if lifecycle:
                assert send(bob, photo(1, 1024, 1024)).status_code == 429
                until("idle shrink", lambda: memory()["active_limit"] == 1, 12)
            before = memory()
            cpu0 = cpu_seconds(cg)
            start = time.monotonic()
            response = send(alice, image)
            response.raise_for_status()
            key = response.json()["key"]
            evidence = {}
            if lifecycle:
                until("scale up", lambda: memory()["active_limit"] == 4, 12)
                until("first commit", lambda: detail(alice, key)["committed"])
                command(bob, key, "pause", 404)
                command(alice, key, "pause")
                until(
                    "drain active tiles",
                    lambda: all(w.get("key") != key for w in admin.get(url + "workers").json()),
                )
                saved = detail(alice, key)["committed"]
                assert 0 < len(saved) < 20
                other = image[:96, :96].copy()
                peer = send(bob, other).json()["key"]
                np.testing.assert_array_equal(
                    verify(bob, peer, other), serial_reference(other, "gaussian")
                )
                assert detail(alice, key)["committed"] == saved
                command(bob, key, "resume", 404)
                command(alice, key, "resume")
                evidence.update(
                    preserved=len(saved), peer_completed=True, slots="1 to 4", foreign_access=404
                )
            decoded = verify(alice, key, image)
            elapsed = time.monotonic() - start
            cpu = cpu_seconds(cg) - cpu0
            np.testing.assert_array_equal(decoded, reference)
            logs = alice.get(url + "jobs/" + key + "/events").json()["events"]
            assert Counter(e["tile"] for e in logs if e["state"] == "committed") == Counter(range(20))
            assert sum(e["state"] == "dispatched" for e in logs) == 20
            assert sum(e["state"] == "source-shared" for e in logs) == (20 if pool_mib else 0)
            time.sleep(1.2)
            after = memory()
            if lifecycle:
                cancelled = send(alice, image).json()["key"]
                until("at least one saved tile", lambda: detail(alice, cancelled)["committed"])
                command(alice, cancelled, "cancel")
                command(alice, cancelled, "resume", 409)
                assert detail(alice, cancelled)["committed"]
                evidence["cancel_preserved"] = True
                assert memory()["budget"]["refused"] >= 1
            command(alice, key, "delete")
            assert memory()["pool"]["used"] < after["pool"]["used"] or not pool_mib
            return dict(
                pool_mib=pool_mib,
                lifecycle=lifecycle,
                wall_s=elapsed,
                cpu_s=cpu,
                verified_pixels=image.shape[0] * image.shape[1],
                pss_peak_mib=after["peak"] / 2**20,
                group_peak_mib=int((cg / "memory.peak").read_text()) / 2**20,
                io={k: v - before["io"].get(k, 0) for k, v in after["io"].items()},
                pool=after["pool"],
                memory=after["budget"],
                **evidence,
            )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--rounds", type=int, default=3)
    args = parser.parse_args()
    if args.rounds < 0:
        parser.error("rounds cannot be negative")
    rows = []
    for number in range(args.rounds + 1):
        for size in [32] if not number else ([0, 32] if number % 2 else [32, 0]):
            row = check(size, number == 0)
            rows.append(dict(row, round=number))
            print(number, row, flush=True)
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(json.dumps(rows, indent=2))
