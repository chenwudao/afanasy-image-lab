"""Compare only complete, verified groups under the requested business constraints."""
from statistics import median


def analyse(matrix, trials):
    options = matrix["execution"]
    goal = matrix["objective"]
    groups = []
    for row in matrix["rows"]:
        rounds = [t for t in trials if t["id"] == row["id"] and t["status"] == "passed"]
        reasons = []
        group = dict(id=row["id"], rounds=len(rounds), reasons=reasons, settings=row["settings"])
        groups.append(group)
        if len(rounds) != options["repetitions"]:
            reasons.append("有效轮次不足")
        if not rounds:
            continue
        if not options["verifyPixels"] or any(t["pixelErrors"] != 0 for t in rounds):
            reasons.append("未通过逐像素校验")
        if row["fault"]["delayMs"]:
            reasons.append("包含观察延时")
        for key in ("throughput", "p95", "memory", "cpu", "wait", "urgentWait", "completion"):
            values = [t[key] for t in rounds if t[key] is not None]
            group[key] = round(median(values), 3) if values else None
        rates = [t["throughput"] for t in rounds]
        group["range"] = [min(rates), max(rates)]
        # Bounds apply to each round, ranking uses medians.
        for key, limit in goal["constraints"].items():
            if any(t[key] is None or (t[key] < limit if key == "throughput" else t[key] > limit)
                   for t in rounds):
                reasons.append(f"{key} 未满足 {limit}")
    valid = [g for g in groups if not g["reasons"]]
    result = dict(groups=groups, recommendation=None)
    if not valid:
        return dict(result, note="没有满足全部约束的完整配置。请检查各组原因。")
    if any(row["workload"] != matrix["rows"][0]["workload"] for row in matrix["rows"]):
        return dict(result, note="各组工作负载不同，不能据此选择正式参数。")
    best = max(g["throughput"] for g in valid)
    for g in valid:
        g["relative"] = round(g["throughput"] / best, 4)
    mode = goal["primary"]
    if mode == "balanced":
        valid = [g for g in valid if g["throughput"] >= goal["threshold"] * best]
    if mode in ("balanced", "eco"):
        winner = min(valid, key=lambda g: (g["memory"], g["cpu"], g["p95"]))
    elif mode == "latency":
        winner = min(valid, key=lambda g: (g["p95"], -g["throughput"]))
    else:
        winner = min(valid, key=lambda g: (-g["throughput"], g["p95"]))
    note = (f"在本次已测试配置范围内，方案 {winner['id']} 的吞吐为有效最高值的 "
            f"{winner['relative']:.1%}，峰值内存中位数 {winner['memory']} MiB。")
    return dict(result, recommendation=winner["id"], note=note)
