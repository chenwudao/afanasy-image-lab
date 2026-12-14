"""Publish checked natural-photo evidence as a separate replay generation."""
import argparse
import gzip
import json
from pathlib import Path

VERSION="Kodak24-v1"
SIZES=(1,2,4,8)


def save(destination, name, data):
    destination.mkdir(parents=True, exist_ok=True)
    path=destination/(name+".json.gz")
    staging=path.with_suffix(".new")
    staging.write_bytes(gzip.compress(json.dumps(data,ensure_ascii=False,allow_nan=False,
                                                  separators=(",",":")).encode(),mtime=0))
    staging.replace(path)


def rows(value):
    if isinstance(value,dict) and "columns" in value and "rows" in value:
        return [dict(zip(value["columns"],r["cells"])) for r in value["rows"]]
    if isinstance(value,list):
        return [x if isinstance(x,dict) else {"结果":x} for x in value]
    if isinstance(value,dict):
        return [value]
    return [{"结果":value}]


def pack(root):
    from photo_set import manifest
    from preset_checks import PRESETS
    from natural_study import plan
    from endurance_report import tracks
    from scale_report import collect,playback
    from cluster_driver import POLICIES
    corpus=manifest()
    if corpus!=json.loads((Path(__file__).resolve().parents[1]/"dataset/kodak24.json").read_bytes()):
        raise ValueError("Photo corpus differs from the registered manifest")
    catalog=[]
    def add(name,title,group,load,guide,series,multi=False,preset=None,raw=None,receipts=None):
        if not series or not all(isinstance(v,list) and v for v in series.values()):
            raise ValueError("empty series "+name)
        save(root / "results" / "photos", name,dict(dataset=VERSION,series=series,raw=raw,receipts=receipts))
        catalog.append(dict(id="photo-"+name,title=title,group=group,load=load,guide=guide,multi=multi,
                            preset=preset,path="results/photos/"+name+".json.gz",dataset=VERSION))
    verified=root/"verified"
    if all((verified/f"{prefix}-{n}.json").exists() and len(json.loads((verified/f"{prefix}-{n}.json").read_bytes()))==32
           for prefix in ("full","r2","r3") for n in SIZES) and all(
           (verified/f"{prefix}-{n}.json").exists() for prefix in ("auto","cap") for n in SIZES):
        data=collect(verified,3)
        add("scale","多用户容量与拒绝率",6,"1 至 128 用户 · 384 轮","按用户数和执行端比较成功数、拒绝和耗时。",
            playback(data),True,raw=[r for r in data if "admission" not in r])
        admission=[r for r in data if "admission" in r]
        add("admissions","在途上限与自动准入",6,"128 用户 · 4 档执行端","自动组同时改变路由，每档一轮。",
            {title:[{k:v for k,v in r.items() if k!="rows"} for r in admission if r["admission"]==kind]
             for title,kind in [("自动准入","auto"),("固定上限 64","cap")]},True,raw=admission)
    for name,(title,category,scenario,expected) in PRESETS.items():
        folder=root/name
        if not (folder/"status.json").exists():continue
        status=json.loads((folder/"status.json").read_bytes())
        if status["status"]!="passed":continue
        series={"测试结果":rows(json.loads((folder/"evidence.json").read_bytes()))}
        report=folder/"report.json"
        raw=json.loads(report.read_bytes()) if report.exists() else None
        if name=="competition":
            series={"策略对照":[{k:v for k,v in r.items() if k!="rows"} for r in raw],
                    **{r["policy"]:r["rows"] for r in raw}}
        if name in ("recovery","joint"):
            for file in sorted(folder.glob("cluster-*/*/events.tsv")):
                events=[line.split("\t") for line in file.read_text().splitlines()]
                failed={e[1] for e in events if e[3]=="requeued"}
                if failed:
                    series["重派记录 "+str(len(series))]=[dict(相对毫秒=int(e[0])-int(events[0][0]),
                       图块=e[1],尝试=e[2],事件=e[3],PID=e[4]) for e in events if e[1] in failed]
        add(name,title,dict(baseline=2,shares=5,competition=6,joint=7,images=1,priority=5,recovery=7,storage=1,sessions=1,load=2)[name],
            "本机自测 · 通过",scenario+" "+expected,series,name in ("competition","joint","sessions"),name,raw,status)
    study=root/"study"
    valid={}
    for status in sorted(study.glob("*.status")):
        record=json.loads(status.read_bytes())
        if record["ok"]:valid[record["name"]]=record
    def get(name):
        return json.loads((study/(name+".json")).read_bytes())
    for prefix,key,title,group in [("run-","matrix","七种调度性能复测",2),("stream-","stream","持续急件与普通等待",5),
                                  ("soak-final-","soak","连续运行与资源回收",1)]:
        names=[n for n,_,_ in plan("dispatch") if n.startswith(prefix)]
        if not all(n in valid for n in names):continue
        data=[]
        for n in names:
            record=get(n)
            for item in record:
                if key=="stream":
                    item["variant"]="final" if n.endswith("-adaptive") else n.split("-")[-1]
                if key=="matrix": item["rep"]=int(n.split("-")[1])
            data.extend(record)
        add(key,title,group,"1 至 8 执行端","有延时的竞争实验仅比较同一档。性能复测关闭延时。",
            tracks(key,data),True,raw=data,receipts=[valid[n] for n in names])
    grouped={}
    groups={"verify_acceptance":(1,"算子与成品复算"),"snapshot_check":(7,"停机快照恢复"),
            "service_recovery_check":(7,"服务中断与发布恢复"),"submission_boundary_probe":(7,"确认丢失与并发重试"),
            "joint_matrix":(7,"联合故障配对"),"priority_acceptance":(5,"七种调度派发"),
            "memory_acceptance":(4,"共享池与进程内存"),"cache_cross_check":(4,"缓存与共享交叉"),
            "route_comparison":(3,"分块策略配对"),"pareto_study":(3,"分块与资源取舍"),
            "p15_study":(8,"核心数与执行端矩阵"),"single_profile":(2,"单图分段计时"),
            "whole_image_baseline":(2,"整图与图像库"),"worker_scaling":(8,"执行端扩展"),
            "continuous_study":(6,"四用户持续到达"),"p1_study":(8,"三种优化目标与消融"),
            "filter_benchmark":(8,"CPU 与 CUDA 滤波"),"gpu_lab":(8,"显存缓冲与 CUDA"),"gpu_fallback_check":(7,"GPU 回退"),
            "memory_trace":(4,"页面与缓存轨迹"),"cache_benchmark":(4,"LRU 读取实验"),
            "fault_ablation":(7,"局部与整图重算"),"fault_soak":(7,"故障与排空"),
            "workload_benchmark":(2,"粒度与吞吐"),"http_benchmark":(6,"HTTP 到达率与混合优先级"),
            "resource_acceptance":(8,"资源与磁盘迁移"),"p15_lifecycle":(5,"暂停与急件"),
            "integrity_check":(1,"镜像完整性"),"upload_recovery_check":(7,"满盘与上传恢复")}
    if (root/"natural-soak.json").is_file():
        long_run=json.loads((root/"natural-soak.json").read_bytes())
        if long_run and long_run[-1]["elapsed_s"]>=7200:
            add("long","两小时连续运行",1,"四用户 · 逐批排空","每批 4 张自然照片，先校验再清理。",
                {"批次":[{k:v for k,v in r.items() if k not in ("server_sha256","rows")} for r in long_run]},
                True,raw=long_run)
    for name,record in valid.items():
        script=record["script"]
        if script=="single_libraries":
            groups[script]=(2,"常驻图像库单图计时")
        if script in groups:grouped.setdefault(script,[]).append(name)
    if all(f"paired-{n}" in valid for n in SIZES):
        from p1_report import report
        profile=report([r for n in SIZES for r in get(f"paired-{n}")])
        profile["dataset"]=VERSION
        save(root / "results" / "photos", "performance",profile)
    modes=("online","frozen","pressure-only")
    if all(f"load-{n}-{mode}" in valid for n in SIZES for mode in modes):
        from continuous_report import summarize,front
        results={}
        for mode in modes:
            trials=[r for n in SIZES for r in get(f"load-{n}-{mode}")]
            results[mode.replace("-","_")]=front([summarize(r) for r in trials])
        save(root / "results" / "photos", "continuous",results)
    for script,names in grouped.items():
        group,title=groups[script]
        sections={}
        for n in names:
            v=get(n)
            if isinstance(v,dict):
                lists={k:rows(items) for k,items in v.items() if isinstance(items,list) and items}
                if lists:
                    sections.update({n+" / "+k:r for k,r in lists.items()})
                    continue
                sections[n]=[dict(项目=k,结果=x) for k,x in v.items()]
            else:
                sections[n]=rows(v)
        add(script,title,group,f"{len(names)} 组记录","切换记录组浏览各配置，原始字段见完整数据。",
            sections,script in ("joint_matrix","priority_acceptance","continuous_study","fault_soak","http_benchmark"),
            receipts=[valid[n] for n in names])
    save(root / "results" / "photos", "index",dict(catalog=catalog,dataset=corpus))
    print(len(catalog),"photo replays",len(valid),"successful studies",flush=True)


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("root",type=Path)
    root = p.parse_args().root
    pack(root)
