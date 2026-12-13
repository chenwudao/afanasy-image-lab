"""Verify native durability across pauses and fallback from the shared source pool."""

import io
import os
from pathlib import Path
import tempfile
import secrets

import cv2
import numpy as np

import integration
from control import read_events
from image_acceptance import serial_reference
from mixed_fault_check import session, HEADERS
from web import account, create_app


def check(root):
    os.environ.update(
        IMAGE_LAB_ROOT=str(root),
        IMAGE_LAB_BACKEND="cpu",
        IMAGE_LAB_TILE_SIDE="64",
        IMAGE_LAB_DEMO_DELAY_MS="0",
        TILEFLOW_POOL="missing-" + secrets.token_hex(10),
        TILEFLOW_POOL_BYTES="0",
    )
    password = secrets.token_urlsafe(24)
    for name, role in (("alice", "user"), ("bob", "user"), ("manager", "admin")):
        account(name, password, role)

    def start():
        integration.start(root, workers=2)
        app = create_app()
        return [session(app, n, password) for n in ("alice", "bob", "manager")]

    alice, bob, manager = start()
    image = np.random.default_rng(7).integers(0, 256, (130, 150, 3), np.uint8)

    def upload(client):
        r = client.post(
            "/api/jobs",
            data={
                "image": (io.BytesIO(cv2.imencode(".png", image)[1].tobytes()), "restart.png"),
                "operation": "median",
            },
            headers=HEADERS,
        )
        assert r.status_code == 201
        return r.json["key"]

    key = upload(alice)
    path = "/api/jobs/" + key

    def post(client, action, status):
        r = client.post(path + "/" + action, json={}, headers=HEADERS)
        assert r.status_code == status, (action, r.status_code)

    def committed():
        return alice.get(path).json["committed"]

    integration.until("first saved tile", committed)
    post(manager, "pause", 403)
    post(bob, "pause", 404)
    post(alice, "pause", 200)
    integration.until(
        "paused and drained", lambda: all(w.get("key") != key for w in manager.get("/api/workers").json)
    )
    saved = committed()
    assert 0 < len(saved) < 9
    integration.shutdown()
    alice, bob, manager = start()
    assert alice.get("/api/jobs").json[0]["paused"]
    assert committed() == saved
    post(alice, "resume", 200)
    integration.until("complete after restart", lambda: alice.get(path).json["complete"])
    actual = cv2.imdecode(np.frombuffer(alice.get(path + "/download").data, np.uint8), cv2.IMREAD_COLOR)
    np.testing.assert_array_equal(actual, serial_reference(image, "median"))
    events = read_events(key)[1]
    for state in ("committed", "source-inode", "dispatched"):
        assert sorted(e["tile"] for e in events if e["state"] == state) == list(range(9)), state
    print(dict(restarted=True, retained=saved, commits=9, mirror_reads=9, pixel_differences=0))
    key = upload(manager)
    path = "/api/jobs/" + key
    post(manager, "pause", 200)
    post(manager, "cancel", 200)
    post(manager, "resume", 409)
    print("PASS admin own pause/cancel, terminal cancellation")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as folder:
        try:
            check(Path(folder))
        finally:
            integration.shutdown()
