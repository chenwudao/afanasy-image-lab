"""Check real dispatches with three competing jobs on a single busy slot."""

import argparse
import json
import os
from pathlib import Path
import secrets
import tempfile
import time

import cv2
import numpy as np

import integration
from console_cluster import POLICIES
from control import read_events
from mixed_fault_check import HEADERS, session, submit_image
from web import account, create_app


def run(root, policy):
    os.environ.update(
        IMAGE_LAB_SCHEDULER="priority",
        IMAGE_LAB_TILE_SIDE="64",
        IMAGE_LAB_AGING_MS="200" if policy == "aging" else "120000",
        IMAGE_LAB_BACKEND="cpu",
        IMAGE_LAB_DEMO_DELAY_MS="0",
    )
    marker = root / "hold-first-tile"
    marker.touch()
    os.environ.update(IMAGE_LAB_TEST_GATE_TILE="0", IMAGE_LAB_TEST_GATE_MARKER=str(marker))
    integration.start(root, workers=1)
    password = secrets.token_urlsafe(20)
    for name in ("alice", "bob", "manager"):
        account(name, password, "admin" if name == "manager" else "user")
    app = create_app()
    alice, bob, manager = [session(app, n, password) for n in ("alice", "bob", "manager")]

    def switch(client, name):
        return client.post("/api/scheduler", json={"policy": name}, headers=HEADERS)

    assert switch(alice, "fifo").status_code == 403
    assert switch(manager, "unknown").status_code == 400
    blocker, _ = submit_image(alice, 32, 32, "normal", "gray")
    integration.until(
        "busy slot", lambda: any(e["state"] == "test-before-stage" for e in read_events(blocker)[1])
    )
    specs = [(alice, 129, "normal"), (bob, 65, "normal"), (alice, 193, "high")]
    jobs = []
    for client, w, level in specs:
        item = submit_image(client, w, 32, level, "gray")
        jobs.append(item)
        integration.until(
            "native queue entry", lambda: any(e["state"] == "queued" for e in read_events(item[0])[1])
        )
    if policy == "aging":
        time.sleep(0.25)
    assert switch(manager, policy).json["policy"] == policy
    assert manager.get("/api/queue").json["policy"] == policy
    assert manager.get("/api/scheduler").json["policy"] == policy
    assert not any(e["state"] == "dispatched" for key, _ in jobs for e in read_events(key)[1])
    marker.unlink()
    dispatches = []
    for i, (key, image) in enumerate(jobs):
        client = specs[i][0]
        integration.until("PNG ready", lambda: client.get(f"/api/jobs/{key}").json["complete"])
        png = client.get(f"/api/jobs/{key}/download").data
        np.testing.assert_array_equal(cv2.imdecode(np.frombuffer(png, np.uint8), cv2.IMREAD_COLOR), image)
        for event in manager.get(f"/api/jobs/{key}/events").json["events"]:
            if event["state"] == "dispatched":
                assert event["decision"]["policy"] == policy
                assert event["decision"]["priority"] == specs[i][2]
                dispatches.append(dict(event, job=i))
    dispatches.sort(key=lambda e: e["dispatch_sequence"])
    order = [e["job"] for e in dispatches]
    assert len(order) == 9
    expected = {
        "fifo": [0, 0, 0, 1, 1, 2, 2, 2, 2],
        "priority": [2, 2, 2, 2, 0, 0, 0, 1, 1],
        "sjf": [2, 2, 2, 2, 1, 1, 0, 0, 0],
        "fair": [2, 1, 2, 1, 2, 2, 0, 0, 0],
        "weighted": [2, 2, 2, 0, 2, 0, 0, 1, 1],
        "aging": [0, 0, 0, 1, 1, 2, 2, 2, 2],
    }
    if policy == "adaptive":
        assert order[:5] == [2, 2, 2, 0, 2] and dispatches[5]["decision"]["rule"] == "fair", order
    else:
        assert order == expected[policy], (policy, order)
    if policy == "aging":
        assert all(e["decision"]["waited_ms"] >= 200 for e in dispatches[:5])
    if policy == "sjf":
        assert [e["decision"]["weight"] for e in dispatches] == [3] * 4 + [1] * 5
    first = next(e for e in read_events(blocker)[1] if e["state"] == "dispatched")
    assert first["decision"]["policy"] == "priority"
    assert len([e for e in read_events(blocker)[1] if e["state"] == "committed"]) == 1
    return dict(policy=policy, order=order, dispatches=dispatches, correct_images=3)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--policy", choices=POLICIES, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        try:
            result = run(Path(tmp), args.policy)
            args.output.parent.mkdir(exist_ok=True, parents=True)
            args.output.write_text(json.dumps(result, indent=2))
            print(result["policy"], result["order"])
        finally:
            integration.shutdown()
