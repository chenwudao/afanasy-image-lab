"""Create real, verified histories in an empty demo only, using the public API."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import time

import requests

from photo_set import expanded


def populate(url):
    config=requests.get(url+"setup",timeout=10).json().get("demo")
    if not config:
        raise ValueError("A demo instance is required")
    accounts=["manager"+str(i+1) for i in range(config["managers"])]
    accounts+=["user"+str(i+1) for i in range(config["users"])]

    def submit(item):
        i,name=item
        with requests.Session() as c:
            c.trust_env=False
            c.headers["X-Image-Lab"]="1"
            login=c.post(url+"login",json={"name":name,"password":"123456"},timeout=30)
            if not login.ok:
                return name,"skipped (password changed or retired)"
            try:
                r=c.get(url+"jobs?scope=regular",timeout=30)
                r.raise_for_status()
                if any(j.get("owner")==name for j in r.json()):
                    return name,"already has history"
                for batch in range(2):
                    index=(i+batch*24)%120
                    filename,data=expanded(index)
                    filename=filename.split("/")[-1]
                    response=c.post(url+"jobs",timeout=60,headers={"Idempotency-Key":f"experience-{index}"},
                        data={"operation":("gaussian","sobel","median","invert","gray")[(i+batch)%5],
                              "priority":"high" if i%3==0 and batch else "normal"},
                        files={"image":("体验 · "+filename,data,"image/png")})
                    response.raise_for_status()
                    job=url+"jobs/"+response.json()["key"]
                    for _ in range(300):
                        if c.get(job,timeout=20).json()["complete"]:
                            break
                        time.sleep(.25)
                    else:
                        raise TimeoutError(name)
                    if not c.post(job+"/verify",timeout=30).json()["verified"]:
                        raise ValueError(name)
                return name,"verified"
            finally:
                c.post(url+"logout",timeout=10)
    with ThreadPoolExecutor(3) as pool:
        for result in pool.map(submit,enumerate(accounts)):
            print(*result,flush=True)


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--port",type=int,default=8080)
    populate(f"http://127.0.0.1:{parser.parse_args().port}/api/")
