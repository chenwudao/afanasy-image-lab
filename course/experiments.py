"""Isolated course experiments. Only observations are serialized for replay."""
import hashlib
import json
import os
import resource
import subprocess
import time
import zlib

from image_store import fs, names, read
from preset_archive import write_record


def page_run(policy, capacity, trace, load, store):
    frames = [None] * capacity
    table, recent, dirty, referenced = {}, [], set(), set()
    hand = faults = writes = 0
    steps = []
    visits = {}
    for i, page in enumerate(trace):
        hit = page in table
        victim = None
        if not hit:
            faults += 1
            if len(table) == capacity:
                if policy == "OPT":
                    victim = max(recent, key=lambda p: trace.index(p, i) if p in trace[i:] else len(trace))
                elif policy == "Clock":
                    while recent[hand] in referenced:
                        referenced.remove(recent[hand])
                        hand = (hand+1) % capacity
                    victim = recent[hand]
                    recent[hand] = page
                    hand = (hand+1) % capacity
                else:
                    victim = recent[0]
                slot = table.pop(victim)
                if victim in dirty:
                    store(victim, frames[slot])
                    dirty.remove(victim)
                    writes += 1
                if policy != "Clock":
                    recent.remove(victim)
            else:
                slot = len(table)
            if len(recent) < capacity:
                recent.append(page)
            table[page] = slot
            frames[slot] = bytearray(load(page))
        if policy == "LRU":
            recent.remove(page)
            recent.append(page)
        if policy == "Clock":
            referenced.add(page)
        # Each visit inverts a disjoint stripe of this image page.
        offset = visits.get(page, 0)
        stride = trace.count(page)
        visits[page] = offset+1
        data = frames[table[page]]
        data[offset::stride] = bytes(255-x for x in data[offset::stride])
        dirty.add(page)
        steps.append(dict(page=page, hit=hit, victim=victim, writes=writes,
                          frames=[next((p for p in table if table[p]==s), None) for s in range(capacity)]))
    for p in dirty:
        store(p, frames[table[p]])
    return steps, faults, writes, len(dirty)


