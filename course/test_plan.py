"""The versioned, declarative plan shared by the admin console and CLI."""
from itertools import combinations, product
from collections import Counter
from copy import deepcopy
import json
import math
import random

import resource_settings as settings
from check_catalog import checks_for, EXPERIMENTS, OPTIONAL, standalone, PRESETS

WORK = dict(dataset="Natural120-v1", users=4, jobsPerUser=3, resolution=[256, 192],
            operation="gaussian", arrival="closed-loop", urgentRatio=.25, seed=42,
            rate=2, thinkMs=0, batchSize=4, periodMs=1000, selection="sequence")
EXEC = dict(repetitions=3, order="rotate", verifyPixels=True, timeout=300,
            sampleMs=100, failure="stop")
GOAL = dict(primary="balanced", threshold=.95, constraints={"pixelErrors": 0})
FAULT = dict(count=0, delayMs=0, afterMs=0)
BUDGETS = {"受限": [2, 512], "标准": [4, 1024], "高性能": [8, 2048]}
BOUNDS = {"users": (1, 32), "jobsPerUser": (1, 120), "seed": (0, 2**31-1),
          "thinkMs": (0, 60000), "periodMs": (1, 60000), "batchSize": (1, 32)}
ENUM = {"dataset": ("Natural120-v1", "Kodak24-v1", "SIPI70-v1"), "operation": ("gray", "invert", "gaussian", "sobel", "median"),
        "arrival": ("closed-loop", "batch", "fixed-rate", "periodic", "random"),
        "selection": ("sequence", "shuffle", "repeat")}
MAX_CONFIGS = 64


def require(ok, message):
    if not ok:
        raise ValueError(message)


def number(n, low, high, name, integer=True):
    require((type(n) is int or (not integer and type(n) is float)) and low <= n <= high,
            f"{name} 需在 {low} 至 {high} 之间" + ("，且为整数" if integer else ""))


def fields(obj, allowed, name):
    require(isinstance(obj, dict), name + " 必须是对象")
    extra = set(obj) - set(allowed)
    require(not extra, name + " 未知字段 " + ", ".join(sorted(extra)))
    return obj


def presets(*, legacy=False):
    base = dict(cpu=4, workers=4, memory=1024, backend="cpu", scheduler="adaptive",
                layout="side", side=128, compute="resident", pipeline="fast", disk=128)
    specs = [
        ("并行计算性能", "增加执行端后，吞吐在哪一档趋于平稳？",
         dict(workers=[1, 2, 4, 8]), {}, {}),
        ("图块粒度优化", "相同输入下，细分图块的收益能否抵消调度开销？",
         dict(side=[64, 128, 256, 512]), dict(resolution=[512, 384]), {}),
        ("负载与容量", "提高到达率后，完成率和尾延迟如何变化？",
         dict(rate=[2, 4, 8, 16]), dict(arrival="fixed-rate", jobsPerUser=6), {}),
        ("调度与公平性", "同一批急件和普通作业，普通作业最长等待多久？",
         dict(scheduler=["fair", "priority", "adaptive"]), dict(arrival="batch"), {}),
        ("内存与缓存", "重复读取同一样本时，缓存容量对内存和时延有何影响？",
         dict(cacheBlocks=[0, 32, 64, 128]), dict(selection="repeat"), {}),
        ("文件系统性能", "相同图像的提交与编码路径如何影响整批耗时？",
         dict(pipeline=["legacy", "shared", "async", "fast"]), {}, {}),
        ("故障与恢复", "中断忙碌计算进程后，哪些图块需要重派？",
         dict(faultCount=[0, 1, 2]), dict(users=2, jobsPerUser=1), dict(delayMs=400)),
        ("自适应资源配置", "固定分块与自动分块在相同预算下表现如何？",
         dict(layout=["side", "auto"]), dict(resolution=[768, 512]), {}),
        ("综合稳定性", "持续混合提交时，中断是否影响其他用户的完成与校验？",
         dict(users=[2, 4, 8]), dict(arrival="periodic", jobsPerUser=5), dict(count=1, delayMs=250)),
        ("用户态虚拟内存", "相同页框数下，哪种算法缺页最少？", {}, dict(users=1, jobsPerUser=1), {}),
        ("文件块缓存对照", "相同访问串下，置换策略如何影响镜像读取？", dict(cache=["lru","fifo","clock"]), dict(users=1, jobsPerUser=1), {}),
        ("在线备份与恢复", "写入期间能否恢复一致的镜像？", {}, dict(users=1, jobsPerUser=1), {}),
        ("服务器崩溃续跑", "不同中断点需要重算哪些块？", {}, dict(users=1, jobsPerUser=1), {}),
        ("死锁策略对照", "竞争加剧时，银行家算法和检测后回退对吞吐量、等待和重试有什么影响？", {}, {}, {}),
    ]
    result = []
    for i, (name, question, sweep, work, fault) in enumerate(specs, 1):
        dataset = {2: "SIPI70-v1", 3: "Kodak24-v1", 5: "Kodak24-v1",
                   6: "SIPI70-v1", 8: "SIPI70-v1"}.get(i, WORK["dataset"])
        plan = dict(version=1, name=name, design="single", base=base.copy(), sweep=sweep,
                    workload={**WORK, **work, "dataset": dataset}, execution=EXEC.copy(), objective=GOAL.copy(),
                    fault={**FAULT, **fault})
        if i >= 10:
            plan["category"] = f"T{i:02}"
        if i == 11:
            plan["base"]["cacheBlocks"] = 2
        item = dict(code=f"T{i:02}", question=question, plan=plan)
        if i >= 10:
            item["core"] = True
            if not legacy:
                item["plan"] = dict(version=1, category=item["code"], name=name, sweep={},
                                    execution=dict(repetitions=3, timeout=300, failure="stop"))
        if i in (3, 4, 8, 9):
            item["baseline"] = deepcopy(plan)
            plan["workload"].pop("operation")
            plan["workload"]["operationWeights"] = dict.fromkeys(ENUM["operation"], 1)
        item["checks"] = checks_for(item["code"]) + [standalone(k) for k in OPTIONAL.get(item["code"], ())]
        result.append(item)
    return result


