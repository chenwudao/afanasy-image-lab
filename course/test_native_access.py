"""Regression checks against the built native Web access boundary and its real inode image."""
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch

from werkzeug.security import generate_password_hash

from web_native import AccessError, native_request


class NativeAccessTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.database = root / "accounts.sqlite"
        environment = patch.dict(os.environ, IMAGE_LAB_ROOT=temp.name, IMAGE_LAB_AUTH_DB=str(self.database))
        environment.start()
        self.addCleanup(environment.stop)
        with sqlite3.connect(self.database) as db:
            db.executescript("""
                CREATE TABLE users(name TEXT PRIMARY KEY, password TEXT, role TEXT);
                CREATE TABLE sessions(token TEXT PRIMARY KEY, name TEXT, expires INTEGER);
            """)
            db.executemany("INSERT INTO users VALUES(?,?,?)", [
                (name, generate_password_hash("pass", method="pbkdf2:sha256:600000"), role)
                for name, role in (("甲", "user"), ("b", "user"), ("manager", "admin"))])
        subprocess.run(["af-image-fs", "init", "64"], check=True)

    def login(self, name, old_token=""):
        reply = json.loads(native_request("login", old_token, name=name, password="pass"))
        self.assertEqual(reply["name"], name)
        return reply["token"]

    def deny(self, code, action, token, **kwargs):
        with self.assertRaises(AccessError) as error:
            native_request(action, token, **kwargs)
        self.assertEqual(error.exception.status, code)

    def test_session_lifecycle(self):
        self.deny(401, "login", "", name="甲", password="wrong")
        self.deny(401, "session", "")
        token = self.login("甲")
        self.assertEqual(json.loads(native_request("session", token)), {"name": "甲", "role": "user"})
        self.deny(403, "admin", token, role="admin")
        rotated = self.login("甲", token)
        self.deny(401, "session", token)
        native_request("logout", rotated)
        self.deny(401, "session", rotated)

        # A session established by earlier Flask releases uses the same SHA-256 digest format.
        existing = hashlib.sha256(b"existing-cookie").hexdigest()
        with sqlite3.connect(self.database) as db:
            db.execute("INSERT INTO sessions VALUES(?,?,?)", (existing, "manager", int(time.time()) + 60))
        self.assertEqual(json.loads(native_request("admin", "existing-cookie"))["role"], "admin")
        with sqlite3.connect(self.database) as db:
            db.execute("UPDATE sessions SET expires=0")
        self.deny(401, "admin", "existing-cookie")

        # Include the alternative Werkzeug hash format without depending on its installed default.
        salt = "salt"
        derived = hashlib.scrypt(b"pass", salt=salt.encode(), n=16384, r=8, p=1).hex()
        with sqlite3.connect(self.database) as db:
            db.execute("UPDATE users SET password=? WHERE name='b'", (f"scrypt:16384:8:1${salt}${derived}",))
        previous = self.login("b")
        from web import account
        account("b", "replacement", "user")
        self.deny(401, "session", previous)
        self.deny(401, "login", "", name="b", password="pass")

    def test_admission_and_ownership(self):
        user, other, admin = self.login("甲"), self.login("b"), self.login("manager")
        import cv2
        import numpy as np
        key, old = "1" * 32, "2" * 32
        rgb = bytes(range(1,7))
        image = np.frombuffer(rgb,np.uint8).reshape(1,2,3)
        ok, encoded = cv2.imencode(".png", cv2.cvtColor(image, cv2.COLOR_RGB2BGR))
        self.assertTrue(ok)
        original = encoded.tobytes()
        spec = dict(key=key, width=2, height=1, side=1, operation="invert", priority="high",
                    suffix="png", filename="带引号 \".png", rgb_size=6, encoded_size=len(original))
        payload = rgb + original
        self.deny(400, "admit", user, payload=payload, **dict(spec, side=0))
        self.deny(400, "admit", user, payload=payload, **dict(spec, rgb_size=5))
        self.deny(400, "admit", user, payload=payload, **dict(spec, priority="other"))
        with patch.dict(os.environ, OPENCV_IO_MAX_IMAGE_PIXELS="1"):
            self.deny(413, "admit", user, payload=payload, **spec)
        self.deny(413, "admit", user, **dict(spec, encoded_size=16*1024*1024+1))
        self.deny(400, "admit", user, payload=payload, **dict(spec, suffix="jpg"))
        self.deny(400, "admit", user, payload=payload+b"trailing bytes", **spec)
        self.deny(401, "admit", "expired", payload=payload, **spec)
        self.deny(404, "manifest", user, key=key)
        admitted = json.loads(native_request("admit", user, owner="b", role="admin", payload=payload, **spec))
        self.assertEqual(admitted, {"tiles": 2, "priority": 100, "owner": "甲"})
        self.deny(409, "admit", other, payload=payload, **spec)
        manifest = native_request("manifest", user, key=key)
        self.assertEqual(manifest, native_request("manifest", admin, key=key))
        self.assertEqual(json.loads(manifest.split(b"\n", 1)[1])["filename"], spec["filename"])
        self.deny(404, "manifest", other, key=key, owner="b", role="admin")
        subprocess.run(["af-image-fs", "prepare", "/" + old, "1 1 1 gray normal\n", "3", "-"],
                       input=b"\0\0\0", check=True)
        self.deny(404, "manifest", user, key=old)
        self.assertIn(b"gray", native_request("manifest", admin, key=old))

    def test_archived_admin_routes(self):
        from web import create_app
        root = Path(os.environ["IMAGE_LAB_ROOT"])
        folder = root / "preset-runs" / "demo-check"
        runtime = folder / "isolated"
        runtime.mkdir(parents=True)
        (folder / "jobs").mkdir()
        (folder / "check.log").touch()
        key = "3" * 32
        record = dict(key=key, root="isolated", id=12, width=1, height=1, filename="demo.png",
                      run_id=folder.name, owner=None)
        (folder / "jobs" / (key + ".json")).write_text(json.dumps(record))
        env = dict(os.environ, IMAGE_LAB_ROOT=str(runtime))
        subprocess.run(["af-image-fs", "init", "64"], env=env, check=True)
        subprocess.run(["af-image-fs", "prepare", "/" + key, "1 1 1 gray normal\n", "3", "-"],
                       input=b"\0\0\0", env=env, check=True)
        client = create_app().test_client()
        headers = {"X-Image-Lab": "1"}
        for user, expected in (("甲", 404), ("manager", 200)):
            response = client.post("/api/login", json={"name": user, "password": "pass"}, headers=headers)
            self.assertEqual(response.status_code, 200)
            self.assertNotIn("token", response.get_json())
            self.assertEqual(client.get("/api/jobs/" + key).status_code, expected)
            self.assertEqual(client.get("/api/presets").status_code, 200 if user=="manager" else 403)
            for endpoint in ("replays", "replays/joint", "replays/competition?download=source"):
                with client.get("/api/" + endpoint) as r:
                    self.assertEqual(r.status_code, 200 if user=="manager" else 403)
            if user != "manager":
                self.assertEqual(client.post("/api/jobs/demo", headers=headers).status_code, 403)
                self.assertEqual(client.post("/api/jobs/" + key + "/terminate", headers=headers).status_code, 403)
            self.assertEqual(client.post("/api/logout", headers=headers).status_code, 200)


if __name__ == "__main__":
    unittest.main()
