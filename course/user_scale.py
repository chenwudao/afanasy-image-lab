"""Isolated authenticated bursts. An offered job and a completed image are counted separately."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from collections import Counter
import json
import math
import os
from pathlib import Path
import time

import cv2
from photo_set import photo
import numpy as np
import requests

from filter_benchmark import benchmark_cluster,cpu_seconds
from memory_acceptance import ports
import secrets
from control import read_events

SIZES=(1,2,4,8,16,32,64,128)

def login(url,name):
    client=requests.Session()
    client.trust_env=False
    client.headers["X-Image-Lab"]="1"
    data=dict(name=name,password=secrets.token_urlsafe(20),role="user")
    for endpoint in ("register","login"):
        client.post(url+endpoint,json=data,timeout=60).raise_for_status()
    return client


def run(workers,output,policies,sizes=SIZES,limit=32):
    os.environ["NO_PROXY"]=os.environ["no_proxy"]="localhost,127.0.0.1"
    args=ports()
    args.workers=workers
    args.active_jobs=limit
    args.cores=4
    flags=["--pipeline","fast","--compute","resident","--scheduler","adaptive"]
    if not limit:
        flags.extend(["--route","auto"])
    results=[]
    with ExitStack() as stack:
        root,admin,cg,mask,url,_=stack.enter_context(benchmark_cluster(
            args,"cpu",False,memory_limit="768M",launcher_args=flags,image_blocks=32768))
        with ThreadPoolExecutor(3) as pool:
            clients=list(pool.map(lambda i:login(url,"client"+str(i)),range(max(sizes))))
        for c in clients:
            stack.enter_context(c)
        images=[photo(i,128,96) for i in range(24)]
        payloads=[cv2.imencode(".png",img)[1].tobytes() for img in images]
        for n in sizes:
            for policy in policies:
                admin.post(url+"scheduler",json={"policy":policy},timeout=10).raise_for_status()
                def one(i):
                    s=clients[i]
                    image,payload=images[i%24],payloads[i%24]
                    time.sleep(max(0,start-time.monotonic()))
                    sent=time.monotonic()
                    urgent=n>=16 and i%8==n.bit_length()-4
                    try:
                        r=s.post(url+"jobs",files={"image":("sample.png",payload)},
                                 headers={"Idempotency-Key":f"{policy}-{n}-{i}"},
                                 data=dict(operation="invert",priority="high" if urgent else "normal"),timeout=60)
                        if r.status_code!=201:
                            return dict(user=i,status=r.status_code,reason=r.json().get("error") if 'application/json' in r.headers.get('Content-Type','') else "http")
                        key=r.json()["key"]
                        while time.monotonic()-sent<120:
                            events=read_events(key,root=root)[1]
                            if any(e["state"]=="committed" for e in events):
                                done=s.get(url+"jobs/"+key+"/download",timeout=30)
                                done.raise_for_status()
                                stop=time.monotonic()
                                np.testing.assert_array_equal(cv2.imdecode(np.frombuffer(done.content,np.uint8),1),255-image)
                                queued=min(e["time_ms"] for e in events if e["state"]=="queued")
                                first=min(e["time_ms"] for e in events if e["state"]=="dispatched")
                                return dict(user=i,status=201,urgent=urgent,wait_ms=first-queued,
                                            wall_ms=round((stop-sent)*1000,2),lag_ms=round((sent-start)*1000,2))
                            time.sleep(.08)
                        return dict(user=i,status=0,reason="timeout")
                    except requests.RequestException as err:
                        return dict(user=i,status=0,reason=type(err).__name__)
                cpu=cpu_seconds(cg)
                with ThreadPoolExecutor(n) as burst:
                    start=time.monotonic()+.3
                    rows=list(burst.map(one,range(n)))
                elapsed=time.monotonic()-start
                completed=[r for r in rows if r["status"]==201]
                times=sorted(r["wall_ms"] for r in completed)
                record=dict(workers=workers,users=n,policy=policy,offer=n,verified=len(times),cpu_mask=mask,limit=limit,
                    rejected_count=sum(r["status"] in (429,507) for r in rows),
                    failures=sum(r["status"] not in (201,429,507) for r in rows),
                    throughput=round(len(times)/elapsed,3), latency_p95=times[math.ceil(.95*len(times))-1] if times else None,
                    normal_max_ms=max((r["wait_ms"] for r in completed if not r["urgent"]),default=0),
                    cpu_s=round(cpu_seconds(cg)-cpu,3),memory=round(int((cg/"memory.peak").read_text())/2**20,2),
                    reasons=dict(Counter(r["reason"] for r in rows if "reason" in r)),rows=rows)
                if record["failures"]:
                    for line in (root/"image-web.log").read_text(errors="replace").splitlines():
                        if "Error:" in line:
                            print(line[:180],flush=True)
                print(workers,n,policy,record["verified"],record["reasons"],flush=True)
                results.append(record)
                output.write_text(json.dumps(results))
                for job in admin.get(url+"jobs?scope=regular",timeout=60).json():
                    client=clients[int(job["owner"][6:])]
                    for retry in range(100):
                        resp=client.post(url+"jobs/"+job["key"]+"/delete",timeout=45)
                        if resp.status_code!=409:
                            break
                        time.sleep(.1)
                    resp.raise_for_status()


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("output",type=Path)
    parser.add_argument("workers",type=int)
    parser.add_argument("--policies",nargs="+",default=["adaptive"])
    parser.add_argument("--users",nargs="+",type=int,choices=SIZES,default=SIZES)
    parser.add_argument("--limit",type=int,choices=(0,32,64),default=32,help="0 enables the automatic route and elastic admission")
    a=parser.parse_args()
    run(a.workers,a.output,a.policies,a.users,a.limit)
