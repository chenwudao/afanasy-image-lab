"""Repeatable Natural120 experiments. No existing user volume is used."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import io
import json
import os
from pathlib import Path
import time

from photo_set import expanded, expanded_manifest, ROOT
from preset_archive import write_record


def validate_corpus():
    current = expanded_manifest()
    if current != json.loads((ROOT/"natural120.json").read_bytes()):
        raise RuntimeError("样图或校验清单已变化")
    return current


def shares(runtime, output):
    from preset_checks import session_clients, start, until, shutdown, publish, sample, require
    from web import create_app
    from control import read_events
    report = []
    validate_corpus()
    for percent, high in ((50,True),(50,False),(None,True),(None,False)):
        label = ("自动" if percent is None else "50%") + (" · 急件先到" if high else " · 普通先到")
        folder = runtime / f"share-{len(report)}"
        folder.mkdir()
        gate=folder/"gate"
        gate.touch()
        os.environ.update(IMAGE_LAB_TEST_GATE_TILE="0", IMAGE_LAB_TEST_GATE_MARKER=str(gate),
                          IMAGE_LAB_MAX_ACTIVE="4", IMAGE_LAB_SCHEDULER="adaptive")
        try:
            start(folder,workers=1)
            admin,a,b,c=session_clients(create_app(),("manager1","admin"),("user1","user"),
                                        ("user2","user"),("user3","user"))
            headers={"X-Image-Lab":"1"}
            path="/api/urgent/manage"
            require(admin.post(path,json=dict(action="share",percent=percent),headers=headers).status_code==200,
                    "比例设置失败")
            def send(client,urgent,index):
                return client.post("/api/jobs",headers=headers,data={
                    "image":(io.BytesIO(sample((0,24,44,63,82,101)[index],64,64)),Path(expanded((0,24,44,63,82,101)[index])[0]).name),
                    "priority":"high" if urgent else "normal","request_id":"fixed-"+str(index)})
            jobs=[]
            for i in range(4):
                reply=send(a,high,i)
                require(reply.status_code==201,"空闲容量未被借用")
                jobs.append(reply.json["key"])
            until("busy worker",lambda:any(e["state"]=="test-before-stage"
                  for e in read_events(jobs[0],root=folder)[1]),20)
            require(send(b,not high,4).json["error"]=="queue_full","满载未登记竞争")
            state=admin.get(path).json["share"]
            # Cancel one queued job, leaving the running job untouched.
            require(a.post("/api/jobs/"+jobs[-1]+"/cancel",headers=headers).status_code==200,"释放失败")
            require(send(c,high,5).json["error"]=="class_reserved","未为另一类保留空位")
            accepted=send(b,not high,4)
            require(accepted.status_code==201,"另一类重试未获准")
            require(send(b,not high,4).json["key"]==accepted.json["key"],"重复占位")
            require(a.get("/api/jobs/"+jobs[0]).status_code==200,"运行作业丢失")
            gate.unlink()
            until("all admitted jobs done",lambda:all(client.get("/api/jobs/"+key).json["complete"]
                  for client,key in [(a,k) for k in jobs[:3]]+[(b,accepted.json["key"])]),60)
            report.append(dict(cells=[label,str(state["percent"])+"%","4 / 4","已保护","重试成功"],
                               job=accepted.json["key"]))
            publish(output,["场景","急件目标","单类占用","空位回收","另一类"],report)
            print(label,"通过",flush=True)
        finally:
            gate.unlink(missing_ok=True)
            shutdown()


def baseline(runtime, output):
    from endurance import process, metrics
    from filter_benchmark import benchmark_cluster,cpu_seconds
    from memory_acceptance import ports
    from worker_scaling import login
    from preset_checks import publish
    from image_acceptance import serial_reference
    from tile_layout import tile_count
    import cv2
    import numpy as np
    corpus=validate_corpus()
    os.environ["no_proxy"]=os.environ["NO_PROXY"]="localhost,127.0.0.1"
    examples=[]
    for i in range(120):
        _,raw=expanded(i)
        img=cv2.imdecode(np.frombuffer(raw,np.uint8),1)
        img=cv2.resize(img,(256,192),interpolation=cv2.INTER_AREA)
        payload=cv2.imencode(".png",img)[1].tobytes()
        examples.append((payload,serial_reference(img,"gaussian"),"gaussian",tile_count(256,192,128)))
    reports=[]
    table=[]
    for trial,n in enumerate((1,2,4,8,8,4,2,1,2,8,1,4)):
        rep=trial//4+1
        args=ports()
        if (output/"check.log").exists():
            args.live_root=output
        args.workers,args.cores,args.side=n,2,128
        flags=["--scheduler","adaptive","--compute","resident","--pipeline","fast","--tile-side","128"]
        with ExitStack() as stack:
            root,_,cg,mask,url,_=stack.enter_context(benchmark_cluster(
                args,"cpu",False,memory_limit="768M",launcher_args=flags,image_blocks=32768))
            clients=[stack.enter_context(login(url,"client"+str(i))) for i in range(4)]
            def stream(i):
                result=[]
                for wave in range(len(examples)//4):
                    k=4*wave+i
                    row=process(clients[i],root,url,examples[k],start,0,i,i==wave%4,False,
                                filename=Path(corpus["photos"][k]["name"]).name)
                    row["filename"]=corpus["photos"][k]["name"]
                    result.append(row)
                return result
            cpu=cpu_seconds(cg)
            start=time.monotonic()
            from threading import Event,Thread
            finished=Event()
            trace=[]
            def sample_memory():
                while not finished.is_set():
                    trace.append(dict(ms=round((time.monotonic()-start)*1000),
                                      mib=round(int((cg/"memory.current").read_text())/2**20,2)))
                    finished.wait(.1)
            sampler=Thread(target=sample_memory)
            sampler.start()
            try:
                with ThreadPoolExecutor(4) as pool:
                    rows=[r for group in pool.map(stream,range(4)) for r in group]
            finally:
                finished.set()
                sampler.join()
            summary=metrics(rows,30000)
            # Closed-loop streams submit their next job only after download.
            summary.pop("max_lag_ms")
            summary.update(rep=rep,workers=n,mask=mask,cpu_s=round(cpu_seconds(cg)-cpu,3),
                           memory=round(int((cg/"memory.peak").read_text())/2**20,2))
            reports.append(dict(summary,rows=sorted(rows,key=lambda r:r["done_ms"]),memory_trace=trace))
            write_record(output/"report.json",dict(dataset=corpus,trials=reports))
            table.append(dict(cells=[rep,n,summary["verified"],summary["throughput"],summary["latency_p95"],
                                     summary["cpu_s"],summary["memory"]]))
            publish(output,["轮次","执行端","校验通过","张/秒","完成 P95 ms","CPU 秒","内存峰值 MiB"],table)
            print(n,summary,flush=True)


SUITE=("images","baseline","shares","recovery")


def pack(directory, destination):
    import hashlib
    from datetime import datetime,timezone
    result={"dataset":validate_corpus(),"cases":{}}
    for name in SUITE:
        folder=directory/name
        status=json.loads((folder/"status.json").read_bytes())
        if status["status"]!="passed":
            raise ValueError("未通过 "+name)
        evidence=json.loads((folder/"evidence.json").read_bytes())
        tracks={"实测结果":[dict(zip(evidence["columns"],r["cells"])) for r in evidence["rows"]]}
        if (folder/"pss.json").exists():
            tracks["服务 PSS 时序"]=json.loads((folder/"pss.json").read_bytes())
        if name=="baseline":
            report=json.loads((folder/"report.json").read_bytes())
            if report["dataset"]!=result["dataset"]:
                raise ValueError("不同版本的样本")
            if sorted((t["rep"],t["workers"]) for t in report["trials"])!=[(i,n) for i in range(1,4) for n in (1,2,4,8)]:
                raise ValueError("执行端矩阵不完整")
            from statistics import median
            trials=tracks["实测结果"]
            tracks={"三轮中位数":[{"执行端":n,"校验通过":sum(r["校验通过"] for r in trials if r["执行端"]==n),
                **{key:median(r[key] for r in trials if r["执行端"]==n) for key in ("张/秒","完成 P95 ms","CPU 秒","内存峰值 MiB")}}
                for n in (1,2,4,8)],"逐轮结果":trials}
            for t in report["trials"]:
                if sorted(r["filename"] for r in t["rows"])!=sorted(x["name"] for x in report["dataset"]["photos"]):
                    raise ValueError("照片未逐张覆盖")
                tracks[str(t["workers"])+" 端 · 第 "+str(t["rep"])+" 轮 · 逐张计时"]=t["rows"]
                tracks[str(t["workers"])+" 端 · 第 "+str(t["rep"])+" 轮 · 内存时序"]=t["memory_trace"]
        if name=="recovery":
            for item in evidence["rows"]:
                path,=folder.glob("cluster-*/"+item["job"]+"/events.tsv")
                events=[line.split("\t") for line in path.read_text().splitlines()]
                tracks[item["cells"][0]]=[dict(相对毫秒=int(e[0])-int(events[0][0]),图块=e[1],
                    尝试=e[2],事件=e[3],PID=e[4]) for e in events if e[1]==str(item["tile"])]
        stamp=(folder/"status.json").stat().st_mtime
        result["cases"][name]=dict(status=status,series=tracks,
            finished=datetime.fromtimestamp(stamp,timezone.utc).isoformat())
    result["runner_sha256"]=hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
    write_record(destination,result)


if __name__=="__main__":
    import argparse
    import subprocess
    import sys
    parser=argparse.ArgumentParser()
    parser.add_argument("directory",type=Path)
    parser.add_argument("--pack-only",action="store_true")
    args=parser.parse_args()
    if not args.pack_only:
        args.directory.mkdir(parents=True,exist_ok=False)
        for name in SUITE:
            subprocess.run([sys.executable,"-u",str(Path(__file__).with_name("preset_checks.py")),
                            name,str(args.directory/name)],check=True)
    pack(args.directory,args.directory/"core120.json")
