"""Fixed experiments for the administrator's isolated verification worker."""
import os
import subprocess

from preset_archive import write_record


def publish(output, columns, rows, **extra):
    write_record(output/"evidence.json", dict(columns=columns, rows=rows, **extra))


def virtual(runtime, output):
    from memory_trace import virtual_memory
    data = virtual_memory()
    rows = []
    for label, r in zip(("映射前", "映射后", "写入一半", "全部写入", "丢弃页", "重新读取", "解除映射"), data["samples"]):
        rows.append([label, round(r["VmSize"]/1024, 2), round(r["VmRSS"]/1024, 2),
                     r["minor"]-data["samples"][0]["minor"], r["major"]-data["samples"][0]["major"], r["VmSwap"]])
    assert len(rows)==7 and rows[1][1]>rows[0][1] and rows[3][3]>0
    publish(output, ["阶段", "虚拟地址 MiB", "常驻 MiB", "新增轻缺页", "新增重缺页", "换出 KiB"], rows,
            pageBytes=data["page_bytes"], pages=data["pages"])


def pool(runtime, output):
    from memory_manager import SourcePool, Admission, MIB
    cache = SourcePool(8*MIB, 4*MIB)
    budget = Admission(12*MIB, 10*MIB, cache)
    rows = []
    def record(stage):
        p, b = cache.snapshot(), budget.snapshot()
        rows.append([stage,p["used"]//MIB,b["reserved"]//MIB,p["evictions"],b["refused"]])
    try:
        import cv2
        from photo_set import photo
        for i, (name, user) in enumerate([("A","甲"), ("B","乙"), ("C","甲")]):
            pixels = cv2.cvtColor(photo(i,1024,1024),cv2.COLOR_BGR2RGBA)
            cache.put(name,user,pixels.tobytes())
            record(user+"存入原图 "+name)
        assert cache.snapshot()["evictions"]==1 and cache.snapshot()["used"]==8*MIB
        with budget.reserve("乙", 6*MIB, 2*MIB):
            record("预留解码空间")
            assert cache.snapshot()["used"]==0
            try:
                with budget.reserve("甲", 6*MIB, 2*MIB):
                    raise AssertionError("超额预留未拦截")
            except MemoryError:
                record("拒绝超额申请")
        assert budget.snapshot()["reserved"]==0
        record("释放预留")
        publish(output, ["阶段", "共享原图 MiB", "预留 MiB", "回收次数", "拒绝次数"], rows)
    finally:
        cache.trim()


def lru(runtime, output):
    from cache_benchmark import benchmark
    data=benchmark(runtime)
    publish(output, ["容量（块）","命中次数","命中率 %","数据读取","含元数据的 pread64"],
            [[v[k] for k in ("capacity","hits","hit_percent","data_preads","image_preads_strace")]
             for v in data["runs"]], sequence=data["sequence"])


def cache(runtime, output):
    from memory_trace import cache_trials
    results=cache_trials()
    assert len(results)==45
    publish(output, ["序列", "策略", "容量（块）", "命中次数", "数据读取"],
            [[r["trace"],r["policy"].upper(),r["capacity"],r["hits"],r["data_preads"]] for r in results])


def memory(runtime, output):
    from memory_acceptance import check
    os.environ.pop("IMAGE_LAB_PRESET_ROOT",None)
    rows=[]
    for size in (0,32):
        data=check(size, bool(size), live_root=output)
        rows.append([size,round(data["pss_peak_mib"],2),round(data["group_peak_mib"],2),
                     data["pool"]["hits"],data["verified_pixels"]])
        publish(output, ["共享池 MiB","PSS 峰值 MiB","服务组峰值 MiB","命中次数","校验像素"],rows)


def integrity(runtime, output):
    from integrity_check import exercise
    results=exercise(runtime)
    assert all(results.values())
    rows=[[k, "原检查点" if v=="old" else "新检查点"] for k,v in results["checkpoints"].items()]
    rows.extend([[name,"通过"] for name in ("损坏内容拒读","损坏副本拦截","备份恢复","双区损坏拒绝","截断拦截","旧镜像读写","丢盘保护")])
    publish(output, ["检查点与异常", "验证结果"], rows)


def backup(runtime, output):
    from preset_checks import start, sample, submit_encoded, finished, until, records, done
    from image_store import fs, read
    marker=runtime/"snapshot-gate"
    os.environ.update(IMAGE_LAB_TEST_GATE_TILE="0", IMAGE_LAB_TEST_GATE_MARKER=str(marker))
    start(runtime)
    data=sample(0,128,128)
    job, directory=submit_encoded(data,"invert",filename="鹦鹉")
    png=finished(job,directory,data,"invert",128,128)
    marker.touch()
    try:
        other, pending=submit_encoded(sample(1,256,128),"gray",filename="灯塔")
        until("计算中备份",lambda:records(pending,"test-before-stage"))
        path=runtime/"snapshot.img"
        fs("backup",path)
    finally:
        marker.unlink(missing_ok=True)
    target=runtime/"restored"
    target.mkdir()
    fs("restore",path,target)
    def copy(*args):
        return subprocess.check_output(["af-image-fs",*args],env=dict(os.environ,IMAGE_LAB_ROOT=str(target)))
    names=copy("list","/"+directory.name).decode().splitlines()
    assert {"manifest","original.png","result.png",*(f"tile-{n}.rgb" for n in range(4))}<=set(names)
    for name in names:
        assert copy("read","/"+directory.name+"/"+name)==read(directory,name)
    assert copy("read","/"+directory.name+"/result.png")==png
    files=copy("list","/"+pending.name).decode().splitlines()
    count=sum(name.startswith("tile-") and ".attempt-" not in name for name in files)
    assert count<8 and "result.png" not in files
    until("在线作业结束",lambda:done(other))
    publish(output,["作业","快照图块","快照成品","校验"],[["鹦鹉","4 / 4","已保存","逐字节一致"],["灯塔",f"{count} / 8","未发布","原实例完成"]])


def crash(runtime, output):
    import integration as lab
    from preset_checks import done
    from crash_acceptance import check_crashes
    lab.runtime=runtime
    rows=[]
    def observe(point,saved,missing):
        stage={"computing":"计算中","before-confirm":"确认前","before-stitch":"拼接前"}[point]
        rows.append([stage,len(saved),len(missing),9,0])
        publish(output,["故障时机","保留块","重算块","总提交","差异像素"],rows)
    check_crashes(runtime,lab.start,lab.shutdown,lab.launch,lab.processes,lab.events,lab.until,done,observe=observe)


def routing(runtime, output):
    from placement import decide
    from preset_checks import sample
    os.environ.update(TILEFLOW_ROUTE="auto",IMAGE_LAB_BACKEND="cpu")
    os.environ["TILEFLOW_HARDWARE"]='{"pipeline":"fast","visible_cores":8}'
    data=sample(0,3072,2048)
    rows=[]
    for slots, headroom in [(1,512),(4,512),(8,512),(8,64)]:
        state=dict(maximum=slots,active_limit=slots,headroom=headroom<<20,pss=0,cpu_budget=slots)
        d=decide(data,"gaussian",state,768<<20,runtime,[],None,{},128)
        x=d.get("cols") or (3072+d["side"]-1)//d["side"]
        y=d.get("rows") or (2048+d["side"]-1)//d["side"]
        assert x*y==d["tiles"] and 1<=d["planned_slots"]<=slots
        rows.append([slots,headroom,x,y,d["tiles"],d["planned_slots"]])
    publish(output,["可用端","可用内存 MiB","列","行","图块数","计划并行"],rows)


def quota(runtime, output):
    from preset_checks import start, sample, submit_encoded, finished, until, records
    # Gate the first wave so both queues are populated before releasing the slots.
    marker=runtime/"gate"
    marker.touch()
    os.environ.update(IMAGE_LAB_TEST_GATE_TILE="0", IMAGE_LAB_TEST_GATE_MARKER=str(marker))
    try:
        start(runtime)
        normal=sample(0,320,192)
        high=sample(1,320,192)
        a, p=submit_encoded(normal,"gray",filename="普通")
        until("四端先派普通块",lambda:len(records(p,"dispatched"))>=4 and records(p,"started"))
        b, q=submit_encoded(high,"invert","high",filename="急件")
        until("急件进入队列",lambda:records(q,"queued"))
    finally:
        marker.unlink(missing_ok=True)
    finished(a,p,normal,"gray",320,192)
    finished(b,q,high,"invert",320,192)
    rows=[]
    for e in sorted(records(p,"dispatched")+records(q,"dispatched"),key=lambda e:e["dispatch_sequence"]):
        d=e["decision"]
        if not d["both_ready"]:continue
        assert (d["priority"]=="normal")==d["quota_limited"]
        rows.append([e["dispatch_sequence"],"急件" if d["priority"]=="high" else "普通",
                     d["urgent_running"],d["urgent_limit"],"普通保留位" if d["quota_limited"] else "急件优先"])
    assert any(r[1]=="普通" for r in rows) and any(r[1]=="急件" for r in rows), "未观察到两类竞争，请重测"
    publish(output,["派发序号","选中","在算急件","急件上限","依据"],rows)


def resume(runtime, output):
    from pause_restart_check import check
    check(runtime)
    publish(output,["检查","结果"],[["暂停后重启","保留图块"],["提交计数",9],["取消后继续","已拒绝"]])


def verify(runtime, output):
    from verify_acceptance import exercise
    d=exercise()
    publish(output,["场景","校验结果"],[[name,"一致"] for name in d["valid"]]+[["篡改后",str(d["tampered"]["wrong_pixels"])+" 个像素不同"]])


def upload(runtime, output):
    from upload_recovery_check import check
    d=check()
    publish(output,["阶段","HTTP 状态"],[["错误图片",d["invalid"]],["空间不足",d["full"]],["重新上传",d["retry"]]])


def instance_snapshot(runtime, output):
    from snapshot_check import test
    os.environ.pop("IMAGE_LAB_PRESET_ROOT",None)
    d=test()
    publish(output,["校验对象","结果"],[["恢复文件",d["files"]],["恢复作业",d["restored_jobs"]],["过期会话","拒绝访问"]])


def resources(runtime, output):
    from resource_acceptance import exercise
    d=exercise()
    rows=[]
    for key,title in [("verified_migration","镜像迁移"),("shrink_rollback","缩容回滚"),("owner_scope","用户边界"),
                      ("worker_limit_verified","执行端上限"),("active_change_refused","在途保护"),("old_result_preserved","旧成品")]:
        assert d[key]
        rows.append([title,"通过"])
    publish(output,["检查项","结果"], rows)


def hardware(runtime, output):
    from p15_server_check import check
    data=check()
    publish(output,["算子","调用端数","网格","耗时 ms"],[[r["op"],r["workers_used"],str(r["grid"]),r["wall_ms"]] for r in data["rows"]])


def fallback(runtime, output):
    import shutil
    from pathlib import Path
    from gpu_fallback_check import verify
    worker=shutil.which("af-image-worker")
    if not worker or not Path(worker).with_name("image-filter.ptx").exists():
        raise RuntimeError("当前构建缺少 image-filter.ptx，无法进行 GPU 对照")
    rows=[]
    for missing in [False, True]:
        d=verify(missing)
        rows.append(["缺少 PTX" if missing else "正常",d["wrong_pixels"],str(d["counts"])])
        publish(output,["条件","像素差异","执行统计"],rows)


def oom(runtime, output):
    from oom_acceptance import check
    rows=[]
    for whole in (False,True):
        check(whole)
        rows.append(["整组退出" if whole else "测试子进程",320,1,2])
        publish(output,["压力场景","隔离上限 MiB","降级并行数","校验下载"], rows)


def services(runtime, output):
    from service_recovery_check import check
    rows=[]
    for target in ("resident","image-render-0","image-manager","image-web","disconnect","whole-unit",
                   "before-publish","after-publish","before-stitch"):
        d=check(target,resident=target=="resident")
        rows.append([target,d["saved"],d["commits"],d["retries"],d["pixel_errors"]])
        publish(output,["故障位置","已保存","提交","重试","差异像素"],rows)


def modes(runtime, output):
    from priority_acceptance import run
    from preset_checks import progress
    import integration
    rows=[]
    decisions=[]
    labels={"priority":"同级 FIFO","fifo":"FIFO 兼容","weighted":"每轮两块","fair":"用户轮转",
            "sjf":"短作业","aging":"等待老化","adaptive":"自适应"}
    for policy, label in labels.items():
        progress("核对派发次序和成品 · "+label)
        folder=runtime/policy
        folder.mkdir()
        try:
            data=run(folder,policy)
        finally:
            integration.shutdown()
        order="".join("ABC"[i] for i in data["order"])
        rules=[labels[e["decision"]["rule"]] for e in data["dispatches"]]
        rows.append([label,order,"、".join(dict.fromkeys(rules)),data["correct_images"]])
        decisions.append(rules)
        publish(output,["策略","实际顺序","使用规则","正确成品"],rows, decisions=decisions)


def ownership(runtime, output):
    from policy_acceptance import check
    check("priority",runtime)
    publish(output,["验证项","结果"],[["调整并行上限","仅管理员"],["他人作业","禁止取消"],
          ["在途上限","拒绝超额提交"],["账号配额","其他用户仍能提交"],["删除后","镜像目录已清理"]])


def capacity(runtime, output):
    from capacity_check import check
    from filter_benchmark import benchmark_cluster
    from worker_scaling import login
    from memory_acceptance import ports
    with benchmark_cluster(ports(),"cpu",False,image_blocks=2048,restart=True) as cluster:
        root,admin,cg,mask,url,unit=cluster
        with login(url,"alice") as alice:
            size=check(url,(admin,alice))
        publish(output,["检查阶段","结果"],[["写满","8 MiB"],["普通账号审批","已拒绝"],
            ["管理员批准",str(size)+" MiB"],["原有成品","逐字节一致"],["重复上传","同一作业"]])


def waitgraph(runtime, output):
    from collections import Counter
    from deadlock import wait_cycle
    held = {"甲": Counter(upload=1), "乙": Counter(registration=1)}
    waiting = {"甲": "registration"}
    rows = []

    def verify(label, edges, expected):
        cycle = wait_cycle(Counter(), held, waiting)
        if cycle != expected:
            raise AssertionError((label, cycle))
        rows.append([label, edges, " → ".join(cycle) or "可继续"])

    verify("单向等待", "甲 → 乙", [])
    waiting["乙"] = "upload"
    verify("互相等待", "甲 → 乙，乙 → 甲", ["甲", "乙", "甲"])
    held["丙"] = Counter(upload=1)
    verify("丙可释放另一通道", "甲 → 乙，乙 → 甲或丙", [])
    publish(output, ["场景", "等待关系", "检测结果"], rows)


def _contention(output, avoid):
    from threading import Event, Thread
    from deadlock import Deadlock, upload_gates
    lane, register = upload_gates(1, avoid=avoid)
    manager = lane.manager
    reverse = manager.gate("registration", {"upload": 1, "registration": 1})
    rows, commits, errors = [], [], []
    first, second = Event(), Event()

    def require(ok, message):
        if not ok:
            raise AssertionError(message)

    def waiting(thread, resource):
        with manager.changed:
            require(manager.changed.wait_for(
                lambda: manager.waiting.get(thread) == resource, timeout=4), "未观察到等待")

    allocations = []
    def capture(row):
        with manager.changed:
            rows.append(row)
            allocations.append({resource: thread.name for thread, held in manager.held.items()
                                for resource, count in held.items() if count})

    def a():
        with lane:
            capture(["甲", "取得上传通道"])
            first.set()
            if avoid:
                waiting(tb, "registration")
                require(manager.available["registration"] == 1 and manager.avoided == 1,
                        "未回退不安全分配")
                capture(["乙", "登记锁空闲，但分配后双方均无法完成，暂缓申请"])
            else:
                require(second.wait(4), "乙未持锁")
            with register:
                commits.append("甲")
                capture(["甲", "取得登记锁，完成并释放"])

    def b():
        require(first.wait(4), "甲未取得通道")
        try:
            with reverse:
                if not avoid:
                    capture(["乙", "取得登记锁"])
                    second.set()
                    waiting(ta, "registration")
                    capture(["甲", "等待乙的登记锁"])
                try:
                    with lane:
                        commits.append("乙")
                        capture(["乙", "取得两项资源，完成并释放"])
                except Deadlock as error:
                    capture(["乙", "等待上传通道，检测到 " + " → ".join(error.cycle) + "，回退并释放登记锁"])
                    raise
        except Deadlock as error:
            require(not avoid and error.cycle == ["甲", "乙", "甲"], str(error))
            with lane, register:
                commits.append("乙")
                capture(["乙", "按通道、登记锁的顺序重试成功"])

    def checked(fn):
        try:
            fn()
        except Exception as error:
            errors.append(error)

    ta, tb = [Thread(target=checked, args=(fn,), name=name, daemon=True)
              for fn, name in ((a, "甲"), (b, "乙"))]
    ta.start()
    tb.start()
    for thread in (ta, tb):
        thread.join(6)
        require(not thread.is_alive(), "等待未解除")
    if errors:
        raise errors[0]
    require(commits == ["甲", "乙"], "提交次序或次数异常")
    require(manager.available == manager.capacity and not manager.held and not manager.waiting
            and not manager.victims and not manager.maximum, "资源未归还")
    require(manager.recovered == int(not avoid) and manager.avoided == int(avoid), "干预次数异常")
    rows.append(["安全序列" if avoid else "完成顺序", " → ".join(commits)])
    rows.append(["剩余资源", "上传通道 1 / 1，登记锁 1 / 1"])
    publish(output, ["请求", "执行过程"], rows, avoided=manager.avoided, recovered=manager.recovered, allocations=allocations)


def banker(runtime, output):
    _contention(output, True)


def deadlock(runtime, output):
    _contention(output, False)


EXTRA = {fn.__name__: fn for fn in (
    banker, waitgraph, deadlock,
    virtual, pool, lru, cache, memory, integrity, backup, crash, routing, quota,
    resume, verify, upload, instance_snapshot, resources, hardware, fallback, oom, services,
    modes, ownership, capacity,
)}
