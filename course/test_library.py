"""Exercise library changes against a disposable instance and real Flask routes."""
from pathlib import Path
import fcntl
import tempfile
import unittest
from threading import Lock
from types import SimpleNamespace
from unittest.mock import patch

from flask import Flask, g

import replays
import test_api
from preset_archive import write_record
from test_runner import new_run


class TestLibrary(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.running = None
        app = Flask(__name__)
        app.testing = True

        @app.before_request
        def admin():
            g.user = {"role": "admin", "name": "operator"}

        test_api.install(app, self.root, self.root, Lock(), lambda: self.running, None, self.root)
        self.client = app.test_client()
        self.plan = dict(category="special", special="banker", name="sample")
        self.folder = new_run(self.root, self.plan)
        self.key = self.folder.name
        self.report = dict(id=self.key, plan=self.plan, trials=[],
                           matrix=dict(rows=[], checks=[dict(id="banker")], execution=dict(repetitions=0)),
                           verification=[dict(id="banker", state="evidence", evidence=dict(rows=[["ok"]])),
                                         dict(id="banker", state="passed")])
        write_record(self.folder/"report.json", self.report)
        write_record(self.folder/"status.json", dict(name="sample", status="passed", completed=1,
                     total=1, replay=replays.publication(self.report, self.folder)))
        replays.select_case(self.folder, True)

    def change(self, kind, key, action="delete", expected=200):
        response = self.client.post(f"/api/testing/{kind}/{key}/{action}", json={})
        self.assertEqual(response.status_code, expected, response.data[:200])

    def test_record_first(self):
        self.change("records", self.key)
        self.assertEqual(self.client.get("/api/testing/records").json["records"], [])
        self.assertEqual(self.client.get("/api/testing/records/"+self.key).status_code, 404)
        self.assertEqual(replays.lookup(self.root, self.key), self.report)
        self.change("replays", self.key)
        self.assertFalse(self.folder.exists())

    def test_replay_first(self):
        self.change("replays", self.key)
        self.assertIsNone(replays.lookup(self.root, self.key))
        self.assertEqual(self.client.get("/api/testing/records/"+self.key).json["report"], self.report)
        self.change("records", self.key)
        self.assertFalse(self.folder.exists())

    def test_stale_confirmation_and_detached_runner(self):
        url = "/api/testing/records/"+self.key+"/delete"
        self.assertEqual(self.client.post(url, json={"keepOther":False}).status_code, 409)
        with (self.folder/"check.log").open("rb") as log:
            fcntl.flock(log, fcntl.LOCK_EX)
            self.change("records", self.key, expected=409)
        self.assertTrue(replays.selected(self.folder))

    def test_running_and_invalid_targets(self):
        self.running = ("matrix", self.folder, SimpleNamespace(poll=lambda: None))
        for kind in ("records", "replays"):
            self.change(kind, self.key, expected=409)
        (self.root/"matrix-link").symlink_to(self.folder)
        self.change("records", "matrix-link", expected=404)
        self.change("presets", "invalid", expected=404)
        self.assertTrue(self.folder.exists())

    @patch("test_api.machine", return_value={})
    def test_packaged_entries_are_instance_local(self, _):
        def visible():
            return {g["code"] for g in self.client.get("/api/testing/catalog").json["groups"]}
        self.change("presets", "T01")
        self.assertNotIn("T01", visible())
        self.assertIn("check-baseline", visible())
        self.change("presets", "T01", "restore")
        self.assertIn("T01", visible())
        report = replays.lookup(self.root, "example-T01")
        digest = next(replays.preview_keys(report))
        url = "/api/testing/records/example-T01/previews/" + digest
        self.assertEqual(self.client.get(url).mimetype, "image/jpeg")
        self.assertEqual(self.client.get(url.replace(digest, "0"*64)).status_code, 404)
        self.change("replays", "example-T01")
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertIsNone(replays.lookup(self.root, "example-T01"))
        self.assertTrue(replays.lookup(self.root/"other", "example-T01"))
        self.change("replays", "example-T01", "restore")
        self.assertTrue(replays.lookup(self.root, "example-T01"))
