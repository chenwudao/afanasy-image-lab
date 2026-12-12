"""Compare 1/2/4/8 registered afrender slots on the same CPU and memory budget."""

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import secrets
import socket
import subprocess
import time

import cv2
import numpy as np
import requests

from control import read_events
from filter_benchmark import benchmark_cluster, cpu_seconds
from http_benchmark import pressure
from image_acceptance import serial_reference
from workload_benchmark import round_order, storage_metrics
from tile_layout import tile_count


def fixtures(case):
    shapes = [(513, 513), (513, 513), (129, 97)] if case == "mixed" else [(1025, 769)]
    items = []
    for i, (w, h) in enumerate(shapes):
        image = np.random.default_rng(i).integers(0, 256, (h, w, 3), np.uint8)
        op = "invert" if case == "invert" else "gaussian"
        encoded = cv2.imencode(".png", image)[1].tobytes()
        items.append((encoded, serial_reference(image, op), op))
    return items


def login(url, name):
    pw = secrets.token_urlsafe(18)
    session = requests.Session()
    session.headers["X-Image-Lab"] = "1"
    session.post(
        url + "register", json=dict(name=name, password=pw, role="user"), timeout=5
    ).raise_for_status()
    session.post(url + "login", json=dict(name=name, password=pw), timeout=5).raise_for_status()
    return session


