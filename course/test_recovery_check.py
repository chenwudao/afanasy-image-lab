"""Recovered output is checked on first access, independent of the browser."""
from io import BytesIO
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image
from image_store import fs
from web import account, create_app, initialize
from output_check import compare


class RecoveryCheck(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = patch.dict(os.environ, IMAGE_LAB_ROOT=tmp.name, IMAGE_LAB_AUTH_DB=tmp.name+"/web.sqlite")
        env.start()
        self.addCleanup(env.stop)
        fs("init", 4096)
        initialize()
        self.client = create_app().test_client()
        account("alice", "pass", "user")
        self.client.post("/api/login", json=dict(name="alice",password="pass"), headers={"X-Image-Lab":"1"})
        key = "a"*32
        self.url = "/api/jobs/"+key
        self.folder = "/"+key
        fs("mkdir", self.folder)
        fs("put", self.folder+"/manifest", data=b'1 1 1 invert normal\n{"owner":"alice","filename":"a.png"}')
        for file, color in (("original.png","black"), ("result.png","white")):
            data = BytesIO()
            Image.new("RGB",(1,1),color).save(data,format="PNG")
            fs("put", self.folder+"/"+file, data=data.getvalue())
        self.log = Path(tmp.name)/key/"events.tsv"
        self.log.parent.mkdir()
        self.log.write_text("1\t0\t1\tstarted\t99\t0\n")

    def test_normal_skips_and_retry_checks_once(self):
        with patch("output_check.compare",wraps=compare) as check:
            self.assertIsNone(self.client.get(self.url).json["recovery_check"])
            self.assertEqual(self.client.get(self.url+"/download").status_code,200)
            check.assert_not_called()
            self.log.write_text("2\t0\t1\trequeued\t0\t0\n")
            self.assertEqual(self.client.get(self.url).json["recovery_check"],"passed")
            self.assertEqual(self.client.get(self.url+"/download").status_code,200)
            check.assert_called_once()

    def test_bad_image_blocked_even_without_opening_job(self):
        self.log.write_text("2\t0\t1\trecovered\t0\t0\n")
        fs("put", self.folder+"/result.png", data=fs("read",self.folder+"/original.png"))
        self.assertEqual(self.client.get(self.url+"/download").status_code,503)
        self.assertEqual(self.client.get(self.url).json["recovery_check"],"failed")

    def test_low_memory_retries(self):
        self.log.write_text("2\t0\t2\tstarted\t100\t0\n")
        with patch("output_check.compare",side_effect=MemoryError):
            self.assertEqual(self.client.get(self.url).json["recovery_check"],"deferred")
            self.assertEqual(self.client.get(self.url+"/download").status_code,429)
        self.assertEqual(self.client.get(self.url).json["recovery_check"],"passed")
