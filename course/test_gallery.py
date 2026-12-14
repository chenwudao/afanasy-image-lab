"""Library records use native storage, survive reopening and respect session ownership."""
import os
from io import BytesIO
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from web import initialize, account, create_app
from image_store import fs
from storage_view import snapshot


class Gallery(unittest.TestCase):
    headers = {"X-Image-Lab":"1"}

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        env = patch.dict(os.environ,IMAGE_LAB_ROOT=folder.name,
                         IMAGE_LAB_AUTH_DB=folder.name+"/web.sqlite")
        env.start()
        self.addCleanup(env.stop)
        fs("init", 4096)
        initialize()
        self.app = create_app()
        for name in ("alice","bob"):
            account(name,"pass","user")
        self.photo = (Path(__file__).parents[1]/"dataset/kodim01.png").read_bytes()

    def client(self,name):
        client = self.app.test_client()
        self.assertEqual(client.post("/api/login",json=dict(name=name,password="pass"),
                                     headers=self.headers).status_code,200)
        return client

    def test_library(self):
        a,b = self.client("alice"),self.client("bob")
        def save(data):
            return a.post("/api/gallery",data={"image":(BytesIO(data),"测试.png")},headers=self.headers)
        self.assertEqual(save(b"not an image").status_code,400)
        before = int(fs("free"))
        key = save(self.photo).json["id"]
        path = "/api/gallery/"+key
        self.assertEqual(save(self.photo).json["id"],key)
        self.assertEqual(len(a.get("/api/gallery").json["items"]),1)
        self.assertEqual(before-int(fs("free")),snapshot("",True)["disk"]["library"])
        self.assertEqual(b.get(path).status_code,404)
        self.assertEqual(b.post("/api/jobs",data={"library_id":key},headers=self.headers).status_code,404)
        self.assertEqual(b.post(path+"/remove",json={},headers=self.headers).status_code,404)
        self.app = create_app()
        a = self.client("alice")
        self.assertEqual(a.get(path).data,self.photo)
        self.assertEqual(a.post(path+"/remove",json={},headers=self.headers).status_code,200)
        self.assertEqual(int(fs("free")),before)
        fs("verify")

    def test_public_changes_and_restart(self):
        from gallery import seed
        account("manager","pass","admin")
        admin,a=self.client("manager"),self.client("alice")
        def upload(c):
            return c.post("/api/gallery/public",headers=self.headers,
                          data={"image":(BytesIO(self.photo),"case-abc.png")})
        self.assertEqual(upload(a).status_code,403)
        key=upload(admin).json["id"]
        self.assertEqual(upload(admin).json["id"],key)
        item,=a.get("/api/gallery").json["items"]
        self.assertEqual((item["name"],item["private"]),("case-abc.png",False))
        self.assertEqual(a.get("/api/gallery/"+key).data,self.photo)
        root,=admin.get("/api/storage").json["roots"]
        self.assertEqual(root["children"][0]["gallery_id"],key)
        path="/api/gallery/"+key+"/remove"
        self.assertEqual(a.post(path,headers=self.headers).status_code,403)
        self.assertEqual(admin.post(path,headers=self.headers).status_code,200)
        seed()
        self.assertEqual(a.get("/api/gallery").json["items"],[])
        fs("verify")

    def test_public_datasets(self):
        from dataset_catalog import datasets
        account("manager","pass","admin")
        admin=self.client("manager")
        fs("mkdir","/gallery-public")
        catalog=datasets()
        photo=catalog["Kodak24-v1"][0]
        names=[photo,catalog["Natural120-v1"][24],catalog["SIPI70-v1"][0],"a"*16+"-"+photo]
        for name in names:
            fs("put","/gallery-public/"+name,data=self.photo)
        before=fs("inventory")
        gallery=admin.get("/api/gallery").json
        self.assertEqual(gallery["datasets"],{"Natural120-v1":120,"Kodak24-v1":24,"SIPI70-v1":70,"单图并行大图":2})
        items={i["id"]:i["datasets"] for i in gallery["items"]}
        root,=admin.get("/api/storage").json["roots"]
        self.assertEqual(len(root["children"]),4)
        by_name={child["name"]:child["datasets"] for child in root["children"]}
        self.assertEqual([by_name[n] for n in names],[
            {"Natural120-v1":1,"Kodak24-v1":1},{"Natural120-v1":25},{"SIPI70-v1":1},{}])
        for child in root["children"]:
            self.assertEqual(items[child["gallery_id"]],child["datasets"])
        self.assertEqual(fs("inventory"),before)

    def test_parallel_gallery_is_identified_by_stored_entry(self):
        from dataset_catalog import PARALLEL, PARALLEL_FILES, ROOT
        from gallery import read
        fs("mkdir","/gallery-public")
        for name in PARALLEL_FILES:
            fs("put","/gallery-public/"+name,data=(ROOT/name).read_bytes())
        fs("put","/gallery-public/"+"b"*16+"-"+PARALLEL_FILES[0],data=self.photo)
        rows=self.client("alice").get("/api/gallery").json["items"]
        self.assertEqual(len(rows),3)
        self.assertEqual(sum(read("alice",row["id"])[2] for row in rows),2)
        self.assertEqual(sorted(row["datasets"][PARALLEL] for row in rows if row["datasets"]),[1,2])

    def test_album_folders(self):
        account("manager","pass","admin")
        admin,a,b=self.client("manager"),self.client("alice"),self.client("bob")
        def create(c,name,q=""):
            return c.post("/api/gallery/folders"+q,data={"name":name},headers=self.headers)
        self.assertEqual(create(a,"../bad").status_code,400)
        self.assertEqual(create(a,"demo","?public=1").status_code,403)
        self.assertEqual(create(admin,"Natural120-v1","?public=1").status_code,409)
        for client,q,endpoint in [(admin,"?public=1","public"),(a,"","")]:
            folder=create(client,"相册",q).json["id"]
            self.assertEqual(create(client,"相册",q).status_code,409)
            remove="/api/gallery/folders/"+folder+"/remove"+q
            self.assertIn(b.post(remove,headers=self.headers).status_code,(403,404))
            def upload(c):
                return c.post("/api/gallery"+("/public" if endpoint else "")+"?folder="+folder,
                    data={"image":(BytesIO(self.photo),"kodim01.png")},headers=self.headers)
            self.assertIn(upload(b).status_code,(403,404))
            item=upload(client).json["id"]
            data=a.get("/api/gallery").json
            self.assertEqual(data["folders"][0]["id"],folder)
            self.assertEqual(data["items"][0]["folder"],folder)
            self.assertEqual(data["items"][0]["datasets"],{})
            self.assertEqual(a.get("/api/gallery/"+item).data,self.photo)
            view=admin.get("/api/storage").json
            self.assertEqual(view["disk"]["library"],data["items"][0]["blocks"])
            self.assertIn(item,[p["gallery_id"] for r in view["roots"] for d in r.get("children",[])
                                  for p in d.get("children",[])])
            self.assertEqual(client.post(remove,headers=self.headers).status_code,409)
            self.assertEqual(client.post("/api/gallery/"+item+"/remove",headers=self.headers).status_code,200)
            self.assertEqual(client.post(remove,headers=self.headers).status_code,200)
            self.assertEqual(upload(client).status_code,404)
        fs("verify")

    def test_shared(self):
        fs("mkdir","/gallery-public")
        fs("put","/gallery-public/kodim01.png",data=self.photo)
        a = self.client("alice")
        key = a.get("/api/gallery").json["items"][0]["id"]
        path = "/api/gallery/"+key
        self.assertEqual(a.get(path).data,self.photo)
        self.assertEqual(a.post(path+"/remove",json={},headers=self.headers).status_code,403)
