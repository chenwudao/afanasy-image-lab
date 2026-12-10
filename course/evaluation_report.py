"""Render paired native experiment JSON as a self-contained Chinese Markdown report."""
import argparse
import json
import math
from pathlib import Path


def cell(value):
    if value is None:
        return "—"
    if isinstance(value, float):
        return f"{value:.4f}".rstrip("0").rstrip(".")
    return str(value).replace("|", r"\|").replace("\n", " ")


def table(headings, rows):
    return ["| " + " | ".join(map(cell, row)) + " |"
            for row in [headings, ["---"] * len(headings), *rows]]


def chart(labels, values, title, unit):
    if not values or any(x is None or x < 0 or not math.isfinite(x) for x in values):
        return []
    ticks = ", ".join(f'"{label}"' for label in labels)
    numbers = ", ".join(f"{value:.4f}" for value in values)
    return ["", "```mermaid", "xychart-beta", f'    title "{title}"', f"    x-axis [{ticks}]",
            f'    y-axis "{unit}" 0 --> {max(1, math.ceil(max(values) * 1.05))}',
            f"    bar [{numbers}]", "```"]


def workload(trials, comparisons):
    rows, groups = [], {}
    counts = {"granularity-one": 1, "granularity-four": 4, "granularity-sixteen": 16}
    for t in trials:
        stats = t["summary"]
        jobs = t["jobs"]
        rows.append([t["round"], t["case"], t.get("label", t["policy"]), t["workers"],
                     sum(j["status"] == "done" for j in jobs), len(jobs), stats["batch_makespan_ms"],
                     stats["megapixels_per_second"], "通过" if t["ok"] else "失败"])
        # Only plot the exact equal-pixel, equal-tile comparison within one round and configuration.
        sides = {j.get("manifest_tile_side") for j in jobs}
        if (t["ok"] and t["case"] in counts and len(jobs) == counts[t["case"]]
                and sum(j["pixels"] for j in jobs) == 262144 and len(sides) == 1 and None not in sides):
            group = (t["round"], t.get("study"), t["policy"], t["workers"], t.get("cache_blocks"),
                     t.get("tile_mode"), sides.pop(), sum(j["tiles"] for j in jobs))
            groups.setdefault(group, {})[len(jobs)] = stats["batch_makespan_ms"]
    lines = table(["轮", "负载", "策略或档位", "执行端", "验证通过作业", "计划作业", "整批 ms", "有效 MPix/s", "判定"], rows)
    for group, batch in groups.items():
        if set(batch) == {1, 4, 16}:
            number, _, policy, workers, _, _, side, tile_count = group
            lines += chart(["1 job", "4 jobs", "16 jobs"], [batch[k] / 1000 for k in (1, 4, 16)],
                           f"块长 {side} · 共 {tile_count} 块 · 第 {number} 轮 · {workers} 执行端 · {policy}", "整批秒数")
            break
    resources = []
    for t in trials:
        storage = t.get("storage_metrics", {})
        memory = t.get("resource_metrics", {})
        if memory or storage:
            io = storage.get("io") or {}
            wait = storage.get("by_mode", {}).get("write", {}).get("total_wait_ns")
            rss = memory.get("peak_rss_kib")
            resources.append([t["round"], t["case"], t["label"], rss / 1024 if rss is not None else None,
                              memory.get("peak_fds"), wait / 1e6 if wait is not None else None,
                              io.get("cache_hits"), io.get("data_preads"), io.get("metadata_preads")])
    if resources:
        lines += ["", "各档使用相同观测设置时，可比较下表的资源成本。", ""]
        lines += table(["轮", "负载", "档位", "采样峰值 RSS MiB", "采样峰值 FD", "写锁累计等待 ms",
                        "缓存命中次数", "数据 pread", "元数据 pread"], resources)
    pairs = [[p["round"], p["case"], p["baseline"], p["variant"], p.get("makespan_speedup"),
              p.get("worker_efficiency"), "通过" if p["paired_ok"] else "失败"]
             for p in comparisons if p.get("study") == "workers"]
    if pairs:
        lines += ["", *table(["轮", "负载", "基线", "对照", "整批加速比", "并行效率", "配对判定"], pairs)]
    return lines


