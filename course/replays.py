"""Fixed, repository-only replay catalog. Never read user or runtime paths here."""
import csv
import gzip
import json
import math
from pathlib import Path

ROOT = Path(__file__).resolve().parent
EVIDENCE = "evidence/941e101d/"
GROUPS = [
    ("正确性与可靠性", "结果校验", "图块、成品、权限和重启后数据是否正确？"),
    ("系统性能", "并行性能", "相同输入从上传到下载要多久？"),
    ("资源效率", "分块分析", "多切几块能否换来加速？"),
    ("资源效率", "内存与存储", "为了减少读取和等待，用了多少内存？"),
    ("调度与公平性", "调度对照", "急件会排在哪个位置？"),
    ("调度与公平性", "多用户混合负载", "谁先得到服务，谁等得最久？"),
    ("鲁棒性与容错", "故障注入与恢复", "进程或存储出错后，哪些工作能够保留？"),
    ("扩展性与适配性", "规模与硬件", "增加执行端或启用 GPU 能带来多少收益？"),
]

# Workload is deliberately independent of worker count. Compound archives have sub-series.
CATALOG = []


def add(group, name, title, load, guide, *, preset=None, path=None, section=None, multi=False, raw=None):
    CATALOG.append(dict(id=name, group=group, title=title, load=load, guide=guide, multi=multi,
                        path=path or "results/" + name + ".json", section=section, preset=preset, raw=raw))


add(6,"scale","多用户容量与拒绝率","1 至 128 用户 · 4 种策略",
    "同档比较成功、拒绝与耗时。吞吐只计像素正确的成品，内存为实例累计峰值。",
    path="results/user-scale.json.gz",multi=True)
add(6,"admissions","在途上限与自动准入","128 用户 · 4 档执行端",
    "独立试跑，每档一轮。自动组同时开启自适应路由，不能把差异只归因于上限。",
    path="results/user-scale.json.gz",multi=True)
for group,key,title,load,guide in [
    (5,"stream","持续急件与普通等待","14 用户 · 40 秒到达窗口","每秒 1 张急件，每 4 秒再来 1 张普通图。比较同一端数下的首派与尾延迟。每块有观察延时。"),
    (2,"matrix","七种调度性能复测","16 用户 · 84 轮","每轮 12 张急件和 4 张普通图。无观察延时，四个逻辑 CPU。每种策略取三轮中位数。"),
    (1,"soak","连续运行与资源回收","4 用户 · 四档执行端","每批 4 张图，校验并删除后检查队列。对照首尾各 10 批的描述符和 PSS 中位数。")]:
    add(group,key,title,load,guide,path="results/endurance.json.gz",section=key,multi=True)

add(6, "competition", "四用户错峰竞争", "4 用户 · 每策略 16 张", "普通首派达到 3 秒单列。Jain 只比较同负载普通用户。", preset="competition", multi=True)
add(7, "joint", "急件插队与进程故障", "2 用户 + 管理员 · 17 张", "按事件顺序跟踪故障块与急件，核对换进程、重派和最终提交。", preset="joint", multi=True)
add(7, "recovery", "计算进程接替", "单图 · 两种终止方式", "选择一条轨迹。沿图块 1 查看旧 PID 退出、重排和新 PID 提交。", preset="recovery", path=EVIDENCE+"recovery.json")
for group, name, title, load, guide in [
    (1,"images","边缘块与像素一致性","4 张样图","关注窄边和单像素，像素差应为零。"),
    (1,"sessions","账号隔离与异常输入","2 用户 · 同时提交","跨账号读取必须被拒绝，错误输入不能残留作业。"),
    (1,"storage","满盘与重启导出","单镜像","满盘时不增加完成数，释放空间后再试。"),
    (5,"priority","急件到达与非抢占","3 作业 · 4 执行端","观察第 5、6 次派发。运行中的普通块会继续。"),
    (2,"load","同批作业并行对照","4 作业 · 1 至 8 端","逐组比较整批时间和急件首派，单轮结果仅供演示。")]:
    add(group,name,title,load,guide,path=EVIDENCE+name+".json",preset=name,multi=name=="sessions")

