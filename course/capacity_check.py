"""Check approval, rejection, retry and result preservation on a disposable 8 MiB demo."""
import sys
import time
import cv2
import numpy as np
import requests

def check(base):
    def client(name):
        s=requests.Session()
        s.trust_env=False
        s.headers.update({"X-Image-Lab":"1"})
        s.post(base+"login",json={"name":name,"password":"123456"},timeout=10).raise_for_status()
        return s
    with client("manager1") as admin,client("user1") as alice:
        assert admin.get(base+"storage").json()["disk"]["blocks"]==2048
        assert not admin.get(base+"jobs").json()
        def upload(side):
            from photo_set import photo
            image=photo(0,side,side)
            return alice.post(base+"jobs",files={"image":("a.png",cv2.imencode(".png",image)[1].tobytes())},
                              headers={"Idempotency-Key":"side"+str(side)},timeout=30)
        def result(key):
            for _ in range(180):
                r=alice.get(base+"jobs/"+key+"/download",timeout=10)
                if r.ok:return r.content
                time.sleep(.3)
            raise TimeoutError(key)
        first=upload(96).json()["key"]
        data=result(first)
        assert upload(1024).status_code==507
        state=admin.get(base+"capacity").json()
        assert state["current"]==8 and state["allowed"]
        assert alice.post(base+"capacity",json={"action":"approve","target":state["target"]}).status_code==403
        admin.post(base+"capacity",json={"action":"decline"}).raise_for_status()
        assert admin.get(base+"capacity").json() is None
        assert upload(1024).status_code==507
        assert len(alice.get(base+"jobs").json())==1
        admin.post(base+"capacity",json={"action":"approve","target":state["target"]}).raise_for_status()
        for _ in range(90):
            time.sleep(.5)
            try:
                if admin.get(base+"storage",timeout=3).json()["disk"]["blocks"]==state["target"]*256:break
            except (requests.RequestException,ValueError):pass
        else:raise RuntimeError("capacity did not change")
        assert admin.get(base+"capacity").json() is None
        assert result(first)==data
        second=upload(1024)
        assert second.status_code==201,second.text
        assert result(second.json()["key"])
        assert upload(1024).json()["key"]==second.json()["key"]
        print("PASS 8 MiB to",state["target"],"MiB, admin-only approval, decline, retry, preserved PNG")

if __name__=="__main__":
    check("http://127.0.0.1:"+str(int(sys.argv[1]))+"/api/")
