import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from image_store import fs
from web import initialize,account,create_app


class DiskVersions(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.store = Path(root.name)
        env = patch.dict(os.environ,IMAGE_LAB_ROOT=root.name, IMAGE_LAB_AUTH_DB=root.name+"/web.sqlite")
        env.start()
        self.addCleanup(env.stop)
        fs("init",4096)
        initialize()
        account("manager","pass","admin")
        account("other","pass","user")
        self.app = create_app()
        self.vault = self.app.extensions["disk_vault"]
        self.headers = {"X-Image-Lab":"1"}
        self.client = self.login("manager")
        jobs = patch("cluster_driver.jobs",return_value=[])
        self.jobs = jobs.start()
        self.addCleanup(jobs.stop)

    def login(self,name):
        client = self.app.test_client()
        self.assertEqual(client.post("/api/login",json=dict(name=name,password="pass"),headers=self.headers).status_code,200)
        return client

    def post(self,action,key="now"):
        return self.client.post("/api/vault/"+action+"/"+key,headers=self.headers,json={})

    def test_restore_and_guard(self):
        other = self.login("other")
        self.assertIn(other.get("/api/vault").status_code,(403,404))
        self.assertIn(other.post("/api/vault/save/now",headers=self.headers).status_code,(403,404))
        fs("put","/proof",data=b"original")
        self.assertEqual(self.post("save").status_code,200)
        key = self.client.get("/api/vault").json["rows"][0]["id"]
        fs("put","/proof",data=b"second")
        self.jobs.return_value=[dict(name="Image abc",state="RUN")]
        self.assertEqual(self.post("restore",key).status_code,409)
        self.jobs.return_value=[]
        self.assertEqual(self.post("verify",key).status_code,200)
        self.assertEqual(self.post("browse",key).status_code,200)
        self.assertEqual(self.vault.mounted["nodes"][0]["name"],"proof")
        self.assertEqual(self.post("restore",key).status_code,200)
        self.assertEqual(fs("read","/proof"),b"original")
        self.assertEqual(self.vault.rows()[0]["kind"],"safety")
        fs("mkdir","/"+"a"*32)
        self.assertEqual(self.post("restore",key).json["error"],"backup_mismatch")
        (self.vault.area/key/"disk.img").write_bytes(b"broken")
        self.assertEqual(self.post("verify",key).json["error"],"backup_corrupt")
        self.assertEqual(self.post("restore",key).json["error"],"backup_corrupt")
        self.assertFalse(self.vault.rows()[-1]["valid"])
        self.assertEqual(fs("read","/proof"),b"original")
        (self.vault.area/key/"storage-metrics.tsv").touch()
        self.assertEqual(self.post("remove",key).status_code,200)

    def test_mount_and_rotation(self):
        volume = self.store/"volumes"/"disk2"
        volume.mkdir(parents=True)
        fs("init",256,root=volume)
        fs("mkdir","/sample",root=volume)
        (volume/"storage-metrics.tsv").unlink(missing_ok=True)
        with patch.dict(os.environ,IMAGE_LAB_STORAGE_METRICS="1"):
            self.assertEqual(self.post("mount","disk2").status_code,200)
        self.assertFalse((volume/"storage-metrics.tsv").exists())
        mounted = self.vault.status()["mounted"]
        self.assertEqual(mounted["nodes"][0]["name"], "sample")
        self.assertEqual(mounted["disk"]["used_inodes"], 2)
        self.assertEqual(mounted["disk"]["blocks"], 256)
        self.assertEqual(mounted["free"], mounted["disk"]["free"] * mounted["block_size"])
        self.assertEqual(mounted["job_count"], 0)
        self.assertEqual(self.post("unmount").status_code,200)
        self.assertIsNone(self.vault.mounted)
        with patch.dict(os.environ,TILEFLOW_MANAGED="1"):
            self.assertTrue(self.vault.due())
            for i in range(4):
                self.vault.save("auto")
            self.assertFalse(self.vault.due())
            self.assertEqual(len(self.vault.rows()),3)
            self.assertEqual(self.post("disable").status_code,200)
            self.assertFalse(self.vault.enabled())