for group, name, title, load, guide in [
    (1,"integrity","镜像截断与损坏","单镜像","比较校验失败、拒绝读取与备份恢复。"),
    (1,"tileflow-demo","早期六项验收","混合场景","选择一项验收，按原始表格回看各案例。"),
    (2,"whole-image","整图与图像库基线","单图","同图同轮比较服务耗时与直接调用，计时范围不同。"),
    (2,"p0-single","上传到下载分段计时","单图","分别观察注册、派发、执行与下载，子阶段可能重叠。"),
    (2,"p01-performance","常驻进程与图像库","单图","比较同一输入的不同后端、压缩和进程模式。各尺寸耗时单位为毫秒。"),
    (3,"pareto-fixed","固定分块基线","单图","固定算子，比较分块、并发和峰值内存。"),
    (3,"pareto-v2","同镜像格式分块矩阵","单图","固定图片和算子，对比块长与执行端数量。"),
    (3,"pareto-auto","自动分块初版","单图","查看每次路由实际选择和资源代价。"),
    (3,"pareto-tuned","调优后分块","单图","观察分块和提交时间的变化。"),
    (3,"route-paired","自适应与固定策略配对","单图","比较同图成对记录，核对像素和读取次数。"),
    (4,"memory-study","共享原图池消融","单图与生命周期","对照共享开关下的读取、耗时与 PSS。"),
    (4,"memory-trace","缺页与缓存置换","访存序列","虚拟内存采样与镜像块缓存分开读。比较同序列的策略命中次数。"),
    (4,"cache-cross","缓存和共享池交叉实验","单图","对照不同配置的应用层读取次数。"),
    (4,"memory-whole-image","整图内存与 CPU 开销","单图","核对峰值采样口径，再看 CPU 时间和总时长。"),
    (5,"priority-dispatch","七种调度的实际顺序","2 用户 · 3 作业","0 为甲的普通图，1 为乙的普通图，2 为甲的急件。每个数字对应一次派发。"),
    (6,"continuous-summary","持续到达与过载","4 用户 · 连续批次","比较计划、完成、拒绝和尾延迟。压力组包含存储不足，不能只看成功样本。"),
    (6,"p3-load","新旧流水线负载对照","4 用户 · 交替批次","比较相同负载下的吞吐、内存和尾延迟。"),
    (7,"joint-20","故障与无故障配对","2 用户 · 20 轮","按调度和是否注入故障比较 17 张图的首派、批次时间和已保存块。"),
    (7,"p0-recovery","服务断连与恢复","单作业","比较已保存块和恢复后的正式提交。"),
    (7,"p01-recovery","常驻进程与旧请求","单作业","检查过期终止请求和重派后的像素。"),
    (7,"service-recovery","重启、重试与内存耗尽","故障矩阵","分场景验证恢复，整组内存耗尽依赖外部托管。"),
    (7,"abandoned","客户端放弃重试","单请求","两个故障边界均应只有一份作业，孤儿目录为零。"),
    (7,"submission-retry","确认丢失与并发重试","同一请求并发重试","检查原生作业和目录计数，重试不能重复创建。"),
    (8,"worker-scaling-20261212","执行端规模对照","单图及双用户混合","选择 mixed 查看双用户；另两组为单图。对照相同负载的时间和内存。"),
    (8,"p1-summary","三种资源目标","照片、文档与截图","切换图片类别，比较节省、平衡和性能目标。"),
    (8,"p15-summary","CPU 核数与执行端矩阵","单图与专项恢复","固定核心数再比较执行端。矩阵另列故障与生命周期。"),
    (8,"p3-acceptance","配置、回退与快照恢复","功能矩阵","核对手动与自动配置、算子复算、快照及故障。"),
    (8,"filters-4060","CPU 与 RTX 4060 对照","单图与批量","按图像尺寸、批量和算子比较总时长与显存。"),
    (8,"route-gpu","CUDA 不可用时回退","单图","比较可用和缺失 PTX 时的提交及像素。"),
    (8,"p3-gpu","GPU 常驻与计算路径","单图 · 96 次","按尺寸与后端比较整条路径，核对像素差异。")]:
    raw = {"p1-summary":"p1-trials", "p15-summary":"p15-trials", "continuous-summary":"continuous-trials"}.get(name)
    add(group,name,title,load,guide,multi=load.startswith(("2 用户","4 用户")),raw=raw,
        path="results/p3-load.json.gz" if name=="p3-load" else None)

for i,(group,title,load) in enumerate([
    (2,"等像素量与作业粒度","多作业"), (4,"缓存与并发","多档负载"), (3,"块长对照","多档负载"),
    (6,"双用户混合优先级","2 用户"), (6,"开环到达率阶梯","2 用户"), (7,"局部重派与整图重跑","目标与邻居作业")]):
    add(group,"legacy"+str(i),title,load,"早期原生测试。只比较本组内的配置，注意每列单位。",
        path="RESULTS.md",section=i,multi=load=="2 用户")

