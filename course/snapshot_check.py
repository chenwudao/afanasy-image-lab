"""Round trip a real inactive store, including native jobs, owner login and results."""

from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
import cv2
import numpy as np
import requests

from instance_snapshot import copy_instance
from integration import until
from memory_acceptance import ports


@contextmanager
def service(root):
    cfg = ports()
    url = f"http://127.0.0.1:{cfg.port}/api/"
    proc = subprocess.Popen(
        [
            sys.executable,
            str(Path(__file__).with_name("console_cluster.py").resolve()),
            "--port",
            str(cfg.port),
            "--native-port",
            str(cfg.native_port),
            "--workers",
            "2",
            "--route",
            "auto",
        ],
        env=dict(os.environ, IMAGE_LAB_ROOT=str(root)),
    )
    try:

        def ready():
            if proc.poll() is not None:
                raise RuntimeError("service exited")
            try:
                return requests.get(url + "setup", timeout=1).ok
            except requests.RequestException:
                return False

        until("cluster", ready, 35)
        yield url
    finally:
        proc.terminate()
        proc.wait(timeout=30)


def test():
    with tempfile.TemporaryDirectory() as tmp, requests.Session() as client:
        client.trust_env = False
        client.headers["X-Image-Lab"] = "1"
        root, archive, second = [Path(tmp) / n for n in ("first", "snapshot", "restored")]
        pw = secrets.token_urlsafe(22)
        with service(root) as url:
            client.post(
                url + "setup",
                json=dict(manager=pw, user=pw, code=(root / "setup-code").read_text().strip()),
                timeout=8,
            ).raise_for_status()
            client.post(url + "login", json=dict(name="user", password=pw), timeout=8).raise_for_status()
            img = np.random.default_rng(99).integers(0, 256, (233, 377, 3), np.uint8)
            ack = client.post(
                url + "jobs",
                files={"image": ("sample.png", cv2.imencode(".png", img)[1].tobytes())},
                timeout=10,
            )
            ack.raise_for_status()
            path = "jobs/" + ack.json()["key"]
            until("complete", lambda: client.get(url + path, timeout=3).json()["complete"], 35)
            first = client.get(url + path + "/download", timeout=10).content
            try:
                copy_instance(root, archive)
            except BlockingIOError:
                pass
            else:
                raise AssertionError("live backup allowed")
        count = copy_instance(root, archive)
        assert copy_instance(archive, second, True) == count
        with service(second) as url:
            assert client.get(url + path, timeout=4).status_code == 401
            client.post(url + "login", json=dict(name="user", password=pw), timeout=8).raise_for_status()
            assert client.get(url + path + "/download", timeout=8).content == first
            assert len(client.get(url + "jobs", timeout=6).json()) == 1
            assert client.post(url + path + "/verify", timeout=8).json()["verified"]
        return dict(
            files=count,
            active_refused=True,
            old_session_refused=True,
            restored_jobs=1,
            result_sha256=hashlib.sha256(first).hexdigest(),
        )


if __name__ == "__main__":
    Path(sys.argv[1]).write_text(json.dumps(test(), indent=2))