def measure(args, case, report):
    items = fixtures(case)
    with benchmark_cluster(args, "cpu", False, memory_limit="768M", storage_metrics=True) as (
        root,
        admin,
        cg,
        mask,
        url,
        unit,
    ):
        with login(url, "alice") as alice, login(url, "bob") as bob:
            rows = report["jobs"] = []
            for i, (data, expected, op) in enumerate(items):
                urgent = case == "mixed" and i == 2
                rows.append(
                    dict(
                        index=i,
                        owner="bob" if urgent else "alice",
                        priority="high" if urgent else "normal",
                        planned_ms=1500 if urgent else 0,
                        input_sha256=hashlib.sha256(data).hexdigest(),
                        width=expected.shape[1],
                        height=expected.shape[0],
                        operation=op,
                    )
                )
            cpu0 = cpu_seconds(cg)
            start = time.monotonic_ns()

            def upload(row):
                data = items[row["index"]][0]
                time.sleep(max(0, (start + row["planned_ms"] * 1000000 - time.monotonic_ns()) / 1e9))
                row["sent_ms"] = (time.monotonic_ns() - start) / 1e6
                response = requests.post(
                    url + "jobs",
                    cookies=(bob if row["owner"] == "bob" else alice).cookies.get_dict(),
                    headers={"X-Image-Lab": "1"},
                    files={"image": ("sample.png", data)},
                    data={"operation": row["operation"], "priority": row["priority"]},
                    timeout=30,
                )
                row["http_status"] = response.status_code
                response.raise_for_status()
                row["key"] = response.json()["key"]

            with ThreadPoolExecutor(len(rows)) as pool:
                list(pool.map(upload, rows))
            downloaded = {}
            while len(downloaded) < len(rows):
                if time.monotonic_ns() - start > 180 * 10**9:
                    raise TimeoutError("timed out draining jobs")
                response = admin.get(url + "jobs", timeout=10)
                response.raise_for_status()
                states = {j["key"]: j["state"].split() for j in response.json()}
                for row in rows:
                    key = row["key"]
                    row["last_native_state"] = states.get(key, [])
                    if "ERR" in states.get(key, []):
                        raise RuntimeError("native job failed")
                    if key not in downloaded and "DON" in states.get(key, []):
                        client = bob if row["owner"] == "bob" else alice
                        result = client.get(url + "jobs/" + key + "/download", timeout=10)
                        result.raise_for_status()
                        downloaded[key] = result.content
                        row["downloaded_ms"] = (time.monotonic_ns() - start) / 1e6
                if len(downloaded) < len(rows):
                    time.sleep(0.25)
            end = time.monotonic_ns()
            cpu = cpu_seconds(cg) - cpu0
            events = {}
            for row, (_, expected, _) in zip(rows, items):
                key = row["key"]
                image = cv2.imdecode(np.frombuffer(downloaded[key], np.uint8), cv2.IMREAD_COLOR)
                np.testing.assert_array_equal(image, expected)
                _, records = read_events(key, root=root)
                commits = Counter(e["tile"] for e in records if e["state"] == "committed")
                assert commits == Counter(range(tile_count(row["width"], row["height"], args.side)))
                first = {
                    s: min(e["time_ms"] for e in records if e["state"] == s)
                    for s in ("dispatched", "queued")
                }
                row.update(
                    first_wait_ms=first["dispatched"] - first["queued"], unique_commits=len(commits)
                )
                events[key] = records
            lock = storage_metrics(root / "storage-metrics.tsv", start, end)
            wall = (end - start) / 1e9
            slots = {e["worker"] for es in events.values() for e in es if e["state"] == "dispatched"}
            result = dict(
                wall_s=wall,
                cpu_s=cpu,
                cpu_affinity=mask,
                ram_peak_mib=int((cg / "memory.peak").read_text()) / 2**20,
                mpix_s=sum(r["width"] * r["height"] for r in rows) / 1e6 / wall,
                write_lock_wait_ms=lock["by_mode"]["write"]["total_wait_ns"] / 1e6,
                used_workers=sorted(slots),
                normal_max_first_wait_ms=max(
                    r["first_wait_ms"] for r in rows if r["priority"] == "normal"
                ),
                pixel_differences=0,
                jobs=rows,
            )
            if case == "mixed":
                result.update(pressure(rows, events, args.workers))
                cutoff = result["first_high_queued_epoch_ms"] + 5000
                normal = [e for r in rows if r["priority"] == "normal" for e in events[r["key"]]]
                result["normal_tiles_waiting_at_cutoff"] = sum(
                    e["state"] == "queued" and e["time_ms"] <= cutoff for e in normal
                ) - sum(e["state"] == "dispatched" and e["time_ms"] <= cutoff for e in normal)
                result["high_first_wait_ms"] = rows[-1]["first_wait_ms"]
            response = admin.get(url + "queue", timeout=5)
            response.raise_for_status()
            assert response.json()["total"] == 0
    for port in (args.port, args.native_port):
        listeners = subprocess.check_output(["ss", "-Hltn", "sport", "=", str(port)], text=True)
        assert not listeners.strip(), f"port {port} still listening after shutdown"
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--native-port", type=int, default=0)
    parser.add_argument("--rounds", type=int, default=3)
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--case", action="append", choices=("invert","gaussian","mixed"))
    parser.add_argument("--worker-counts", type=int, nargs="+", default=[1,2,4,8])
    args = parser.parse_args()
    if min(args.worker_counts) < 1:
        parser.error("worker counts must be positive")
    cases = list(dict.fromkeys(args.case or ["invert","gaussian","mixed"]))
    counts = list(dict.fromkeys(args.worker_counts))
    if args.rounds < 1:
        parser.error("rounds must be positive")
    requested_ports = (args.port, args.native_port)
    args.side = 256
    rows = json.loads(args.output.read_text()) if args.resume else []
    for number in range(1, args.rounds + 1):
        for case in round_order(cases, number):
            for workers in round_order(counts, number):
                if any(
                    r["round"] == number and r["case"] == case and r["workers"] == workers and r["ok"]
                    for r in rows
                ):
                    continue
                with socket.socket() as web_probe, socket.socket() as native_probe:
                    web_probe.bind(("127.0.0.1", requested_ports[0]))
                    native_probe.bind(("127.0.0.1", requested_ports[1]))
                    args.port, args.native_port = (
                        web_probe.getsockname()[1],
                        native_probe.getsockname()[1],
                    )
                args.workers = workers
                row = dict(round=number, case=case, workers=workers)
                try:
                    row.update(measure(args, case, row), ok=True)
                except (RuntimeError, OSError, AssertionError, ValueError) as error:
                    row.update(ok=False, error=str(error))
                rows.append(row)
                tmp = args.output.with_suffix(".tmp")
                tmp.write_text(json.dumps(rows, indent=2))
                tmp.replace(args.output)
                print(number, case, workers, row.get("wall_s", row.get("error")), flush=True)
                if not row["ok"]:
                    raise SystemExit(1)


if __name__ == "__main__":
    main()