for group,key,title,load in [
    (7,"drain","反复故障与排空","多批作业"),(7,"fault_8","八端故障恢复","2 用户"),
    (7,"joint_control","联合场景对照","2 用户"),(7,"joint_fault","联合故障注入","2 用户"),
    (7,"admission_loss","受理确认丢失","重试"),(4,"lru_trace","LRU 访问轨迹","访存序列"),
    (5,"scheduler","策略回归","多作业"),(8,"browser_cards","执行端面板","多档执行端"),
    (6,"open_loop_short","短窗口开环压测","多用户"), (6,"open_loop_long","长窗口开环压测","多用户"),
    (4,"image_cache","镜像缓存","多档容量"),(1,"codec_acceptance","格式与算子","PNG 与 JPEG"),
    (7,"crash_acceptance","写入中断","镜像故障")]:
    add(group,key,title,load,"执行端专项归档。逐条检查原始计数与校验，展开记录查看完整条件。",
        path="results/worker-acceptance-20261212.json",section=key,multi=load in ("2 用户","多用户"))

for key,preset,title,group,scope,guide in [
    ("core-images","images","图块拼接是否正确",1,"4 组边界 · 像素差","检查普通图、窄边和单像素。所有成品应与串行参考一致。"),
    ("core-baseline","baseline","增加执行端快多少",2,"120 张 × 4 档 × 3 轮","4 个用户，2 个逻辑 CPU，256×192，128 像素块。每档 3 轮，中位数对照；曲线取吞吐居中的实际轮次。"),
    ("core-shares","shares","急件和普通作业如何借位",5,"4 个名额 · 双向竞争","对照 50% 和自动。单类应能借满，另一类因满载被拒后应能通过重试拿回空位。"),
    ("core-recovery","recovery","中断后能否继续",7,"2 种中断 · 局部重派","核对原 PID、接替 PID 和正式提交次数。观察延时不计入性能对照。")]:
    add(group,key,title,scope,guide,preset=preset,path="results/core120.json",multi=preset in ("shares","baseline"))
    CATALOG[-1].update(core=True,dataset="Natural120-v1")
add(4,"core-memory","内存分配与缓存置换","6 阶段 · 45 组缓存","逐步回看进程常驻内存和缓存置换。",path="results/memory-live.json")
CATALOG[-1].update(core=True,dataset="memory")
add(2,"previous24","上一轮 24 张性能基线","旧版固定集","沿用旧版参数，供追溯。",path="results/core24.json")
BY_ID = {entry["id"]:entry for entry in CATALOG}


def detailed(entry):
    """Compact request records, loaded only when someone opens a raw trial."""
    with gzip.open(ROOT / "results" / (entry["raw"]+".json.gz")) as f:
        data = json.load(f)
    if entry["raw"] == "continuous-trials":
        groups = {}
        for name, trials in data.items():
            for i, trial in enumerate(trials, 1):
                key = f'{name} {i} · {trial["workers"]} 端 · {trial["goal"]}'
                groups[key] = [
                    dict(user=r["user"], wave=r["wave"], urgent=r["high"], status=r["status"],
                         sent_ms=r["sent"], wait_ms=r["dispatch"]-r["queued"] if "dispatch" in r else None,
                         wall_ms=r["done"]-r["sent"] if "done" in r else None,
                         op=r["op"], w=r["w"], h=r["h"], tiles=r.get("tiles"))
                    for r in sorted(trial["rows"],key=lambda r:r["sent"])]
        return groups
    if isinstance(data,list):
        data = {"全部测量":data}
    return {key:[{k:row[k] for k in ("op","workers","cores","goal","series","kind","w","h",
                "rep","wall_ms","cpu_ms","sampled_mib","side","tiles","compute","wrong_pixels")
                 if k in row} for row in rows] for key,rows in data.items()}


def add_tails(data, entry):
    tracks = iter(detailed(entry).values())
    for summaries in data.values():
        for summary in summaries:
            rows = next(tracks)
            latency = sorted(r["wall_ms"] for r in rows if r["wall_ms"] is not None)
            normal = [r["wait_ms"] for r in rows if not r["urgent"] and r["wait_ms"] is not None]
            if len(latency) != summary["jobs"] or len(rows) != summary["offer"]:
                raise ValueError("inconsistent trial and summary counts")
            summary.update(rejected_count=len(rows)-len(latency),
                           latency_p99=latency[math.ceil(.99*len(latency))-1] if latency else None,
                           normal_max_ms=max(normal, default=None), late=sum(ms>=3000 for ms in normal),
                           ordinary=len(normal))