def mixed_operations(work):
    """Largest remainders, with a separate deterministic stream for ties and ordering."""
    count = work["users"] * work["jobsPerUser"]
    weights = work["operationWeights"]
    active = [op for op in ENUM["operation"] if weights.get(op, 0)]
    total = sum(weights.values())
    rng = random.Random("operations:" + str(work["seed"]))
    rng.shuffle(active)
    amounts = {op: divmod(count * weights[op], total) for op in active}
    sequence = [op for op in active for _ in range(amounts[op][0])]
    ranked = sorted(active, key=lambda op: amounts[op][1], reverse=True)
    sequence.extend(ranked[:count-len(sequence)])
    rng.shuffle(sequence)
    return sequence


def validate_work(w, fault):
    for key, (low, high) in BOUNDS.items():
        number(w[key], low, high, key)
    for key, choices in ENUM.items():
        if key == "operation" and "operationWeights" in w:
            continue
        require(w[key] in choices, "不支持的 " + key)
    if "operationWeights" in w:
        require("assignments" not in w, "混合算子与逐用户安排不能同时使用")
        weights = fields(w["operationWeights"], ENUM["operation"], "算子权重")
        for op, weight in weights.items():
            number(weight, 0, 10000, op+" 权重")
        require(sum(v > 0 for v in weights.values()) >= 2, "混合负载至少需要两个正权重算子")
    number(w["urgentRatio"], 0, 1, "急件比例", False)
    number(w["rate"], .1, 100, "到达率", False)
    size = w["resolution"]
    require(isinstance(size, list) and len(size) == 2, "分辨率需要 [宽, 高]")
    for n in size:
        number(n, 1, 4096, "图像宽高")
    number(fault["count"], 0, 4, "故障次数")
    number(fault["delayMs"], 0, 3000, "观察延时")
    number(fault["afterMs"], 0, 60000, "触发时刻")
    if fault["count"]:
        require(fault["delayMs"] >= 100, "故障测试需至少 100 ms 观察延时，以便核对进程身份")
    jobs = w["users"] * w["jobsPerUser"]
    if "assignments" in w:
        users = w["assignments"]
        require(isinstance(users, list) and len(users) == w["users"], "用户数量与分配表不一致")
        jobs = 0
        for i, batch in enumerate(users):
            require(isinstance(batch, list) and 1 <= len(batch) <= 120, f"client{i} 需要 1 至 120 份作业")
            jobs += len(batch)
            for job in batch:
                fields(job, ("operation", "priority"), "作业")
                require(job.get("operation") in ENUM["operation"], "作业算子无效")
                require(job.get("priority") in ("normal", "high"), "优先级应为普通或急件")
    require(jobs <= 240 and jobs * math.prod(size) <= 96_000_000, "每组最多 240 份作业、9600 万输入像素")
    return jobs