def contention_trial(avoid, pairs, percent):
    """Two persistent workers, one lane, one registration lock, one commit per request."""
    from threading import Barrier, Event, Thread
    from deadlock import Deadlock, upload_gates
    lane, register = upload_gates(1, avoid=avoid)
    manager = lane.manager
    reverse = manager.gate("registration", {"upload": 1, "registration": 1})
    ready = [Event() for _ in range(pairs)]
    survivor = [Event() for _ in range(pairs)]
    barrier = Barrier(2, timeout=5)
    completed, errors, latencies = set(), [], []
    retries = [0, 0]

    def commit(key, start):
        latencies.append((time.perf_counter_ns()-start)/1e6)
        if key in completed:
            raise AssertionError("重复提交")
        completed.add(key)

    def worker(index):
        try:
            for i in range(pairs):
                barrier.wait()
                collide = (i+1)*percent//100 != i*percent//100
                key = (index, i)
                start = time.perf_counter_ns()
                try:
                    if not collide:
                        with lane, register:
                            commit(key, start)
                    elif index == 0:
                        with lane:
                            ready[i].set()
                            # Make both policies see the same conflicting request.
                            with manager.changed:
                                if not manager.changed.wait_for(lambda: workers[1] in manager.waiting, 4):
                                    raise RuntimeError("未观察到竞争请求")
                            with register:
                                commit(key, start)
                    else:
                        if not ready[i].wait(4):
                            raise RuntimeError("通道未就绪")
                        with reverse, lane:
                            commit(key, start)
                except Deadlock:
                    retries[index] += 1
                    # Do not reclaim the released unit ahead of the survivor.
                    if not survivor[i].wait(4):
                        raise RuntimeError("回退后另一请求未完成")
                    with lane, register:
                        commit(key, start)
                else:
                    survivor[i].set()
        except Exception as exc:
            errors.append(exc)
            barrier.abort()

    workers = [Thread(target=worker, args=(i,), daemon=True) for i in range(2)]
    begin = time.perf_counter()
    for t in workers:
        t.start()
    for t in workers:
        t.join(15)
    duration = time.perf_counter()-begin
    if errors:
        raise errors[0]
    if any(t.is_alive() for t in workers) or len(completed)!=2*pairs:
        raise RuntimeError("请求未全部完成")
    if manager.available != manager.capacity or manager.held or manager.waiting or manager.victims:
        raise RuntimeError("资源未归还")
    count = pairs*percent//100
    if (manager.avoided, manager.recovered, sum(retries)) != ((count,0,0) if avoid else (0,count,count)):
        raise RuntimeError("干预次数不符")
    latencies.sort()
    return ["银行家" if avoid else "检测回退", percent, len(completed),
            round(len(completed)/duration, 1), round(latencies[(95*len(latencies)-1)//100], 4),
            manager.avoided, manager.recovered, sum(retries)]


def experiment(key, runtime, output, progress, done):
    import integration as cluster
    from photo_set import photo
    import cv2
    opts = json.loads((output/"options.json").read_text())
    rows = []
    started = time.monotonic()
    cluster.runtime = runtime
    os.environ["IMAGE_LAB_ROOT"] = str(runtime)

    def publish(columns, cells, **details):
        usage = resource.getrusage(resource.RUSAGE_SELF)
        rows.append(dict(cells=cells, ms=round((time.monotonic()-started)*1000),
                         rss=round(usage.ru_maxrss/1024, 1), **details))
        write_record(output/"evidence.json", dict(kind=key, columns=columns, rows=rows))

    if key == "contention":
        pairs = opts.get("pairs",24)
        for i, percent in enumerate((0,50,100)):
            for avoid in ((True,False) if (i+opts.get("round",1))%2 else (False,True)):
                progress("银行家" if avoid else "检测回退", f"反向申请 {percent}%")
                cells = contention_trial(avoid, pairs, percent)
                publish(["策略","反向申请 %","完成请求","请求/秒","申请 P95 ms","暂缓","解除","重试"], cells)
    elif key in ("paging", "blocks"):
        fs("init", 1024)
        image = cv2.cvtColor(photo(0, 256, 128), cv2.COLOR_BGR2GRAY).tobytes()
        if key == "paging":
            capacity = opts.get("frames", 3)
            trace = [0,1,2,0,3,1,0,4,2,3,0,5,6,0,7,1,2,4,6,7,0,1]
            def store(p, data):
                fs("put", "/page"+str(p), data=data)
            def load(p):
                return fs("read", "/page"+str(p))
            local = [0,1,2,0,1,3,0,1,2,3,4,3,2,1,0,4,5,6,7,5,6,7]
            for pattern, trace in (("跨页", trace), ("局部", local)):
                for policy in ("FIFO","LRU","Clock","OPT"):
                    progress(policy, "·", capacity, "个页框")
                    for p in range(8):
                        store(p, image[p*4096:(p+1)*4096])
                    start = time.monotonic()
                    steps, faults, writes, flush = page_run(policy, capacity, trace, load, store)
                    ms = round((time.monotonic()-start)*1000, 2)
                    if b"".join(map(load, range(8))) != bytes(255-x for x in image):
                        raise ValueError("反色像素不一致")
                    publish(["算法","页框","缺页 / 调入","缺页率","淘汰写回","末次刷回","含 CLI 耗时 ms"],
                            [pattern+" · "+policy,capacity,faults,f"{faults/len(trace):.1%}",writes,flush,ms], steps=steps)
        else:
            capacity = opts.get("blocks", 2)
            blocks = {c:image[i*4096:i*4096+4092] for i,c in enumerate("ABCD")}
            for c,data in blocks.items():
                fs("put", "/"+c, data=data)
            for trace in ("AABACABACABDDDCA", "ABCDABCDABCDABCD"):
                for policy in ("lru","fifo","clock"):
                    progress(policy, trace)
                    env = dict(os.environ, IMAGE_LAB_CACHE_POLICY=policy, IMAGE_LAB_CACHE_BLOCKS=str(capacity))
                    start = time.monotonic()
                    stats = json.loads(subprocess.check_output(["af-image-fs","trace",*("/"+c for c in trace)],env=env))
                    ms = round((time.monotonic()-start)*1000, 2)
                    hits = stats["hits"]
                    if hits + stats["data_preads"] != len(trace) or stats["crc32"] != zlib.crc32(b"".join(blocks[c] for c in trace)):
                        raise ValueError("读取计数或数据校验失败")
                    publish(["策略","块数","访问串","命中","命中率","数据 pread","含 CLI 耗时 ms"],
                            [policy.upper(),capacity,trace,hits,f"{hits/len(trace):.1%}",stats["data_preads"],ms])
    elif key == "snapshot":
        from image_job import submit_encoded
        cluster.start(image_blocks=opts.get("sizeMiB",32)*256)
        job, finished = submit_encoded(cv2.imencode(".png",photo(0,128,128))[1].tobytes(),"invert",side=64)
        cluster.until("成品", lambda: done(job))
        digest = hashlib.sha256(read(finished,"result.png")).hexdigest()
        active, directory = submit_encoded(cv2.imencode(".png",photo(1,192,128))[1].tobytes(),
                                           "invert",side=64,delay_ms=4000)
        cluster.until("四块提交",lambda: all(f"tile-{i}.rgb" in names(directory) for i in range(4)))
        backup, target = runtime/"backup.img", runtime/"restored"
        target.mkdir()
        columns = ["阶段","耗时 ms","检查结果"]
        for name,args in [("备份",("backup",backup)),("恢复",("restore",backup,target))]:
            progress(name)
            t = time.monotonic()
            fs(*args)
            elapsed = round((time.monotonic()-t)*1000,2)
            if name=="备份" and done(active):
                raise ValueError("错过在途备份时点")
            publish(columns,[name,elapsed,f"{backup.stat().st_size//1048576} MiB"])
        files = set(names(directory,root=target))
        if ({f"tile-{i}.rgb" for i in range(4)} != {n for n in files if n.startswith("tile-") and n.endswith(".rgb") and ".attempt-" not in n}
                or "result.png" in files or not {"manifest","source.rgb"} <= files
                or hashlib.sha256(read(finished,"result.png",root=target)).hexdigest()!=digest):
            raise ValueError("恢复内容不一致")
        cluster.until("原作业续跑",lambda: done(active))
        publish(columns,["校验","—","快照 4/6 · 原作业 6/6 · PNG SHA-256 一致"],digest=digest)
    elif key == "restart":
        from crash_acceptance import check_crashes
        labels = {"computing":"计算中","before-confirm":"确认前","before-stitch":"拼图前"}
        def record(point, saved, elapsed):
            if saved is None:
                progress(labels[point],"· 等待隔离服务器到达中断点")
            else:
                publish(["中断点","保留","重算","恢复 ms","像素差异"],
                        [labels[point],len(saved),9-len(saved),elapsed,0], saved=saved)
        point = opts.get("point","all")
        check_crashes(runtime, cluster.start, cluster.shutdown, cluster.launch, cluster.processes,
                      cluster.events, cluster.until, done, list(labels) if point=="all" else [point], record)


def summaries(matrix, events):
    """Aggregate final per-round measurements, never intermediate evidence snapshots."""
    from statistics import median
    final = {e["id"]:e["evidence"] for e in events if "evidence" in e}
    passed = {e["id"] for e in events if e["state"]=="passed"}
    groups = {}
    for check in matrix["checks"]:
        if check["id"] not in passed or check["id"] not in final:
            continue
        data = final[check["id"]]
        for row in data["rows"]:
            c = row["cells"]
            kind = matrix["core"]
            if kind == "snapshot" and not isinstance(c[1], (int,float)):
                continue
            label, indices = {
                "paging": (c[0], [2,4,6]),
                "blocks": (f"{c[2]} · {c[0]}", [3,5,6]),
                "snapshot": (f"{c[2]} · {c[0]}", [1]),
                "restart": (c[0], [1,2,3]),
                "contention": (f"{c[1]}% · {c[0]}", [3,4,5,6,7])
            }[kind]
            metrics = groups.setdefault(label,{})
            for i in indices:
                metrics.setdefault(data["columns"][i], []).append(c[i])
    return [dict(label=label, rounds=len(next(iter(values.values()))),
                 metrics={k:round(median(v),4) for k,v in values.items()}) for label,values in groups.items()]
