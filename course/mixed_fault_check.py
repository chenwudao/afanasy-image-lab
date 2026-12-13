"""Exercise a late urgent job and an authenticated fault in an isolated CPU cluster."""

import argparse
from collections import Counter
import hashlib
import io
import json
import os
from pathlib import Path
import secrets
import tempfile

import cv2
import numpy as np

import integration
from control import read_events
from image_acceptance import serial_reference
from image_store import read
from web import account, create_app
from tile_layout import tile_count

HEADERS = {"X-Image-Lab": "1"}


def session(app, name, password):
    client = app.test_client()
    assert (
        client.post("/api/login", json={"name": name, "password": password}, headers=HEADERS).status_code
        == 200
    )
    return client


def submit_image(client, width, height, priority, op):
    bgr = np.random.default_rng(width).integers(0, 256, (height, width, 3), np.uint8)
    payload = cv2.imencode(".png", bgr)[1].tobytes()
    response = client.post(
        "/api/jobs",
        headers=HEADERS,
        data={"image": (io.BytesIO(payload), "sample.png"), "operation": op, "priority": priority},
    )
    assert response.status_code == 201
    return response.json["key"], serial_reference(bgr, op)


def exercise(root, workers, background_jobs, inject):
    gate = root / "pause-tile"
    gate.touch()
    os.environ.update(IMAGE_LAB_TEST_GATE_TILE=str(workers), IMAGE_LAB_TEST_GATE_MARKER=str(gate))
    integration.start(root, workers=workers)
    pw = secrets.token_urlsafe(24)
    for who, role in (("alice", "user"), ("bob", "user"), ("manager", "admin")):
        account(who, pw, role)
    app = create_app()
    alice, bob, admin = [session(app, n, pw) for n in ("alice", "bob", "manager")]
    normal, target = submit_image(alice, 385, 257, "normal", "median")

    background = [submit_image(alice, 65 + i, 63, "normal", "median") for i in range(background_jobs - 1)]

    def active_wave():
        records = read_events(normal)[1]
        committed = {e["tile"] for e in records if e["state"] == "committed"}
        running = [
            w
            for w in admin.get("/api/workers").json
            if w.get("key") == normal and w.get("pid") and w["tile"] == workers
        ]
        return (committed, max(running, key=lambda w: w["pid"])) if committed and running else None

    integration.until(
        "target held before staging",
        lambda: any(
            e["state"] == "test-before-stage" and e["tile"] == workers for e in read_events(normal)[1]
        ),
    )
    retained, victim = integration.until("committed tiles plus busy process", active_wave)
    hashes = {t: hashlib.sha256(read(normal, f"tile-{t}.rgb")).hexdigest() for t in retained}
    urgent, expected = submit_image(bob, 65, 63, "high", "gaussian")
    assert integration.until(
        "urgent admitted", lambda: any(e["state"] == "queued" for e in read_events(urgent)[1])
    )
    body = {k: victim[k] for k in ("tile", "pid", "attempt")}
    assert alice.post(f"/api/jobs/{normal}/terminate", headers=HEADERS, json=body).status_code == 403

    def stop_current():
        wave = active_wave()
        if not wave:
            return None
        current = {k: wave[1][k] for k in ("tile", "pid", "attempt")}
        response = admin.post(f"/api/jobs/{normal}/terminate", headers=HEADERS, json=current)
        if response.status_code == 409:
            return None  # The observed PID finished between polling and the guarded action.
        assert response.status_code == 200, (response.status_code, response.data)
        return current

    if inject:
        body = integration.until("one live attempt accepted for termination", stop_current)
    gate.unlink()
    job_metrics = []
    for client, key, image in [
        (bob, urgent, expected),
        (alice, normal, target),
        *((alice, k, im) for k, im in background),
    ]:
        integration.until("result ready", lambda: client.get(f"/api/jobs/{key}").json["complete"])
        response = client.get(f"/api/jobs/{key}/download")
        assert response.status_code == 200
        np.testing.assert_array_equal(
            cv2.imdecode(np.frombuffer(response.data, np.uint8), cv2.IMREAD_COLOR), image
        )
        events = read_events(key)[1]
        first = min(e["time_ms"] for e in events if e["state"] == "queued")
        last = max(e["time_ms"] for e in events if e["state"] == "committed")
        dispatched = [e for e in events if e["state"] == "dispatched"]
        unique = Counter(e["tile"] for e in events if e["state"] == "committed")
        assert unique == Counter(range(tile_count(image.shape[1], image.shape[0], 64)))
        job_metrics.append(
            dict(
                key=key,
                priority="high" if key == urgent else "normal",
                queued_ms=first,
                ready_ms=last,
                first_wait_ms=min(e["time_ms"] for e in dispatched) - first,
                commits=len(unique),
                extra_attempts=len(dispatched) - len(unique),
            )
        )
    logs = read_events(normal)[1]
    fault = {}
    if inject:
        attempts = [e for e in logs if e["tile"] == body["tile"]]
        restarted = next(
            e for e in attempts if e["state"] == "started" and e["attempt"] > body["attempt"]
        )
        assert restarted["pid"] != body["pid"] and any(e["state"] == "requeued" for e in attempts)
        fault = dict(old_pid=body["pid"], retry_pid=restarted["pid"], retried_tile=body["tile"])
    assert sum(j["extra_attempts"] for j in job_metrics) == int(inject)
    commits = Counter(e["tile"] for e in logs if e["state"] == "committed")
    assert commits == Counter(range(35))
    assert Counter(e["tile"] for e in read_events(urgent)[1] if e["state"] == "committed") == Counter(
        range(2)
    )
    assert all(
        hashlib.sha256(read(normal, f"tile-{t}.rgb")).hexdigest() == digest
        for t, digest in hashes.items()
    )

    def idle():
        slots = admin.get("/api/workers").json
        return len(slots) == workers and all(w["state"] == "idle" for w in slots)

    integration.until("all slots idle", idle)
    assert admin.get("/api/queue").json["total"] == 0
    return dict(
        workers=workers,
        **fault,
        background_jobs=background_jobs,
        injected=inject,
        jobs=job_metrics,
        preserved_hashes=len(hashes),
        normal_unique_commits=len(commits),
        urgent_unique_commits=2,
        pixel_differences=0,
        queue_at_end=0,
        idle_workers=workers,
        normal_events=logs,
        urgent_events=read_events(urgent)[1],
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--background-jobs", type=int, default=1)
    parser.add_argument("--policy", choices=["priority", "fifo"], default="priority")
    parser.add_argument("--no-fault", action="store_true")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if not 1 <= args.background_jobs <= 16 or not 1 <= args.workers < 35:
        parser.error("expected 1..16 background jobs and 1..34 workers")
    os.environ.update(
        IMAGE_LAB_SCHEDULER=args.policy,
        IMAGE_LAB_TILE_SIDE="64",
        IMAGE_LAB_BACKEND="cpu",
        IMAGE_LAB_DEMO_DELAY_MS="0",
        IMAGE_LAB_MAX_ACTIVE="32",
        IMAGE_LAB_USER_UPLOAD_BYTES="0",
    )
    with tempfile.TemporaryDirectory() as folder:
        try:
            report = exercise(Path(folder), args.workers, args.background_jobs, not args.no_fault)
        finally:
            integration.shutdown()
    report["policy"] = args.policy
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2))
    print({k: v for k, v in report.items() if not k.endswith("_events") and k != "jobs"})


if __name__ == "__main__":
    main()