def expand(plan, hardware):
    if isinstance(plan, dict) and plan.get("category") == "special":
        fields(plan, ("category", "special", "name", "version"), "单项计划")
        key = plan.get("special")
        require(isinstance(key, str) and key in PRESETS, "请选择有效的功能验证")
        check = standalone(key)
        require(type(plan.get("version", 1)) is int and plan.get("version", 1) == 1
                and plan.get("name") == check["title"], "请使用原始单项计划")
        return dict(name=check["title"], rows=[], jobs=0, checks=[check], single=True,
                    variables=[], warnings=[], trials=0,
                    execution=dict(failure="stop", repetitions=0, verifyPixels=False))
    fields(plan, ("name", "version", "design", "base", "workload", "execution", "objective",
                  "fault", "sweep", "scenarios", "category", "checks", "experiment"), "计划")
    if "category" in plan:
        require(plan["category"] in ["custom", *(p["code"] for p in presets())], "请选择有效的测试类别")
    available = checks_for(plan.get("category"))
    options = plan.get("experiment", {})
    require(isinstance(options, dict), "实验参数必须是对象")
    spec = EXPERIMENTS.get(available[0]["id"]) if available else None
    fields(options, [spec[0]] if spec else [], "实验参数")
    if spec:
        key, default, *bounds = spec
        value = options.get(key, default)
        if key == "point":
            require(value in spec[1:], "请选择有效的崩溃时点")
        else:
            number(value, *bounds, key)
        available[0]["options"] = {key:value}
    if "checks" in plan:
        available.extend(standalone(k) for k in OPTIONAL.get(plan.get("category"), ()))
    allowed = [check["id"] for check in available]
    selected = plan.get("checks", allowed)
    require(isinstance(selected, list) and len(selected) <= len(allowed)
            and all(isinstance(key, str) and key in allowed for key in selected)
            and len(set(selected)) == len(selected), "功能验证必须属于所选类别且不能重复")
    require(type(plan.get("version")) is int and plan["version"] == 1, "仅支持计划版本 1")
    name = plan.get("name")
    require(isinstance(name, str) and 0 < len(name.strip()) <= 100, "请填写 1 至 100 字的测试名称")
    execution = {**EXEC, **fields(plan.get("execution", {}), EXEC, "执行")}
    number(execution["repetitions"], 1, 10, "轮次")
    number(execution["timeout"], 10, 3600, "每组超时")
    number(execution["sampleMs"], 50, 5000, "采样间隔")
    require(execution["order"] in ("rotate", "fixed", "random"), "未知执行顺序")
    require(execution["failure"] in ("stop", "continue"), "未知失败处理方式")
    require(type(execution["verifyPixels"]) is bool, "verifyPixels 需为布尔值")
    if spec:
        require(selected == allowed, "该预设必须执行核心实验，不能取消或替换")
        require(not plan.get("scenarios") and plan.get("design","single") == "single", "核心实验使用专用对照参数")
        core = available[0]
        key = core["id"]
        if key=="contention":
            require(value%2==0,"竞争轮对数需为偶数")
        repetitions = execution["repetitions"]
        sizes = [16, 32, 64] if key == "snapshot" and "sizeMiB" not in options else [None]
        checks = []
        for rep in range(1, repetitions+1):
            rotation = (rep-1)%len(sizes)
            for size in sizes[rotation:] + sizes[:rotation]:
                config = {"sizeMiB":size} if size else core["options"]
                suffix = f" · {size} MiB" if size else ""
                checks.append(dict(core, source=key, id=f"{key}-{len(checks)+1}", options=config,
                                   rep=rep, timeout=execution["timeout"],
                                   title=f"第 {rep} 轮{suffix} · {core['title']}"))
        count = len(checks)
        return dict(name=name, design="experiment", core=key, rows=[], variables=[], controls=[],
                    checks=checks, warnings=[] if repetitions>=3 else ["不足三轮，仅供试跑。"],
                    interactions=[], trials=count, jobs=0, timeoutSeconds=count*execution["timeout"],
                    execution=execution)
    goal = {**GOAL, **fields(plan.get("objective", {}), GOAL, "目标")}
    require(goal["primary"] in ("eco", "balanced", "performance", "throughput", "latency"), "未知优化目标")
    number(goal["threshold"], .01, 1, "均衡阈值", False)
    for key, val in fields(goal["constraints"], ("pixelErrors", "memory", "p95", "throughput", "wait"), "约束").items():
        number(val, 0, 0 if key == "pixelErrors" else 10**9, key, False)
    system = set(settings.RANGES) | set(settings.VALUES) | {"cpuMode"}
    if "cpuMode" in settings.VALUES:
        system.add("rules")
    base = fields(plan.get("base", {}), system, "系统配置")
    work = {**WORK, **fields(plan.get("workload", {}), set(WORK) | {"assignments","operationWeights"}, "负载")}
    if "operationWeights" in work:
        work.pop("operation")
    fault = {**FAULT, **fields(plan.get("fault", {}), FAULT, "故障")}
    candidates = system | set(WORK) | {"faultCount"}
    sweep = fields(plan.get("sweep", {}), candidates, "对照")
    scenarios = plan.get("scenarios", [])
    design = plan.get("design", "single" if len(sweep) <= 1 else "full")
    require(design in ("single", "full", "scenarios"), "未知对照方式")
    require(design != "single" or len(sweep) <= 1, "单因素测试只允许一个对照变量")
    if design == "scenarios":
        require(not sweep and isinstance(scenarios, list) and 1 <= len(scenarios) <= MAX_CONFIGS,
                "请提供 1 至 64 套指定方案，清空 sweep")
        combos = [fields(item, candidates, "指定方案") for item in scenarios]
    else:
        require(scenarios == [], "指定方案需要选择方案对比模式")
        for k, values in sweep.items():
            require(isinstance(values, list) and 1 <= len(values) <= MAX_CONFIGS, k + " 的候选值不能为空或超过 64 项")
        require(math.prod(map(len, sweep.values())) <= MAX_CONFIGS, "矩阵最多展开 64 组")
        combos = [dict(zip(sweep, values)) for values in product(*sweep.values())]
    warnings = set()
    if "rate" in sweep:
        require(all(x in ("fixed-rate", "random") for x in sweep.get("arrival", [work["arrival"]])),
                "到达率对照仅适用于固定速率或随机到达")
    if "thinkMs" in sweep:
        require(work["arrival"] == "closed-loop", "思考间隔仅适用于闭环到达")
    if {"batchSize", "periodMs"} & set(sweep):
        require(work["arrival"] == "periodic", "批次间隔和规模仅适用于周期到达")
    rows, seen = [], set()
    for pos, override in enumerate(combos, 1):
        m = {**base, **{k: v for k, v in override.items() if k in system}}
        w = {**work, **{k: v for k, v in override.items() if k in WORK}}
        f = dict(fault, count=override.get("faultCount", fault["count"]))
        if "operationWeights" in w:
            require("operation" not in override, "混合负载不能同时对照单个算子")
        if "assignments" in w:
            require(not set(override).intersection({"users", "jobsPerUser", "urgentRatio", "operation"}),
                    "逐作业分配与用户数、每人作业数、急件比例或算子对照冲突，请先改为固定值")
        jobs = validate_work(w, f)
        counts = None
        if "operationWeights" in w:
            counts = dict(Counter(mixed_operations(w)))
            if any(v and op not in counts for op,v in w["operationWeights"].items()):
                warnings.add(f"第 {pos} 组部分算子未分到作业，请增加作业数或调整权重。")
        if override.get("layout") == "auto":
            for key in ("side", "cols", "rows"):
                require(key not in override, "自动分块不能与固定尺寸同时对照")
                m.pop(key, None)
        m = {k: v for k, v in m.items() if v != "auto"}
        mode = m.get("cpuMode", "groups")
        require(mode in ("logical", "groups"), "无效 CPU 模式")
        # Older releases only expose core groups. Constrain the outer affinity
        # to one thread per group when a logical budget is requested there.
        if "cpuMode" not in settings.VALUES:
            if mode == "logical":
                warnings.add("此版启动器只支持每个 CPU 组选一个逻辑 CPU。实际绑定见逐轮记录。")
            m.pop("cpuMode", None)
        require(m.get("memory", 768) <= hardware["available"], "内存预算超过当前可用内存")
        if m.get("backend") == "cuda":
            if "operationWeights" in w:
                ops = [op for op,weight in w["operationWeights"].items() if weight]
            elif "assignments" in w:
                ops = [j["operation"] for batch in w["assignments"] for j in batch]
            else:
                ops = [w["operation"]]
            require(all(op in ("gaussian", "sobel") for op in ops), "CUDA 仅适用于高斯或 Sobel")
        try:
            config = settings.validate(dict(mode="manual", manual=m) if m else settings.AUTO, hardware)
        except (ValueError, TypeError, KeyError) as error:
            reason = {
                "invalid_cpu": "CPU 数量超出可用范围",
                "worker_budget": "内存预算不足以启动这些执行端",
                "cuda_unavailable": "此实例没有可用的 CUDA 后端",
                "invalid_grid": "固定边长和行列网格不能混用，请检查尺寸是否完整",
                "memory_budget": "共享池或解码预算超过内存上限",
                "pool_budget": "用户池不能超过总共享池",
            }.get(str(error), str(error))
            raise ValueError(f"第 {pos} 组系统设置无效 · {reason}") from error
        if "side" in m:
            tiles = math.prod(math.ceil(d / m["side"]) for d in w["resolution"])
            require(tiles <= 128, "单张图超过 128 块，请增大边长")
        elif "cols" in m:
            require(m["cols"] <= w["resolution"][0] and m["rows"] <= w["resolution"][1], "网格超过图片尺寸")
            tiles = m["cols"] * m["rows"]
        else:
            tiles = 1
        mib = math.ceil(jobs * (math.prod(w["resolution"])*12 + (tiles+5)*4096) / 2**20)
        if mib > m.get("disk", 128):
            warnings.add("估计占用超过测试镜像容量，可能提前耗尽空间。")
        if w["arrival"] == "batch" and jobs > 32:
            warnings.add("突发批次超过 32 个客户端线程，部分请求将在客户端等待。")
        if f["delayMs"]:
            warnings.add("观察延时影响测量，仅用于功能与恢复分析，不参与推荐。")
        if jobs == 1 or w["users"] == 1 and w["arrival"] == "closed-loop":
            warnings.add("缺少并发竞争，不能判断调度公平性。")
        urgent = (sum(j["priority"] == "high" for batch in w["assignments"] for j in batch)
                  if "assignments" in w else round(jobs * w["urgentRatio"]))
        if not urgent:
            warnings.add("没有急件，无法验证优先策略。")
        key = json.dumps([config, w, f], sort_keys=True)
        require(key not in seen, f"第 {pos} 组与前一配置重复，请检查候选值")
        seen.add(key)
        values = {**m, **w, "faultCount": f["count"]}
        if "assignments" in w:
            for field in ("assignments", "operation", "urgentRatio", "jobsPerUser"):
                values.pop(field)
        rows.append(dict(id=pos, settings=config, workload=w, fault=f, jobs=jobs, estimatedMiB=mib,
                         values=values))
        if counts is not None:
            rows[-1]["operationCounts"] = counts
    keys = sorted(set().union(*(r["values"] for r in rows)))
    variables = [k for k in keys if any(r["values"].get(k) != rows[0]["values"].get(k) for r in rows)]
    if "workers" in variables and any("layout" not in r["values"] for r in rows):
        warnings.add("自动分块可能改变图块数量，执行端的影响无法单独归因。")
    if "users" in variables or "jobsPerUser" in variables:
        warnings.add("用户数或每人作业数变化会改变总工作量。")
    if set(variables) & {"cache", "cacheBlocks"}:
        warnings.add("重复样本不一定命中同一镜像块，缓存收益需结合实际读取验证。")
    if {"cpu", "resolution"} <= set(variables):
        warnings.add("CPU 与分辨率同时变化，请按相同分辨率比较 CPU 收益。")
    if design == "scenarios" and len(variables) > 1:
        warnings.add("多项参数同时变化，只能比较完整方案。")
    if not execution["verifyPixels"]:
        warnings.add("未逐像素校验，本次不推荐正式配置。")
    reps = execution["repetitions"]
    if reps < 3:
        warnings.add("不足三轮，结果仅供试跑，无法判断稳定性。")
    total = sum(r["jobs"] for r in rows)*reps
    require(total <= 6000 and reps*len(rows) <= 192, "请缩小计划至 192 组次、6000 份作业以内")
    return dict(name=name, design=design, rows=rows, variables=variables,
                checks=[c for c in available if c["id"] in selected],
                controls=[k for k in keys if k not in variables], warnings=sorted(warnings),
                interactions=list(combinations(variables, 2)) if design == "full" else [],
                trials=reps*len(rows), jobs=total, timeoutSeconds=reps*len(rows)*execution["timeout"],
                execution=execution, objective=goal)


def schedule(matrix):
    order = list(matrix["rows"])
    if not order:
        return
    rng = random.Random(order[0]["workload"]["seed"])
    for rep in range(1, matrix["execution"]["repetitions"]+1):
        if matrix["execution"]["order"] == "random":
            rng.shuffle(order)
        for row in order:
            yield rep, row
        if matrix["execution"]["order"] == "rotate":
            order = order[1:] + order[:1]