def http_comparison(trials):
    rows, groups = [], {}
    for t in trials:
        for dimension in ("priority", "owner"):
            for name, g in t["groups"].get(dimension, {}).items():
                validated = g["outcomes"].get("validated", 0)
                turnaround = g["user_turnaround_ms"]["median"]
                rows.append([t["round"], t["policy"], dimension, name, validated, g["planned"],
                             g["queue_to_first_dispatch_ms"]["median"], turnaround,
                             "通过" if t["ok"] else "失败"])
                if t["ok"] and dimension == "priority" and turnaround is not None:
                    groups.setdefault(t["round"], {})[(t["policy"], name)] = turnaround
    lines = ["用户总时长从客户端开始上传到下载并校验像素为止。表中等待和总时长取组内中位数。", ""]
    lines += table(["轮", "调度", "分组维度", "分组", "校验通过", "计划作业", "首派等待 ms", "用户总时长 ms", "整轮判定"], rows)
    keys = [(p, g) for p in ("fifo", "priority") for g in ("normal", "high")]
    for number, batch in groups.items():
        if all(k in batch for k in keys):
            lines += chart(["FIFO normal", "FIFO high", "Priority normal", "Priority high"],
                           [batch[k] / 1000 for k in keys], f"双用户按优先级分组 · 第 {number} 轮", "用户总时长中位数（秒）")
            break
    stages = []
    for t in trials:
        for stage in t.get("rate_stages", []):
            w = stage["total"]
            stages.append([t["round"], t["policy"], stage["target_jobs_s"], w["offered_jobs_s"],
                           w["verified_jobs_s"], w["pending_http_start"], w["pending_http_end"],
                           w["ready_tiles_start"], w["ready_tiles_end"], stage["classification"]])
    if stages:
        lines += ["", "各阶段均按实际观测窗口计算吞吐，结束后排空的作业另计。", ""]
        lines += table(["轮", "调度", "计划作业/s", "发起作业/s", "完成校验作业/s", "期初积压作业",
                        "期末积压作业", "期初就绪块", "期末就绪块", "该档判定"], stages)
    return lines


def faults(trials):
    rows, groups = [], {}
    for t in trials:
        m = t["metrics"]
        rows.append([t["round"], t["arm"], m["extra_target_starts"], m["extra_target_computed_pixels"],
                     m["discarded_commits"], m["exit_to_target_ready_ms"], m["peer_turnaround_ms"],
                     m["batch_makespan_ms"]])
        groups.setdefault(t["round"], {})[t["arm"]] = m["extra_target_computed_pixels"]
    lines = ["三组在目标图同样的提交进度进行干预。邻居作业周转从其入队计至成品就绪。无故障组没有退出时刻。", ""]
    lines += table(["轮", "恢复策略", "额外执行块", "额外计算像素", "废弃的已提交块", "退出至成品 ms",
                    "邻居作业周转 ms", "整批 ms"], rows)
    arms = ("no_fault", "tile_retry", "whole_image")
    for number, batch in groups.items():
        if set(batch) == set(arms):
            lines += chart(list(arms), [batch[k] for k in arms], f"同一故障点 · 第 {number} 轮", "额外计算像素")
            break
    return lines


def render(paths):
    lines = ["# 并行图像系统实验记录", "",
             "每一节来自一份原始运行记录。各轮分别列出；图取该文件中首个数据完整、通过校验的配对轮次。"
             "失败或未完成的试验请结合原始 JSON 解读。", ""]
    for path in paths:
        data = json.loads(path.read_text(encoding="utf-8"))
        trials = data["trials"]
        if "target_tiles" in data:
            title, body = "故障恢复", faults(trials)
        elif path.name == "workload-results.json" or any("case" in t for t in trials):
            studies = sorted({t.get("study", "scheduling") for t in trials})
            title = "负载与并行度 · " + " / ".join(studies)
            body = workload(trials, data.get("comparisons", []))
        elif any("groups" in t for t in trials):
            title = "双用户 HTTP · 到达率阶梯" if data.get("settings", {}).get("rates") else "双用户 HTTP · 混合优先级"
            body = http_comparison(trials)
        else:
            raise ValueError(f"{path}: unsupported or empty experiment")
        for policy, estimate in data.get("saturation", {}).items():
            bracket = estimate.get("jobs_per_second_interval")
            text = f"观测到的边界区间为 {bracket[0]}–{bracket[1]} 作业/秒" if bracket else "现有轮次不足以确定边界"
            body += ["", f"{policy} 的持续吞吐界限：{text}。"]
        lines.extend([f"## {title}", "", f"原始记录 `{path.parent.name}/{path.name}`", "", *body, ""])
        if data.get("failure"):
            failure = data["failure"]
            lines.extend([f"实验中断，轮次 {failure.get('round')}，组别 {failure.get('arm')}。"
                          f" {cell(failure.get('reason'))}", ""])
    return "\n".join(lines).rstrip() + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inputs", type=Path, nargs="+", help="workload-results.json, HTTP results.json or fault-ablation.json")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        report = render(args.inputs)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        parser.exit(1, f"{exc}\n")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(report, encoding="utf-8")


if __name__ == "__main__":
    main()
