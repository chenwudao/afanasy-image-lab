"""Four authenticated users, matched within each class, on isolated native CPU clusters."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import math
import os
import secrets
import statistics
import time

import cv2
import numpy as np

import integration
from control import read_events
from mixed_fault_check import session, submit_image
from web import account, create_app


def summarize(rows, threshold):
    normal = [r for r in rows if not r["urgent"]]
    high = [r for r in rows if r["urgent"]]
    # Only compare equal-sized, equal-priority streams with the same offered load.
    means = [statistics.mean(r["turn_ms"] for r in normal if r["user"] == u)
             for u in sorted({r["user"] for r in normal})]
    rates = [1 / max(1, value) for value in means]
    tail = sorted(r["turn_ms"] for r in rows)
    late = sum(r["wait_ms"] >= threshold for r in normal)
    return dict(normal_max_ms=max(r["wait_ms"] for r in normal),
                normal_mean_ms=statistics.mean(r["wait_ms"] for r in normal),
                urgent_median_ms=statistics.median(r["wait_ms"] for r in high),
                threshold_ms=threshold, late=late, ordinary=len(normal), late_fraction=late/len(normal),
                normal_jain=sum(rates)**2/(len(rates)*sum(x*x for x in rates)),
                turnaround_p95_ms=tail[math.ceil(len(tail)*.95)-1],
                turnaround_p99_ms=tail[math.ceil(len(tail)*.99)-1])


def trial(root, policy, threshold=3000):
    from cluster_driver import POLICIES
    if policy not in POLICIES:
        raise ValueError(policy)
    os.environ.update(IMAGE_LAB_SCHEDULER=policy, IMAGE_LAB_AGING_MS=str(threshold))
    root.mkdir()
    integration.start(root, workers=4, image_blocks=8192)
    password = secrets.token_urlsafe(24)
    names = ("alice", "bob", "carol", "dave")
    for name in names:
        account(name, password, "user")
    app = create_app()
    clients = [session(app, name, password) for name in names]

    def stream(u):
        urgent = u >= 2
        results = []
        for wave in range(4):
            target = wave * 450 + (210 if urgent else 0)
            time.sleep(max(0, start + target/1000 - time.monotonic()))
            sent = round((time.monotonic() - start) * 1000)
            key, expected = submit_image(clients[u], 48 if urgent else 128, 48 if urgent else 96,
                                         "high" if urgent else "normal", "invert" if urgent else "median")
            results.append((dict(user=names[u], urgent=urgent, wave=wave, target_ms=target,
                                 sent_ms=sent, key=key), expected, clients[u]))
        return results

    with ThreadPoolExecutor(4) as pool:
        start = time.monotonic() + .1
        submitted = [item for batch in pool.map(stream, range(4)) for item in batch]
    rows = []
    for row, expected, client in submitted:
        key = row["key"]
        count = 1 if row["urgent"] else 4
        def finished():
            events = read_events(key)[1]
            return events if sum(e["state"] == "committed" for e in events) >= count else None
        events = integration.until("competition " + key, finished)
        if Counter(e["tile"] for e in events if e["state"] == "committed") != Counter(range(count)):
            raise RuntimeError("inconsistent tile commits")
        response = client.get(f"/api/jobs/{key}/download")
        if response.status_code != 200:
            raise RuntimeError("download failed")
        np.testing.assert_array_equal(cv2.imdecode(np.frombuffer(response.data, np.uint8), 1), expected)
        queued = min(e["time_ms"] for e in events if e["state"] == "queued")
        first = min(e["time_ms"] for e in events if e["state"] == "dispatched")
        end = max(e["time_ms"] for e in events if e["state"] == "committed")
        row.update(wait_ms=first-queued, turn_ms=end-queued, queued_ms=queued, end_ms=end, commits=count)
        rows.append(row)
    duration = max(r["end_ms"] for r in rows) - min(r["queued_ms"] for r in rows)
    return dict(policy=policy, workers=4, users=4, verified=len(rows), batch_ms=duration,
                max_lag_ms=max(r["sent_ms"]-r["target_ms"] for r in rows),
                **summarize(rows, threshold), rows=sorted(rows, key=lambda r: r["queued_ms"]))
