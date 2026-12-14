"""Exercise the real native volume through authenticated sessions on a temporary disk."""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from io import BytesIO
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from image_store import fs
from storage_view import private_folder, snapshot
from web import account, connect, create_app, initialize


class Files(unittest.TestCase):
    headers = {"X-Image-Lab": "1"}

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = patch.dict(os.environ, IMAGE_LAB_ROOT=tmp.name, IMAGE_LAB_AUTH_DB=tmp.name+"/web.sqlite",
                         IMAGE_LAB_USER_UPLOAD_BYTES="0")
        env.start()
        self.addCleanup(env.stop)
        fs("init", 4096)
        initialize()
        self.app = create_app()
        for name in ("alice", "bob"):
            account(name, "pass", "user")
        self.a = self.login("alice")

    def login(self, name):
        c = self.app.test_client()
        self.assertEqual(c.post("/api/login", json=dict(name=name, password="pass"),
                                headers=self.headers).status_code, 200)
        return c

    def add(self, name="测试.bin", data=b"a\x00b", client=None):
        return (client or self.a).post("/api/files", data={"file": (BytesIO(data), name)}, headers=self.headers)

    def test_lifecycle_and_ownership(self):
        before = snapshot("", True)["disk"]
        data = bytes(range(256))*24
        response = self.add(data=data)
        self.assertEqual(response.status_code, 201)
        key = response.json["id"]
        path = "/api/files/"+key
        self.assertEqual(self.add().status_code, 409)
        self.assertEqual(self.a.get("/api/storage").json["personal"],
                         [dict(id=key, name="测试.bin", size=len(data), blocks=2)])
        self.assertEqual(snapshot("", True)["disk"]["personal"], 2)
        b = self.login("bob")
        self.assertEqual(b.get("/api/storage").json["personal"], [])
        self.assertEqual(b.get(path+"/download").status_code, 404)
        for action in ("verify", "remove"):
            self.assertEqual(b.post(path+"/"+action, headers=self.headers).status_code, 404)
        self.app = create_app()
        a = self.login("alice")
        self.assertEqual(a.post(path+"/verify", headers=self.headers).json["sha256"], sha256(data).hexdigest())
        self.assertEqual(a.get(path+"/download").data, data)
        self.assertEqual(a.post(path+"/remove").status_code, 403)
        self.assertEqual(a.post(path+"/remove", headers=self.headers).status_code, 200)
        after = snapshot("", True)["disk"]
        for field in ("free", "used_inodes"):
            self.assertEqual(after[field], before[field])
        self.assertNotEqual(self.add().json["id"], key)
        self.assertEqual(a.post(path+"/remove", headers=self.headers).status_code, 404)
        fs("verify")

    def test_rejections(self):
        before = fs("inventory")
        for name in ("../manifest", "a\\b", ".", "图"*20, "file."):
            self.assertEqual(self.add(name).status_code, 400)
        self.assertEqual(self.add(data=b"").status_code, 413)
        with patch("personal_files.LIMIT", 2):
            self.assertEqual(self.add().status_code, 413)
        with patch("personal_files.reserved_blocks", return_value=4096):
            self.assertEqual(self.add().status_code, 507)
        with patch.dict(os.environ, IMAGE_LAB_USER_UPLOAD_BYTES="34"):
            self.app = create_app()
            self.assertEqual(self.add(client=self.login("alice")).status_code, 413)
        self.assertEqual(fs("inventory"), before)

    def test_admin_directories(self):
        import gallery
        account("manager","pass","admin")
        admin = self.login("manager")
        before = snapshot("",True)["disk"]
        for url in ("folders","files","gallery"):
            self.assertEqual(self.a.post("/api/"+url+"?owner=bob",headers=self.headers).status_code,403)
        self.assertEqual(self.a.get("/api/storage?owner=bob").status_code,403)
        self.assertEqual(admin.get("/api/storage?owner=unknown").status_code,404)
        def post(path, data=None):
            return admin.post("/api/"+path+"?owner=alice",data=data,headers=self.headers)
        folder = post("folders",{"name":"文档"}).json["id"]
        r = admin.post("/api/files?owner=alice&folder="+folder,
                       data={"file":(BytesIO(b"hello"),"a.txt")},headers=self.headers)
        key = r.json["id"]
        self.assertEqual(gallery.usage("alice"),37)
        self.assertEqual(self.a.get("/api/files/"+key+"/download").data,b"hello")
        self.assertEqual(admin.get("/api/files/"+key+"/download?owner=alice").status_code,403)
        self.assertEqual(post("folders/"+folder+"/remove").status_code,409)
        self.assertEqual(post("files/"+key+"/remove").status_code,200)
        self.assertEqual(post("folders/"+folder+"/remove").status_code,200)
        after = snapshot("",True)["disk"]
        self.assertEqual((before["free"],before["used_inodes"]),(after["free"],after["used_inodes"]))
        fs("verify")

    def test_admin_inventory(self):
        account("manager","pass","admin")
        admin = self.login("manager")
        fs("mkdir","/gallery-public")
        fs("put","/gallery-public/demo.jpg",data=b"x"*5000)
        fs("mkdir","/other")
        fs("put","/other/info",data=b"meta")
        photo = (Path(__file__).parents[1]/"dataset/kodim01.png").read_bytes()
        key = admin.post("/api/gallery?owner=alice",data={"image":(BytesIO(photo),"a.png")},
                         headers=self.headers).json["id"]
        self.add()
        volume = admin.get("/api/storage").json
        self.assertEqual(self.a.get("/api/storage").json["roots"],[])
        disk = volume["disk"]
        self.assertIn("bob",volume["accounts"])
        self.assertEqual(len(volume["roots"]),4)
        blocks = set()
        for root in volume["roots"]:
            for item in root["children"]:
                url = f'/api/storage/inode/{item["inode"]}?generation={disk["generation"]}'
                self.assertEqual(self.a.get(url).status_code,403)
                chain = admin.get(url).json["chain"]
                self.assertEqual(len(chain),item["blocks"])
                self.assertFalse(blocks.intersection(chain))
                blocks.update(chain)
        self.assertEqual(len(blocks)+disk["free"]+disk["system"],disk["blocks"])
        self.assertEqual(len(blocks),disk["library"]+disk["personal"]+1)
        self.assertEqual(admin.post("/api/gallery/"+key+"/remove?owner=alice",headers=self.headers).status_code,200)
        self.assertEqual(admin.get(url).status_code,409)
        fs("verify")

    def test_new_upload_pinned_once(self):
        photo=(Path(__file__).parents[1]/"dataset/kodim01.png").read_bytes()
        def submit():
            return self.a.post("/api/jobs",data={"image":(BytesIO(photo),"test.png"),
                                               "request_id":"retry"},headers=self.headers)
        def register(*args,job_key,**kwargs):
            fs("mkdir","/"+job_key)
            fs("put","/"+job_key+"/manifest",data=b'1 1 1 gray normal\n{"owner":"alice","filename":"test.png"}')
            return 12,Path(job_key)
        with patch("web.driver.jobs",return_value=[]), patch("web.submit_encoded",side_effect=register) as register_job:
            response=submit()
            self.assertEqual(response.status_code,201)
            key=response.json["key"]
            with patch("web.driver.jobs",return_value=[dict(id=12,name="Image "+key,state="RDY")]):
                self.assertTrue(self.a.get("/api/jobs").json[0]["in_workbench"])
                self.assertEqual(self.a.post("/api/jobs/"+key+"/unpin",headers=self.headers).status_code,200)
                self.assertEqual(submit().json["key"],key)
                self.assertFalse(self.a.get("/api/jobs").json[0]["in_workbench"])
            register_job.assert_called_once()

    def test_workbench_membership(self):
        account("manager","pass","admin")
        admin,bob=self.login("manager"),self.login("bob")
        key="3"*32
        fs("mkdir","/"+key)
        fs("put","/"+key+"/manifest",data=b'1 1 1 gray normal\n{"owner":"alice","filename":"a.png"}')
        job=dict(id=3,name="Image "+key,state="RUN")
        def change(client,action):
            return client.post("/api/jobs/"+key+"/"+action,headers=self.headers)
        def pinned(client):
            entry,=client.get("/api/jobs?scope=regular").json
            return entry["in_workbench"]
        before=fs("inventory")
        with patch("web.driver.jobs",return_value=[job]),patch("web.driver.control") as control:
            self.assertFalse(pinned(self.a))
            self.assertIn(change(bob,"pin").status_code,(403,404))
            for _ in range(2):
                self.assertTrue(change(self.a,"pin").json["in_workbench"])
            self.assertFalse(pinned(admin))
            self.assertTrue(change(admin,"pin").json["in_workbench"])
            self.assertTrue(pinned(self.login("alice")))
            self.assertFalse(change(self.a,"unpin").json["in_workbench"])
            self.assertFalse(pinned(self.a))
            job["state"]="DON"
            self.assertFalse(pinned(self.a))
            self.assertTrue(pinned(admin))
            control.assert_not_called()
        self.assertEqual(before,fs("inventory"))
        fs("put","/"+key+"/result.png",data=b"complete")
        with patch("web.driver.jobs",side_effect=[[job],[]]),patch("web.driver.control"):
            self.assertEqual(change(self.a,"delete").status_code,200)
        with connect() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM workbench_jobs").fetchone()[0],0)
        fs("verify")

    def test_demo_job_rename_and_delete(self):
        account("manager","pass","admin")
        admin,bob=self.login("manager"),self.login("bob")
        key="2"*32
        fs("mkdir","/"+key)
        fs("put","/"+key+"/manifest",data='1 1 1 gray normal\n{"owner":"alice","filename":"体验 · a.png"}'.encode())
        fs("put","/"+key+"/result.png",data=b"complete")
        url="/api/jobs/"+key
        def rename(client,name):
            return client.post(url+"/rename",json={"name":name},headers=self.headers)
        job=dict(id=1,name="Image "+key,state="RUN")
        with patch("web.driver.jobs",return_value=[job]):
            self.assertEqual(rename(self.a,"new").status_code,409)
            job["state"]="DON"
            self.assertIn(rename(bob,"oops").status_code,(403,404))
            self.assertEqual(rename(self.a,"../bad").status_code,400)
            self.assertEqual(rename(self.a,"新记录").status_code,200)
            self.assertEqual(self.a.get(url).json["filename"],"新记录")
            self.assertEqual(rename(admin,"复核").status_code,200)
            self.assertEqual(self.a.get("/api/jobs").json[0]["filename"],"复核")
            self.assertEqual(fs("read","/"+key+"/result.png"),b"complete")
        with patch("web.driver.jobs",side_effect=[[job],[]]),patch("web.driver.control"):
            self.assertEqual(self.a.post(url+"/delete",headers=self.headers).status_code,200)
        self.assertNotIn(key,fs("list","/").decode())
        fs("verify")

    def test_admin_cleanup_requires_completed_job(self):
        account("manager","pass","admin")
        admin = self.login("manager")
        key = "1"*32
        fs("mkdir","/"+key)
        fs("put","/"+key+"/manifest",data=b'1 1 1 gray normal\n{"owner":"alice","filename":"a.png"}')
        url = "/api/jobs/"+key+"/delete"
        job = dict(id=1,name="Image "+key,state="RUN")
        with patch("web.driver.jobs",return_value=[job]),patch("web.driver.control") as control:
            self.assertEqual(admin.post(url,headers=self.headers).status_code,409)
            control.assert_not_called()
        self.assertIn(key,fs("list","/").decode())
        job["state"]="DON"
        fs("put","/"+key+"/result.png",data=b"complete")
        with patch("web.driver.jobs",side_effect=[[job],[]]),patch("web.driver.control") as control:
            self.assertEqual(admin.post(url,headers=self.headers).status_code,200)
            control.assert_called_once_with(1,"delete")
        self.assertNotIn(key,fs("list","/").decode())
        fs("verify")

    def test_corruption(self):
        key = self.add().json["id"]
        path = "/api/files/"+key
        raw = "/"+private_folder("alice")+"/"+key+"-测试.bin"
        fs("put", raw, data=b"x"*35)
        for action in ("verify", "remove"):
            self.assertEqual(self.a.post(path+"/"+action, headers=self.headers).status_code, 409)
        self.assertEqual(self.a.get(path+"/download").status_code, 409)
        self.assertEqual(fs("read",raw), b"x"*35)
        block = int(fs("allocation", raw).split()[3])
        with (Path(os.environ["IMAGE_LAB_ROOT"])/"disk.img").open("r+b") as disk:
            disk.seek(block*4096+8)
            disk.write(b"!")
        self.assertEqual(self.a.post(path+"/verify", headers=self.headers).status_code, 503)

    def test_concurrent_and_native_guards(self):
        job = "/"+"a"*32
        fs("mkdir", job)
        fs("put", job+"/source.rgb", data=b"live")
        with self.assertRaises(subprocess.CalledProcessError):
            fs("file-remove", job, "source.rgb")
        with self.assertRaises(subprocess.CalledProcessError):
            fs("file-create", "/"+private_folder("alice"), "0"*16+"-x", 35, 0, 1024, data=b"x"*35)
        self.assertEqual(fs("list","/").decode().splitlines(), [job[1:]])
        clients = [self.a, self.login("alice")]
        with ThreadPoolExecutor(2) as pool:
            responses = list(pool.map(lambda c: self.add(client=c), clients))
        self.assertEqual(sorted(r.status_code for r in responses), [201,409])
        self.assertEqual(fs("read",job+"/source.rgb"), b"live")
        fs("verify")
