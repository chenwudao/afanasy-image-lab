"""Real HTTP, isolated CPU groups. Measure latency, starvation exposure and post-drain resources."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import statistics
import time

import cv2
from photo_set import photo
import numpy as np
import requests

from cluster_driver import POLICIES
from control import read_events
from filter_benchmark import benchmark_cluster, cpu_seconds
from image_acceptance import serial_reference
from memory_acceptance import ports
from tile_layout import tile_count
from worker_scaling import login


def check(response):
    if not response.ok:
        raise RuntimeError((response.status_code, response.text[:160]))
    return response


def fixture(i, width, height, op, side):
    pixels = photo(i, width, height)
    payload = cv2.imencode(".png", pixels)[1].tobytes()
    return payload, serial_reference(pixels, op), op, tile_count(width, height, side)


def process(client, root, url, sample, origin, target, owner, high, delete, filename="input.png"):
    payload, expected, op, count = sample
    time.sleep(max(0, origin+target/1000-time.monotonic()))
    start = time.monotonic()
    response = client.post(url+"jobs", files={"image":(filename,payload)},
                           data=dict(operation=op, priority="high" if high else "normal"), timeout=45)
    if not response.ok:
        print((root/"image-web.log").read_text()[-2200:],flush=True)
        check(response)
    key = response.json()["key"]
    cursor, events = 0, []
    while True:
        cursor, delta = read_events(key, cursor, root=root)
        events.extend(delta)
        commits = [e for e in events if e["state"]=="committed"]
        if len(commits) >= count:
            break
        if time.monotonic()-start > 180:
            raise TimeoutError((key,count,len(commits)))
        time.sleep(.02)
    png = check(client.get(url+"jobs/"+key+"/download",timeout=30)).content
    end = time.monotonic()
    if Counter(e["tile"] for e in commits) != Counter(range(count)):
        raise ValueError("duplicate or missing commit")
    np.testing.assert_array_equal(cv2.imdecode(np.frombuffer(png,np.uint8),1),expected)
    first = min(e["time_ms"] for e in events if e["state"]=="queued")
    dispatch = [e for e in events if e["state"]=="dispatched"]
    retries = 0
    if delete:
        # A published PNG may precede the scheduler's terminal acknowledgement.
        while True:
            release = client.post(url+"jobs/"+key+"/delete",timeout=45)
            if release.status_code != 409 or retries >= 20:
                check(release)
                break
            retries += 1
            time.sleep(.1)
    return dict(user=owner, urgent=high, op=op, target_ms=target, sent_ms=round((start-origin)*1000),
                queued=first, dispatch=dispatch[0]["time_ms"], wait_ms=dispatch[0]["time_ms"]-first,
                wall_ms=round((end-start)*1000,2), done_ms=round((end-origin)*1000,2),
                pixels=expected.shape[0]*expected.shape[1], commits=count, cleanup_retries=retries,
                mixed=[e["dispatch_sequence"] for e in dispatch if e.get("decision",{}).get("both_ready")],
                last_dispatch=max(e["time_ms"] for e in dispatch),
                rules=dict(Counter(e["decision"]["rule"] for e in dispatch if "decision" in e)))


def quantile(values, q):
    return sorted(values)[math.ceil(q*len(values))-1]


def metrics(rows, threshold):
    normal = [r for r in rows if not r["urgent"]]
    high = [r for r in rows if r["urgent"]]
    grants = sorted((s, r["urgent"]) for r in rows for s in r["mixed"])
    streak = worst = previous = 0
    for sequence, urgent in grants:
        streak = (streak+1 if sequence == previous+1 else 1) if urgent else 0
        previous = sequence
        worst = max(worst, streak)
    waits = [r["wait_ms"] for r in normal]
    times = [r["wall_ms"] for r in rows]
    elapsed = (max(r["done_ms"] for r in rows)-min(r["sent_ms"] for r in rows))/1000
    cutoff = max((r["last_dispatch"] for r in high),default=0)
    exposed = [r for r in normal if r["queued"] < cutoff]
    return dict(verified=len(rows), normal_max_ms=max(waits), late=sum(w>=threshold for w in waits),
                ordinary=len(waits), urgent_median_ms=statistics.median(r["wait_ms"] for r in high) if high else None,
                exposed=len(exposed), after_high=sum(r["dispatch"]>cutoff for r in exposed),
                longest_mixed_streak=worst, mixed_grants=len(grants), wall_ms=round(elapsed*1000),
                latency_p95=quantile(times,.95), latency_p99=quantile(times,.99),
                throughput=round(len(rows)/elapsed,3), mpix=round(sum(r["pixels"] for r in rows)/elapsed/1e6,3),
                max_lag_ms=max(r["sent_ms"]-r["target_ms"] for r in rows))


def write(path, value):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(value,ensure_ascii=False,indent=1))
    tmp.replace(path)


def experiment(a):
    # Real localhost traffic must not depend on a desktop HTTP proxy.
    os.environ["no_proxy"] = os.environ["NO_PROXY"] = "localhost,127.0.0.1"
    args = ports()
    args.workers, args.cores, args.side = a.workers, a.cores, 128
    soak = a.seconds > 0
    flags = ["--scheduler",a.policy,"--aging-ms",str(a.threshold),"--pipeline","fast",
             "--compute","resident","--attempt-delay-ms",str(a.delay)]
    binary = hashlib.sha256(Path(shutil.which("afserver")).read_bytes()).hexdigest()
    samples = [fixture(i, 257, 193, op, args.side) for i,op in enumerate(("median","sobel","gaussian","invert"))]
    history = []
    with ExitStack() as stack:
        root, admin, cg, mask, url, unit = stack.enter_context(benchmark_cluster(
            args,"cpu",False,memory_limit="768M",storage_metrics=True,launcher_args=flags,image_blocks=32768))
        clients = [stack.enter_context(login(url,"client"+str(i))) for i in range(4 if soak else 16)]
        executor = stack.enter_context(ThreadPoolExecutor(40 if a.stream else len(clients)))
        start = time.monotonic()
        policy = a.policy
        while True:
            wave = len(history)
            if soak:
                mode = (a.policy,"weighted","aging","priority")[int((time.monotonic()-start)//60)%4]
                if mode!=policy:
                    check(admin.post(url+"scheduler",json={"policy":mode},timeout=5))
                    policy=mode
                work = [(i,0,i==wave%4 and wave%2==0,samples[(i+wave)%4]) for i in range(4)]
            elif a.stream:
                work = [(i,t,h,samples[(i%2) if h else (2+i%2)]) for i,t,h in stream_schedule()]
            else:
                work = [(i,t,h,samples[(i//4)%2 if h else 2+i//8]) for i,(t,h) in enumerate(schedule(a.delay))]
            def channel(i):
                if not a.stream:
                    return clients[i]
                # A user's uploads can overlap. Give each request its own connection.
                s = stack.enter_context(requests.Session())
                s.trust_env = False
                s.headers["X-Image-Lab"] = "1"
                s.cookies.update(clients[i].cookies)
                return s
            cpu = cpu_seconds(cg)
            origin = time.monotonic()+.05
            futures = [executor.submit(process,channel(i),root,url,sample,origin,t,i,h,soak) for i,t,h,sample in work]
            rows = [f.result() for f in futures]
            cpu = cpu_seconds(cg)-cpu
            if soak:
                if check(admin.get(url+"jobs?scope=regular",timeout=8)).json():
                    raise RuntimeError("jobs retained after cleanup")
                if check(admin.get(url+"queue",timeout=8)).json()["total"]:
                    raise RuntimeError("ready queue not drained")
            mem = check(admin.get(url+"memory",timeout=5)).json()
            report = dict(workers=a.workers,policy=policy,mask=mask,delay_ms=a.delay,threshold_ms=a.threshold,
                          server_sha256=binary, wave=wave, elapsed_s=round(time.monotonic()-start,2),
                          cpu_s=round(cpu,3),memory=round(int((cg/"memory.peak").read_text())/2**20,2),
                          group_mib=round(int((cg/"memory.current").read_text())/2**20,2),
                          open_fds=mem.get("open_fds"), pss_mib=round(mem.get("pss",0)/2**20,2),
                          **metrics(rows,a.threshold),rows=rows)
            history.append(report)
            write(a.output,history)
            print(policy, wave,report["elapsed_s"],report["normal_max_ms"],report["after_high"],flush=True)
            if not soak or report["elapsed_s"]>=a.seconds:
                break
            time.sleep(max(0,origin+8-time.monotonic()))


def schedule(delay):
    for wave in range(4):
        for slot in range(4):
            yield wave*(480 if delay else 100)+slot*15, slot!=1


def stream_schedule():
    # 10 urgent clients, four submissions each. Four other clients rotate ordinary jobs.
    for second in range(40):
        yield second%10, second*1000, True
        if second%4 == 0:
            yield 10+(second//4)%4, second*1000+120, False


if __name__=="__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("output",type=Path)
    p.add_argument("--workers",type=int,choices=(1,2,4,8),default=4)
    p.add_argument("--policy",choices=POLICIES,default="adaptive")
    p.add_argument("--threshold",type=int,default=1000)
    p.add_argument("--delay",type=int,default=0)
    p.add_argument("--cores",type=int,default=4)
    p.add_argument("--seconds",type=int,default=0)
    p.add_argument("--stream",action="store_true")
    a = p.parse_args()
    experiment(a)