def series(entry):
    """Map an allowlisted experiment to selectable sequences, preserving recorded order."""
    path = ROOT / entry["path"]
    name = entry["id"]
    if name=="core-memory":
        data=json.loads(path.read_bytes())
        return {"内存映射":data["virtual"]["samples"],"置换算法":data["cache"]}
    if name=="previous24":
        return json.loads(path.read_bytes())["cases"]["baseline"]["series"]
    if entry.get("core"):
        return json.loads(path.read_bytes())["cases"][entry["preset"]]["series"]
    if name in ("scale","admissions"):
        from scale_report import playback
        with gzip.open(path) as f:
            data=json.load(f)
        if name=="admissions":
            return {label:[{k:v for k,v in r.items() if k not in ("rows","limit","admission")}
                           for r in data if r.get("admission")==group]
                    for group,label in [("auto","自动准入"),("cap","固定上限 64")]}
        return playback(data)
    if path.name=="endurance.json.gz":
        from endurance_report import tracks
        with gzip.open(path) as f:
            return tracks(name,json.load(f)[name])
    if path.suffix == ".md":
        lines = path.read_text(encoding="utf-8").split("\n## ")[entry["section"]+1].splitlines()
        tables = {}
        header = None
        for line in lines:
            if not line.startswith("|"):
                header = None
                continue
            cells = [v.strip() for v in line.strip("|").split("|")]
            if header is None:
                header = cells
                rows = tables.setdefault("表格 " + str(len(tables)+1), [])
            elif not cells[0].startswith("---"):
                rows.append(dict(zip(header, cells)))
        return tables
    if path.suffix == ".gz":
        with gzip.open(path) as f:
            data = json.load(f)["summary"]
    else:
        data = json.loads(path.read_bytes())
    if entry["section"]:
        data = data[entry["section"]]
    if name == "recovery":
        tracks = {}
        for row in data["rows"]:
            track = []
            with (path.parent / (row["job"] + ".tsv")).open(encoding="utf-8") as f:
                for t, tile, attempt, state, pid, seq, *extra in csv.reader(f, delimiter="\t"):
                    if int(tile) == row["tile"]:
                        if not track:
                            start = int(t)
                        track.append(dict(相对毫秒=int(t)-start, 图块=tile, 尝试=attempt,
                                          事件=state, PID=pid if pid!="0" else "—", 执行端=extra[0] if extra else "—"))
            tracks[row["cells"][0]] = track
        return tracks
    if name == "joint":
        job = next(r for r in data["jobs"] if r["extra_attempts"])
        events = [(label,e) for label in ("normal","urgent") for e in data[label+"_events"]
                  if label=="urgent" or e["tile"]==data["retried_tile"]]
        events.sort(key=lambda pair:pair[1]["time_ms"])
        return {"故障块与急件":[dict(相对毫秒=e["time_ms"]-events[0][1]["time_ms"],
                作业="普通" if label=="normal" else "急件", 图块=e["tile"], 事件=e["state"],
                尝试=e["attempt"], PID=e["pid"] or "—") for label,e in events],
                "17 份作业":data["jobs"], "提交与恢复":[{k:v for k,v in data.items()
                   if k not in ("jobs","normal_events","urgent_events")} | {"故障作业":job["key"]}]}
    if name=="competition":
        return {"策略对照":[{k:v for k,v in r.items() if k!="rows"} for r in data],
                **{r["policy"]:r["rows"] for r in data}}
    if name=="continuous-summary":
        add_tails(data, entry)
        return data
    def evidence(d):
        return [dict(zip(d["columns"],r["cells"])) for r in d["rows"]]
    if name=="tileflow-demo":
        return {r["case"]:evidence(r["evidence"]) for r in data}
    if entry["path"].startswith(EVIDENCE):
        return {"测试结果":evidence(data)}
    if name=="memory-trace":
        return {"虚拟内存":data["virtual"]["samples"], "块缓存":data["cache"]}
    if name=="p1-summary":
        return {**data["views"], "消融":[dict(goal=k, detail=v) for k,v in data["ablations"].items()],
                "按输入":[dict(case=k, detail=v) for k,v in data["cases"].items()]}
    if name=="p01-performance":
        return {"配置对照":[{"配置":k,**v} for k,v in data["summary"].items()]}
    if name=="p3-load":
        return {"流水线":[{"配置":k,**v} for k,v in data.items()]}
    if isinstance(data,list):
        return {"实测记录":[r if isinstance(r,dict) else {"记录":r} for r in data]}
    groups = {}
    for k,v in data.items():
        if isinstance(v,list) and v and isinstance(v[0],dict):
            groups[k]=v
    rest = {k:v for k,v in data.items() if k not in groups}
    if rest:
        groups["其他记录"] = [{"项目":k,**(v if isinstance(v,dict) else {"值":v})} for k,v in rest.items()]
    return groups
