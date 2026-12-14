from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import os
import tempfile
import unittest
from unittest.mock import patch

import urgent_quota
import queue_share
from web import account, connect, initialize, create_app


class UrgentAdmissionTest(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        env=patch.dict(os.environ,IMAGE_LAB_ROOT=folder.name,IMAGE_LAB_AUTH_DB=folder.name+"/web.sqlite")
        env.start()
        self.addCleanup(env.stop)
        initialize()

    def reserve(self,i,owner="alice"):
        key=str(i)
        with closing(connect()) as db,db:
            db.execute("BEGIN IMMEDIATE")
            if not urgent_quota.reserve(db,[],owner,key,4):
                return False
            db.execute("INSERT INTO upload_budget VALUES(?,?,?)",(key,owner,10))
            db.execute("INSERT INTO submissions VALUES(?,?,?,?,?,NULL)",(owner,key,"test",key,64))
            return True

    def test_concurrent_pending(self):
        with ThreadPoolExecutor(max_workers=8) as pool:
            self.assertEqual(sum(pool.map(self.reserve,range(16))),4)
        self.assertTrue(self.reserve(17,"bob"))
        with closing(connect()) as db,db:
            self.assertEqual(urgent_quota.usage(db,[]),{"alice":4,"bob":1})
            db.execute("DELETE FROM upload_budget WHERE owner='alice'")
            self.assertEqual(urgent_quota.usage(db,[]),{"bob":1})

    def test_borrow_return_expiry_and_elastic_ceiling(self):
        with closing(connect()) as db,db:
            db.execute("INSERT INTO queue_share VALUES(1,50)")
            for high in (True,False):
                db.execute("DELETE FROM queue_demand")
                jobs=[dict(name="Image "+str(i),state="RUN",priority=100 if high else 50) for i in range(4)]
                def offer(count, urgent, name, now,limit=4):
                    native=jobs[:count]
                    return queue_share.admit(db,native,queue_share.active_keys(db,native),limit,name,urgent,now)
                self.assertIsNone(offer(3,high,"a",10))
                self.assertEqual(offer(4,not high,"b",11),"queue_full")
                self.assertEqual(offer(4,not high,"b",12),"queue_full")
                self.assertEqual(offer(3,high,"a",13,8),"class_reserved")
                self.assertIsNone(offer(2,high,"a",14))  # one borrower can still use the other free slot
                self.assertIsNone(offer(3,not high,"b",15))
                self.assertEqual(offer(4,not high,"b",17),"queue_full")
                self.assertIsNone(offer(3,high,"a",27))

    def test_fixed_and_automatic_shares(self):
        with closing(connect()) as db,db:
            def read(n):
                native=[dict(name="Image "+str(i),priority=100 if i<n else 50) for i in range(8)]
                return queue_share.snapshot(db,native,queue_share.active_keys(db,native),8)
            self.assertEqual([read(n)["percent"] for n in (0,4,8)],[25,50,75])
            db.execute("INSERT INTO queue_share VALUES(1,75)")
            self.assertEqual(read(0)["targets"],[2,6])

    @patch("cluster_driver.request")
    def test_admin_worker_drain(self, request):
        request.return_value = {"renders":[dict(name=f"image-render-{i}",state="ONL") for i in range(2)]}
        app = create_app()
        headers = {"X-Image-Lab":"1"}
        for role in ("user","admin"):
            account(role+"123","pass",role)
            client = app.test_client()
            self.assertEqual(client.post("/api/login",headers=headers,
                json={"name":role+"123","password":"pass"}).status_code,200)
            def hold(i,value):
                return client.post(f"/api/workers/{i}/hold",headers=headers,json={"hold":value})
            if role == "user":
                self.assertEqual(hold(0,True).status_code,403)
                continue
            from pathlib import Path
            (Path(os.environ["IMAGE_LAB_ROOT"])/"active-slots").write_text("1")
            self.assertEqual(hold(0,1).status_code,400)
            self.assertEqual(hold(0,True).status_code,200)
            self.assertEqual(hold(1,True).status_code,409)
            self.assertEqual([w["state"] for w in client.get("/api/workers").json],["paused","idle"])
            self.assertEqual(hold(0,False).status_code,200)

    def test_states_and_legacy(self):
        self.reserve(1)
        with closing(connect()) as db,db:
            db.execute("UPDATE submissions SET native_id=1")
            for state,count in (("RDY",1),("RUN",1),("DON",0),("ERR",0),("OFF",0)):
                jobs=[dict(name="Image 1",state=state)]
                self.assertEqual(urgent_quota.usage(db,jobs)["alice"],count)
            db.execute("INSERT INTO paused_jobs VALUES('1')")
            self.assertEqual(urgent_quota.usage(db,jobs)["alice"],1)
            db.execute("DELETE FROM urgent_jobs")
            jobs[0]["priority"]=100
            self.assertEqual(urgent_quota.usage(db,jobs)["alice"],1)

    @patch("urgent_quota.driver.jobs",return_value=[])
    def test_approval_isolation_and_persistence(self,_):
        account("alice","pass","user")
        account("manager","pass","admin")
        app=create_app()
        a,m=app.test_client(),app.test_client()
        def post(c,endpoint,**body):
            return c.post("/api/"+endpoint,headers={"X-Image-Lab":"1"},json=body)
        for client,name in ((a,"alice"),(m,"manager")):
            self.assertEqual(post(client,"login",name=name,password="pass").status_code,200)
        def manage(**args):
            return post(m,"urgent/manage",**args)
        self.assertEqual(post(a,"urgent/manage",action="default",limit=6).status_code,403)
        self.assertEqual(post(a,"urgent/manage",action="share",percent=50).status_code,403)
        for invalid in (-1,0,100,True,"50"):
            self.assertEqual(manage(action="share",percent=invalid).status_code,400)
        self.assertEqual(manage(action="share",percent=65).status_code,200)
        self.assertEqual(m.get("/api/urgent/manage").json["share"]["percent"],65)
        self.assertEqual(manage(action="share",percent=None).status_code,200)
        self.assertEqual(a.get("/api/urgent/manage").status_code,403)
        self.assertEqual(manage(action="default",limit=-1).status_code,400)
        self.assertEqual(manage(action="default",limit=1).status_code,200)
        self.assertEqual(a.get("/api/urgent").json["limit"],1)
        first=post(a,"urgent/apply",requested=3).json["id"]
        self.assertEqual(post(a,"urgent/apply",requested=4).status_code,409)
        self.assertEqual(manage(action="reject",id=first).status_code,200)
        self.assertEqual(a.get("/api/urgent").json["application"]["state"],"rejected")
        second=post(a,"urgent/apply",requested=3).json["id"]
        self.assertEqual(manage(action="approve",id=second).status_code,200)
        self.assertEqual(manage(action="approve",id=second).status_code,409)
        initialize()
        self.assertEqual(a.get("/api/urgent").json["limit"],3)
        self.assertEqual(m.get("/api/urgent").json["limit"],1)
        self.assertEqual(manage(action="set",owner="alice",limit=0).status_code,200)
        self.assertEqual(a.get("/api/urgent").json["limit"],0)
        self.assertEqual(manage(action="inherit",owner="alice").status_code,200)
        self.assertEqual(a.get("/api/urgent").json["limit"],1)
