"""Linux acceptance for scheduling, admission and job ownership."""

import io
import os
from pathlib import Path
import secrets
import tempfile
from unittest.mock import patch

import cv2
from photo_set import photo

from control import read_events
from preset_archive import record_action
from image_store import fs
import integration
from mixed_fault_check import HEADERS, session, submit_image
from web import account, create_app


def check(policy, root):
    os.environ.update(
        IMAGE_LAB_SCHEDULER=policy,
        IMAGE_LAB_TILE_SIDE="64",
        IMAGE_LAB_BACKEND="cpu",
        IMAGE_LAB_USER_UPLOAD_BYTES="0",
        IMAGE_LAB_MAX_ACTIVE="32",
    )
    integration.start(root, workers=2 if policy == "priority" else 1)
    password = secrets.token_urlsafe(18)
    for name in ("alice", "bob"):
        account(name, password, "user")
    app = create_app()
    alice, bob = [session(app, name, password) for name in ("alice", "bob")]

    def post(client, key, action):
        return client.post(f"/api/jobs/{key}/{action}", headers=HEADERS)

    if policy == "priority":
        account("manager", password, "admin")
        manager = session(app, "manager", password)

        def resize(count):
            return manager.post("/api/slots", headers=HEADERS, json={"count": count})

        assert alice.post("/api/slots", headers=HEADERS, json={"count": 1}).status_code == 403
        assert resize(3).status_code == 400 and resize(1).status_code == 200
        sample, _ = submit_image(alice, 96, 16, "normal", "invert")
        integration.until("single slot", lambda: alice.get(f"/api/jobs/{sample}").json["complete"])
        assert {e["worker"] for e in read_events(sample)[1] if e["state"] == "dispatched"} == {
            "image-render-0"
        }
        assert resize(2).status_code == 200
        assert post(alice, sample, "delete").status_code == 200
        with patch.dict(os.environ, IMAGE_LAB_DEMO_DELAY_MS="6000"):
            key, _ = submit_image(alice, 96, 72, "normal", "gray")
        integration.until("started", lambda: any(e["state"] == "started" for e in read_events(key)[1]))
        assert post(bob, key, "cancel").status_code == 404
        assert post(alice, key, "delete").status_code == 409
        with patch.dict(os.environ, IMAGE_LAB_MAX_ACTIVE="1"):
            limited = session(create_app(), "bob", password)
            png = cv2.imencode(".png", photo(1, 8, 8))[1].tobytes()
            response = limited.post(
                "/api/jobs", data={"image": (io.BytesIO(png), "b.png")}, headers=HEADERS
            )
            assert response.status_code == 429 and response.json["error"] == "queue_full"
        with patch.dict(os.environ, IMAGE_LAB_OWNER_ACTIVE="1"):
            scoped = create_app()
            limited = session(scoped, "alice", password)
            other = session(scoped, "bob", password)
            def upload(client):
                return client.post("/api/jobs",data={"image":(io.BytesIO(png),"c.png")},headers=HEADERS)
            rejected = upload(limited)
            assert rejected.status_code == 429 and rejected.json["error"] == "owner_queue_full"
            assert rejected.headers["Retry-After"] == "2"
            admitted = upload(other)
            assert admitted.status_code == 201
            other_key = admitted.json["key"]
            assert post(alice, key, "cancel").status_code == 200
            if output := os.environ.get("IMAGE_LAB_PRESET_ROOT"):
                record_action(output, key, "cancel")
            integration.until("other account completes", lambda: other.get(f"/api/jobs/{other_key}").json["complete"])
            assert post(other, other_key, "delete").status_code == 200
        integration.until("cancelled", lambda: "OFF" in alice.get("/api/jobs").json[0]["state"])
        integration.until("removed", lambda: post(alice, key, "delete").status_code == 200)
        assert not fs("list", "/").strip()
        with patch.dict(os.environ, IMAGE_LAB_USER_UPLOAD_BYTES="1"):
            quota = session(create_app(), "alice", password)
            response = quota.post(
                "/api/jobs", data={"image": (io.BytesIO(png), "c.png")}, headers=HEADERS
            )
            assert response.status_code == 413 and response.json["error"] == "upload_quota"
        key, _ = submit_image(alice, 16, 16, "normal", "gray")
        integration.until("complete", lambda: alice.get(f"/api/jobs/{key}").json["complete"])
        assert post(bob, key, "delete").status_code == 404
        assert post(alice, key, "delete").status_code == 200
        assert post(alice, key, "delete").status_code == 200
        assert not fs("list", "/").strip()
        print("PASS cancellation, deletion, ownership, active and storage limits")
        return
    with patch.dict(os.environ, IMAGE_LAB_DEMO_DELAY_MS="2500"):
        first, _ = submit_image(alice, 32, 32, "normal", "gray")
    integration.until(
        "first tile started", lambda: any(e["state"] == "started" for e in read_events(first)[1])
    )
    keys = [
        submit_image(client, w, 32, "normal", "gray")[0]
        for client, w in [(alice, 193), (bob, 129), (alice, 32)]
    ]
    for client, key in zip([alice, bob, alice], keys):
        integration.until("all results", lambda: client.get(f"/api/jobs/{key}").json["complete"])
    order = [
        i
        for _, i in sorted(
            (e["dispatch_sequence"], i)
            for i, k in enumerate(keys)
            for e in read_events(k)[1]
            if e["state"] == "dispatched"
        )
    ]
    print(policy, order)
    assert order == ([2, 1, 1, 1, 0, 0, 0, 0] if policy == "sjf" else [1, 0, 1, 0, 1, 0, 0, 2])


if __name__ == "__main__":
    for policy in ("sjf", "fair", "priority"):
        with tempfile.TemporaryDirectory() as folder:
            try:
                check(policy, Path(folder))
            finally:
                integration.shutdown()
