"""Measure admission consistency when a native registration acknowledgement is lost."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import io
import json
from pathlib import Path
from queue import Queue
import secrets
import tempfile
from unittest.mock import patch

from photo_set import photo
from image_acceptance import serial_reference
import cv2
import numpy as np

import integration
from image_store import fs
from web import account, create_app, reconcile_prepared, retry_unconfirmed


def observe(root, boundary, explicit=True, restart=False, abandoned=False):
    integration.start(root, workers=2)
    import af

    password = secrets.token_urlsafe(24)
    account("tester", password, "user")
    recovery = Queue() if abandoned else None
    client = create_app(recovery=recovery).test_client()
    headers = {"X-Image-Lab": "1"}
    login = client.post("/api/login", json={"name": "tester", "password": password}, headers=headers)
    assert login.status_code == 200
    source=photo(0,32,32)
    reference=serial_reference(source,"median")
    payload=cv2.imencode(".png",source)[1].tobytes()

    def submit(active_client=None):
        return (active_client or client).post(
            "/api/jobs",
            data={"image": (io.BytesIO(payload), "same.png"), "operation": "median"},
            headers=headers,
        )

    if explicit:
        headers["Idempotency-Key"] = secrets.token_hex(16)
    original_send = af.Job.send

    def interrupt(job, *args, **kwargs):
        if boundary == "after_native_registration":
            ok, reply = original_send(job, *args, **kwargs)
            assert ok and reply["id"] > 0
        raise ConnectionError("injected loss at native registration boundary")

    with patch.object(af.Job, "send", interrupt):
        initial = submit()
    assert initial.status_code == 503
    before = [j["id"] for j in af.Cmd().getJobList() if j["name"].startswith("Image ")]
    assert len(before) == int(boundary == "after_native_registration")
    assert fs("list", "/").decode().splitlines() == [initial.json["key"]]
    if abandoned:
        key = initial.json["key"]
        assert recovery.qsize() == 1
        recovery.put(None)
        retry_unconfirmed(recovery)
        endpoint = "/api/jobs/" + key
        integration.until("orphan completion", lambda: client.get(endpoint).json["complete"], 30)
        result = client.get(endpoint + "/download")
        np.testing.assert_array_equal(cv2.imdecode(np.frombuffer(result.data, np.uint8), 1),
                                      reference)
        assert [j["name"] for j in af.Cmd().getJobList() if j["name"].startswith("Image ")] == ["Image " + key]
        assert [j["key"] for j in client.get("/api/jobs").json] == [key]
        assert fs("list", "/").decode().splitlines() == [key]
        assert {p.name for p in root.iterdir() if p.is_dir() and len(p.name)==32} == {key}
        return dict(boundary=boundary, client_retries=0, native_job_count=1, host_job_dirs=1,
                    mirror_job_count=1, orphan_keys=0, pixel_differences=0)
    # Recreate the web app/session and restart the native cluster on the same store.
    if restart:
        integration.shutdown()
        integration.start(root, workers=2)
        reconcile_prepared()
        assert len([j for j in af.Cmd().getJobList() if j["name"].startswith("Image ")])==1
    client = create_app().test_client()
    assert client.post("/api/login", json={"name":"tester","password":password}, headers=headers).status_code == 200
    if explicit and not restart:
        app = create_app()
        clients = [app.test_client() for _ in range(4)]
        for peer in clients:
            assert peer.post("/api/login", json={"name":"tester","password":password}, headers=headers).status_code == 200
        with ThreadPoolExecutor(max_workers=len(clients)) as pool:
            replies = list(pool.map(submit, clients))
        retry = replies[0]
        assert all(response.status_code == 201 and response.json == retry.json for response in replies)
    else:
        retry = submit()
    assert retry.status_code == 201
    if before:
        assert before == [retry.json["id"]]
    visible = client.get("/api/jobs")
    assert visible.status_code == 200
    keys = {j["key"] for j in visible.json}
    disk = set(fs("list", "/").decode().splitlines())
    key = retry.json["key"]
    assert initial.json["key"] == key
    actual = [j["name"] for j in af.Cmd().getJobList() if j["name"].startswith("Image ")]
    host = {p.name for p in root.iterdir() if p.is_dir() and len(p.name)==32}
    assert keys == disk == host == {key} and actual == ["Image " + key] and len(visible.json) == 1
    assert retry.json["id"] == visible.json[0]["id"]
    if explicit:
        assert submit().json == retry.json
        conflict = client.post("/api/jobs", data={"image":(io.BytesIO(payload),"same.png"),"operation":"gray"}, headers=headers)
        assert conflict.status_code == 409
    integration.until("download ready", lambda: client.get(f"/api/jobs/{key}").json["complete"])
    result = client.get(f"/api/jobs/{key}/download")
    assert result.status_code == 200
    np.testing.assert_array_equal(cv2.imdecode(np.frombuffer(result.data,np.uint8),cv2.IMREAD_COLOR),
                                  reference)
    assert len([j for j in af.Cmd().getJobList() if j["name"].startswith("Image ")]) == 1
    assert len(client.get("/api/jobs").json) == 1
    assert fs("list", "/").decode().splitlines() == [key]
    return dict(
        simultaneous_retries=4 if explicit and not restart else 1,
        boundary=boundary, restart=restart, explicit_request_id=explicit, native_job_count=len(actual), host_job_dirs=len(host), pixel_differences=0,
        initial_http_status=initial.status_code,
        retry_http_status=retry.status_code,
        mirror_job_count=len(disk),
        native_user_jobs=len(keys),
        orphan_keys=len(disk - keys),
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--abandoned", action="store_true", help="recover without a client retry")
    args = parser.parse_args()
    results = []
    for boundary in ("before_native_registration", "after_native_registration"):
        modes = [(True,False)] if args.abandoned else [(True,False),(False,False),(True,True),(False,True)]
        for explicit, restart in modes:
            with tempfile.TemporaryDirectory() as folder:
                try:
                    results.append(observe(Path(folder), boundary, explicit, restart, args.abandoned))
                finally:
                    integration.shutdown()
    args.output.parent.mkdir(exist_ok=True, parents=True)
    args.output.write_text(json.dumps(results, indent=2))
    print(results)


if __name__ == "__main__":
    main()
