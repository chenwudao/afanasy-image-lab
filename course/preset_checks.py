"""Isolated verification worker for one test plan."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import io
import json
import os
from pathlib import Path
import secrets
import signal
import socket
import tempfile
import time

import cv2
import numpy as np

from control import read_events, terminate_attempt
from image_acceptance import serial_reference
from image_job import submit_encoded
from image_store import read
from integration import check_full_image, shutdown, start, until
from preset_archive import write_record
from check_catalog import PRESETS
from core_checks import shares, baseline
DATASET = Path(__file__).resolve().parents[1] / "dataset"


def progress(*values, **kwargs):
    """Publish only explicit, human-readable steps, never the worker log."""
    print(*values, **kwargs)
    root = os.environ.get("IMAGE_LAB_PRESET_ROOT")
    if root:
        with (Path(root)/"steps.jsonl").open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(" ".join(map(str, values))[:320], ensure_ascii=False)+"\n")


def require(condition, description):
    if not condition:
        raise RuntimeError(description)


def sample(index, width, height, suffix=".png"):
    from photo_set import photo
    raster=photo(index,width,height)
    ok, data = cv2.imencode(suffix, raster)
    require(ok, "样图编码失败")
    return data.tobytes()


def done(job):
    import af

    return any(item["id"] == job and "DON" in item.get("state", "").split()
               for item in af.Cmd().getJobList(ids=[job]) or [])


def records(directory, state):
    return [e for e in read_events(directory.name)[1] if e["state"] == state]


def publish(output, columns, rows):
    write_record(output / "evidence.json", dict(columns=columns, rows=rows))


def finished(job, directory, encoded, operation, width, height):
    until("等待作业完成", lambda: done(job))
    count = ((width + 63) // 64) * ((height + 63) // 64)
    commits = Counter(e["tile"] for e in records(directory, "committed"))
    require(commits == Counter(range(count)), "正式图块缺失或有图块被重复提交")
    result = read(directory, "result.png")
    decoded = cv2.imdecode(np.frombuffer(encoded, np.uint8), cv2.IMREAD_COLOR)
    actual = cv2.imdecode(np.frombuffer(result, np.uint8), cv2.IMREAD_UNCHANGED)
    require(np.array_equal(actual, serial_reference(decoded, operation)), "逐像素校验失败")
    return result


def images(runtime, output):
    start(runtime)
    evidence = []
    for index, width, height, suffix, op, label in (
        (0, 384, 256, ".png", "gray", "鹦鹉（等大分块）"),
        (24, 160, 160, ".png", "invert", "雏菊（可见边缘）"),
        (4, 65, 63, ".jpg", "invert", "花窗（1 像素窄边）"),
        (2, 1, 1, ".png", "invert", "单像素"),
    ):
        encoded = sample(index, width, height, suffix)
        job, directory = submit_encoded(encoded, op, delay_ms=900, filename=label)
        result = finished(job, directory, encoded, op, width, height)
        cols, rows = (width+63)//64, (height+63)//64
        edge_w, edge_h = (width-1)%64+1, (height-1)%64+1
        boundary = {r*cols+cols-1 for r in range(rows)} | {(rows-1)*cols+c for c in range(cols)}
        for tile in boundary:
            w = min(64, width-(tile%cols)*64)
            h = min(64, height-(tile//cols)*64)
            require(len(read(directory, f"tile-{tile}.rgb")) == w*h*3, f"边缘图块 {tile} 尺寸不符")
        evidence.append(dict(cells=[label, f"{width}×{height} {suffix[1:].upper()}",
                                    f"{cols} 列 × {rows} 行", f"{edge_w}×{edge_h}", "0"],
                             job=directory.name, tile=cols*rows-1))
        publish(output, ["样图", "尺寸与格式", "分块", "右下块", "差异像素"], evidence)
        progress(f"{width}×{height} {suffix[1:].upper()}，{'灰度' if op == 'gray' else '反色'}"
              f"，{cols*rows} 块，末块 {edge_w}×{edge_h}，0 个像素差异")
        if op == "gray":
            (output / "result.png").write_bytes(result)


def four_active(directory):
    active = {}
    for event in read_events(directory.name)[1]:
        identity = event["tile"], event["attempt"]
        if event["state"] == "started":
            active[identity] = event
        elif event["state"].startswith(("exit-", "signal-")):
            active.pop(identity, None)
    return list(active.values()) if len({e["pid"] for e in active.values()}) == 4 else None


def priority(runtime, output):
    start(runtime)
    encoded = sample(3, 320, 192)
    normal, directory = submit_encoded(encoded, "gray", delay_ms=4000, filename="赛车（普通）")
    initial = until("四个 PID 同时计算普通作业", lambda: four_active(directory), 25)
    progress("普通作业同时运行的四个 PID：" + "、".join(str(e["pid"]) for e in initial))
    singles = [sample(i, 64, 64) for i in (0, 1)]
    high = [submit_encoded(data, "invert", "high", filename=name)
            for data, name in zip(singles, ("鹦鹉（急件 1）", "灯塔（急件 2）"))]
    for (job, path), data in zip(high, singles):
        finished(job, path, data, "invert", 64, 64)
    finished(normal, directory, encoded, "gray", 320, 192)
    group = sorted((e["dispatch_sequence"], label, e["tile"], e["worker"], path.name)
                   for label, path in zip(("普通", "高一", "高二"), [directory, *(item[1] for item in high)])
                   for e in records(path, "dispatched"))
    require([row[1] for row in group[:6]] == ["普通"]*4 + ["高一", "高二"], "实际派发顺序不符")
    require([row[2] for row in group if row[1] == "普通"] == list(range(15)), "普通队列的派发顺序不符")
    require(len(records(directory, "exit-0")) == 15 and not records(directory, "requeued"),
            "普通块未正常退出或发生了重派")
    publish(output, ["实际派发序号", "作业优先级", "图块", "执行端"],
            [dict(cells=[seq, label, tile, worker or "旧日志"], job=key, tile=tile)
             for seq, label, tile, worker, key in group[:6]])
    progress("前六次派发：" + " → ".join(f"{label}块 {tile}" for _, label, tile, _, _ in group[:6]))
    progress("普通块未被抢占，同级按入队顺序。三张成品均与串行参考一致。")


def session_clients(app, *accounts):
    from web import account

    password = secrets.token_urlsafe(20)
    clients = []
    for name, role in accounts:
        account(name, password, role)
        client = app.test_client()
        response = client.post("/api/login", json={"name": name, "password": password},
                               headers={"X-Image-Lab": "1"})
        require(response.status_code == 200, "测试会话登录失败")
        clients.append(client)
    return clients


def recovery(runtime, output):
    from web import create_app

    start(runtime)
    manager, = session_clients(create_app(), ("manager1", "admin"))
    encoded = sample(82, 192, 192)
    evidence = []
    for method, expected_signal in (("管理员接口", signal.SIGTERM), ("Linux 信号", signal.SIGKILL)):
        job, directory = submit_encoded(encoded, "invert", delay_ms=3000, filename=f"{method}故障重派")
        active = until("四个 PID 同时计算", lambda: four_active(directory), 25)
        target = active[0]
        tile, attempt, pid = (target[field] for field in ("tile", "attempt", "pid"))
        if method == "管理员接口":
            response = manager.post(f"/api/jobs/{directory.name}/terminate",
                                    json=dict(tile=tile, attempt=attempt, pid=pid),
                                    headers={"X-Image-Lab": "1"})
            require(response.status_code == 200, f"终止接口返回 {response.status_code}")
        else:
            terminate_attempt(directory.name, tile, attempt, pid, signum=expected_signal)
        progress(f"{method}，已发送终止信号给 PID {pid}（图块 {tile}，第 {attempt} 次）")
        result = finished(job, directory, encoded, "invert", 192, 192)
        exits = records(directory, f"signal-{int(expected_signal)}")
        requeued = records(directory, "requeued")
        new = [e for e in records(directory, "started") if e["tile"] == tile and e["attempt"] > attempt]
        require(any(e["pid"] == pid for e in exits) and [e["tile"] for e in requeued] == [tile]
                and len(new) == 1 and new[0]["pid"] != pid, "终止与重派事件不符")
        unaffected = {e["tile"] for e in active[1:]}
        require(unaffected <= {e["tile"] for e in records(directory, "committed") if e["attempt"] == 1},
                "其他计算进程的图块没有在首次尝试中提交")
        exited = next(e for e in exits if e["pid"] == pid)
        evidence.append(dict(cells=[method, tile, f"{pid} → {new[0]['pid']}",
                                    f"{new[0]['time_ms']-exited['time_ms']} ms", "1 次"],
                             job=directory.name, tile=tile, focus=True))
        publish(output, ["触发方式", "重派图块", "旧 PID → 新 PID", "退出至接手", "正式提交"], evidence)
        progress(f"PID {pid} 退出 → 图块 {tile} 重新入队 → PID {new[0]['pid']} 接手 → 只提交 1 次")
        (output / "result.png").write_bytes(result)


def storage(runtime, output):
    start(runtime, image_blocks=128)
    checker = cv2.imdecode(np.frombuffer(sample(0,64,64), np.uint8), cv2.IMREAD_GRAYSCALE)
    pixels = np.repeat(checker[:, :, None], 3, axis=2).tobytes()
    evidence = []

    def full(_):
        evidence.append(dict(cells=["空间不足", "0 / 1", "成品未发布"]))
        publish(output, ["阶段", "已提交图块", "观察结果"], evidence)
        progress("镜像满时已提交 0 块，成品未发布。")

    progress("正在独立小镜像中保留一个空闲块，等待计算进程返回。")
    job, directory = check_full_image(done, full, pixels=pixels, filename="自然照片（满盘与重启）")
    result = read(directory, "result.png")
    actual = cv2.imdecode(np.frombuffer(result, np.uint8), cv2.IMREAD_GRAYSCALE)
    require(np.array_equal(actual, 255-checker), "自然照片成品像素不符")
    progress("释放空间后提交 1 块并生成 PNG，正在正常关闭并重启。")
    shutdown()
    start(runtime, image_blocks=128)
    until("重启后找回作业", lambda: done(job))
    require(read(directory, "result.png") == result, "重启导出的 PNG 内容不同")
    evidence.extend([dict(cells=["释放空间后重试", "1 / 1", "自然照片反色完成"], job=directory.name),
                     dict(cells=["正常重启后导出", "1 / 1", "两次 PNG 逐字节一致"], job=directory.name)])
    publish(output, ["阶段", "已提交图块", "观察结果"], evidence)
    (output / "result.png").write_bytes(result)
    progress("已从重开的镜像导出同一份 PNG，文件逐字节一致。")


def sessions(runtime, output):
    from web import create_app

    start(runtime)
    alice, bob, manager = session_clients(create_app(), ("user1", "user"), ("user2", "user"), ("manager1", "admin"))
    fixtures = [("鹦鹉.png", 192, 128, sample(0, 192, 128)),
                ("灯塔.png", 128, 192, sample(1, 128, 192))]

    def post_image(client, encoded, name):
        return client.post("/api/jobs", data={"image": (io.BytesIO(encoded), name), "operation": "invert"},
                           headers={"X-Image-Lab": "1"})

    require(post_image(alice, b"not an image", "无效文件.png").status_code == 400 and alice.get("/api/jobs").json == [],
            "无效图片未被拒绝或留下了作业")
    progress("无效文件被拒绝，作业列表没有残留。")

    def upload(client, fixture):
        name, _, _, encoded = fixture
        response = post_image(client, encoded, name)
        require(response.status_code == 201, f"提交失败，HTTP {response.status_code}")
        return response.json

    with ThreadPoolExecutor(max_workers=2) as pool:
        submissions = list(pool.map(upload, (alice, bob), fixtures))
    progress("两个普通账号已通过独立会话提交作业。")
    evidence = [dict(cells=["user1", "无效文件", "拒绝提交", "HTTP 400，作业列表为空"])]
    for index, client in enumerate((alice, bob)):
        own, other = submissions[index], submissions[1 - index]
        require({e["key"] for e in client.get("/api/jobs").json} == {own["key"]}, "作业列表归属错误")
        require(client.get("/api/queue").status_code == 403, "普通账号可以读取管理队列")
        require(client.post(f"/api/jobs/{own['key']}/terminate", json={},
                            headers={"X-Image-Lab": "1"}).status_code == 403, "普通账号可以调用终止接口")
        for suffix in ("", "/events", "/tiles/0", "/download"):
            require(client.get(f"/api/jobs/{other['key']}{suffix}").status_code == 404, "跨账号读取未被拒绝")
        name, width, height, encoded = fixtures[index]
        result = finished(own["id"], runtime / own["key"], encoded, "invert", width, height)
        response = client.get(f"/api/jobs/{own['key']}/download")
        require(response.status_code == 200 and response.data == result, "本人下载结果不正确")
        evidence.append(dict(cells=[("user1", "user2")[index], name, "本人可下载", "跨账号访问 HTTP 404"],
                             job=own["key"]))
    require({e["key"] for e in manager.get("/api/jobs").json} == {job["key"] for job in submissions},
            "管理员未看到两个作业")
    evidence.append(dict(cells=["manager1", "两个作业", "均可查看", "作业总数 2"]))
    publish(output, ["会话", "验证对象", "结果", "实际证据"], evidence)
    progress("两个账号均可下载自己的正确成品，跨账号读取被拒绝，管理员可查看两个作业。")


def load(runtime, output):
    from types import SimpleNamespace
    from workload_benchmark import Job, make_inputs, run_trial

    jobs = [Job(256, 256), Job(128, 64), Job(64, 64, "high", 2500), Job(64, 64, "high", 2500)]
    inputs = make_inputs(runtime, {"mixed": jobs})
    reports = []
    evidence = []
    for workers in (1, 2, 4, 8):
        args = SimpleNamespace(workers=workers, image_blocks=16384, side=64, timeout=90, window_ms=5000)
        policies = ("priority", "sjf") if workers in (2, 8) else ("sjf", "priority")
        for policy in policies:
            progress(f"正在测量 {workers} 执行端，{policy}")
            directory = runtime / f"{workers}-{policy}"
            directory.mkdir()
            report = run_trial(args, directory, jobs, inputs, policy)
            reports.append(dict(report, workers=workers))
            (output / "report.json").write_text(json.dumps(reports, indent=2), encoding="utf-8")
            stats = report["summary"]
            wait = stats["by_priority"]["high"]["first_dispatch_wait_ms"]["median"]
            throughput = stats["jobs_per_second"]
            elapsed = stats["batch_makespan_ms"]
            evidence.append(dict(cells=[workers, "同级短作业" if policy == "sjf" else "同级 FIFO",
                                        f"{elapsed/1000:.2f} 秒" if elapsed is not None else "—",
                                        f"{wait/1000:.2f} 秒" if wait is not None else "—",
                                        f"{throughput:.2f} 作业/秒" if throughput is not None else "—",
                                        "通过" if report["ok"] else "未通过"],
                                 job=next((item.get("job_key") for item in report["jobs"] if item.get("job_key")), None)))
            publish(output, ["执行端", "策略", "整批用时", "高优首派中位数", "吞吐", "校验"], evidence)
            if not report["ok"]:
                states = "、".join(row["status"] for row in report["jobs"])
                detail = report.get("error") or f"作业状态 {states}，同级派发顺序错误 {report['per_job_fifo_violations']} 处"
                progress(f"{workers} 执行端，{policy} 未通过：{detail}。继续下一组。")
                continue
            progress(f"  整批 {stats['batch_makespan_ms']} ms，{stats['jobs_per_second']:.2f} 作业/秒"
                  f"，高优先级首派等待中位数 {wait} ms")
    eligible = sum(report["ok"] for report in reports)
    require(eligible == len(reports), f"八组中通过 {eligible} 组。完整结果见 JSON。")
    progress("八组均通过逐像素校验。每组一轮，结果适合初步对照。")


def joint(runtime, output):
    from mixed_fault_check import exercise
    report = exercise(runtime, 4, 16, True)
    write_record(output / "report.json", report)
    normal = next(j for j in report["jobs"] if j["extra_attempts"])
    urgent = next(j for j in report["jobs"] if j["priority"] == "high")
    publish(output, ["场景", "指标", "实测"], [
        dict(cells=["乙的急件", "首派等待", f'{urgent["first_wait_ms"]} ms'], job=urgent["key"]),
        dict(cells=["甲的故障块", "进程接替", f'{report["old_pid"]} → {report["retry_pid"]}'],
             job=normal["key"], tile=report["retried_tile"], focus=True),
        dict(cells=["已保存内容", "哈希未变", str(report["preserved_hashes"]) + " 块"]),
        dict(cells=["批次结束", "像素一致", str(len(report["jobs"])) + " 张"])])


def competition(runtime, output):
    from competition import trial
    reports, rows = [], []
    for policy, title in [("priority", "严格优先"), ("aging", "等待老化"), ("weighted", "加权轮转")]:
        progress("正在测量", title, flush=True)
        try:
            r = trial(runtime / policy, policy)
        finally:
            shutdown()
        reports.append(r)
        write_record(output / "report.json", reports)
        slow = max((j for j in r["rows"] if not j["urgent"]), key=lambda j: j["wait_ms"])
        rows.append(dict(cells=[title, r["urgent_median_ms"], r["normal_max_ms"],
                                f'{r["late"]}/{r["ordinary"]}', round(r["normal_jain"], 4),
                                r["turnaround_p95_ms"]], job=slow["key"]))
        publish(output, ["策略", "急件首派中位 ms", "普通最长 ms", "等待 ≥ 3 秒", "普通 Jain", "周转 P95 ms"], rows)


CHECKS = dict(baseline=baseline, shares=shares, images=images, priority=priority, recovery=recovery, storage=storage, sessions=sessions,
              load=load, joint=joint, competition=competition)


from check_catalog import EXPERIMENTS
from experiments import experiment
CHECKS.update(dict.fromkeys(EXPERIMENTS, experiment))
from special_checks import EXTRA
CHECKS.update(EXTRA)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("preset", choices=CHECKS)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)

    def interrupted(*_):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, interrupted)
    socket.setdefaulttimeout(5)
    os.environ.pop("IMAGE_LAB_AUTH_DB", None)
    if args.preset in ("competition", "joint", "baseline", "shares"):
        for name in list(os.environ):
            if name.startswith(("TILEFLOW_", "IMAGE_LAB_")):
                del os.environ[name]
        os.environ.update(IMAGE_LAB_TILE_SIDE="64", IMAGE_LAB_BACKEND="cpu")
    os.environ["IMAGE_LAB_SCHEDULER"] = "priority"
    os.environ["IMAGE_LAB_DEMO_DELAY_MS"] = "0"
    os.environ["IMAGE_LAB_PRESET_ROOT"] = str(output)
    base_env = os.environ.copy()
    runtime = Path(tempfile.mkdtemp(prefix="cluster-", dir=output))
    started = time.monotonic()
    import threading
    import integration
    from memory_manager import memory_sample
    stop_sampling=threading.Event()
    points=[]
    def monitor():
        last_flush=0
        previous={}
        clock_ticks=os.sysconf("SC_CLK_TCK")
        while not stop_sampling.is_set():
            pids=[p.pid for p in list(integration.processes) if p.poll() is None]
            pids.append(os.getpid())
            if pids:
                mem=memory_sample(pids)
                if "pss" in mem:
                    now=time.monotonic()
                    point=dict(ms=round((now-started)*1000), mib=round(mem["pss"]/1048576,2))
                    # Keep the full process list at lower frequency than short PSS samples.
                    if not previous or now-last_flush >= .75:
                        rows=[]
                        snapshot={}
                        for row in mem["process_rows"]:
                            ident=(row["pid"],row["started"])
                            snapshot[ident]=(now,row["ticks"])
                            prior=previous.get(ident)
                            cpu=round(100*(row["ticks"]-prior[1])/clock_ticks/(now-prior[0]),1) if prior else None
                            rows.append(dict(pid=row["pid"],name=row["name"],pss=row["pss"],cpu_pct=cpu))
                        previous=snapshot
                        point["processes"]=rows
                        if any(r["cpu_pct"] is not None for r in rows):
                            point["cpuPct"]=round(sum(r["cpu_pct"] or 0 for r in rows),1)
                    points.append(point)
                    if time.monotonic()-last_flush >= .75:
                        write_record(output/"pss.json", points)
                        last_flush=time.monotonic()
            stop_sampling.wait(.02 if args.preset in ("paging","blocks") else .4)
    sampler=threading.Thread(target=monitor,daemon=True)
    sampler.start()
    status = "failed"
    try:
        if args.preset in EXPERIMENTS:
            experiment(args.preset, runtime, output, progress, done)
        else:
            CHECKS[args.preset](runtime, output)
        # Keep algorithm measurements separate from the companion photo run.
        # Real job traces take precedence when the check already submitted images.
        if not (output/"jobs").is_dir():
            shutdown()
            os.environ.clear()
            os.environ.update(base_env)
            os.environ["IMAGE_LAB_TILE_SIDE"]="64"
            photo_root = output/"photo-workload"
            photo_root.mkdir()
            progress("独立照片作业开始，单独核对图块和像素，不计入算法指标")
            start(photo_root, workers=2)
            encoded = sample(0, 256, 128, ".png")
            job, directory = submit_encoded(encoded, "invert", side=64, delay_ms=200, filename="鹦鹉（独立照片验证）")
            finished(job, directory, encoded, "invert", 256, 128)
            progress("独立照片作业完成，8 个图块各提交一次，成品逐像素一致")
        status = "passed"
    except Exception as error:
        print(f"验证失败：{error}", flush=True)
        raise
    finally:
        stop_sampling.set()
        sampler.join()
        if points:
            write_record(output/"pss.json",points)
        shutdown()
        write_record(output / "status.json", dict(status=status, elapsed_s=round(time.monotonic()-started, 3)))


if __name__ == "__main__":
    main()
