"""Verify complete P1.5 grids before reporting medians from successful pixel-matched trials."""

import argparse
import gzip
import json
from pathlib import Path
from statistics import median

CORE_COUNTS = (1, 2, 4, 8)
MODES = ("oldwhole", "old", "legacy", "shared", "async", "fast", "whole", "eight")
OPS = ("median", "gaussian", "invert")


def report(folder, checks, out):
    hashes = {}
    all_rows = []
    matrix = []

    def load(path):
        return json.loads(path.read_text())

    def audit(rows):
        for r in rows:
            if (
                r["wrong_pixels"]
                or r["wall_ms"] <= 0
                or hashes.setdefault(r["op"], r["sha256"]) != r["sha256"]
            ):
                raise ValueError("mismatched input or invalid result")
            mask = r["mask"]
            if len(mask.split(",") if isinstance(mask, str) else mask) != r["cores"]:
                raise ValueError("CPU mask mismatch")
        all_rows.extend(rows)

    def add(trials, label, cores, workers, op, reps):
        if sorted(r["rep"] for r in trials) != list(range(reps)):
            raise ValueError((label, cores, workers, op, "bad repetitions"))
        metrics = {
            k: round(median(r[k] for r in trials), 3)
            for k in (
                "wall_ms",
                "cpu_ms",
                "sampled_mib",
                "execution_ms",
                "launch_ms",
                "download_ms",
                "workers_used",
                "png_bytes",
            )
            if k in trials[0]
        }
        if "mean_tile_ms" in trials[0]:
            metrics.update(
                tile_ms={
                    k: round(median(r["mean_tile_ms"][k] for r in trials), 3)
                    for k in trials[0]["mean_tile_ms"]
                }
            )
        matrix.append(dict(series=label, cores=cores, workers=workers, op=op, **metrics))

    for c in CORE_COUNTS:
        affinity = None
        for mode in MODES:
            rows = load(folder / f"{mode}{c}.json")
            assert len(rows) == 36
            for r in rows:
                assert r["cores"] == c and r["workers"] in CORE_COUNTS
                assert r["mode"] == ("fast" if mode == "eight" else mode)
                assert r["tiles"] == (1 if mode in ("whole", "oldwhole") else 8 if mode == "eight" else 4)
                if mode in ("legacy", "shared", "async", "fast", "eight"):
                    assert r["grid"] == ([4, 2] if mode == "eight" else [2, 2])
                if affinity is None:
                    affinity = r["mask"]
                assert r["mask"] == affinity
                r["series"] = mode
            audit(rows)
            for w in CORE_COUNTS:
                for op in OPS:
                    add([r for r in rows if r["op"] == op and r["workers"] == w], mode, c, w, op, 3)
        libs = load(folder / f"libraries{c}.json")
        assert len(libs) == 18
        for r in libs:
            assert r["cores"] == c and ",".join(map(str, r["mask"])) == affinity
            r["series"] = r["mode"]
        audit(libs)
        for mode in ("opencv-warm", "libvips-warm"):
            for op in OPS:
                add([r for r in libs if r["op"] == op and r["mode"] == mode], mode, c, 0, op, 3)
    for series in ("pairs2", "pairs4", "pairs8", "compact4", "diag1", "diag2", "diag4"):
        rows = load(folder / f"{series}.json")
        assert len(rows) == 48
        for r in rows:
            r["series"] = series
        audit(rows)
        for x, y in [(1, 1), (2, 1), (2, 2), (4, 2)]:
            for op in OPS:
                g = [r for r in rows if r["op"] == op and r["grid"] == [x, y]]
                add(g, series + f"-{x}x{y}", rows[0]["cores"], rows[0]["workers"], op, 4)
    recovery = [
        load(checks / (name + ".json"))
        for name in (
            "resident",
            "image-manager",
            "image-render-0",
            "image-web",
            "disconnect",
            "whole-unit",
            "before-publish",
            "after-publish",
            "before-stitch",
        )
    ]
    assert all(
        r["fast"] and r["commits"] == 20 and r["online"] == 4 and not r["pixel_errors"] for r in recovery
    )
    lifecycle = load(checks / "lifecycle.json")
    assert (
        lifecycle["urgent_finished_first"]
        and lifecycle["cancel_terminal"]
        and lifecycle["normal_commits"] == 20
    )
    servers = [load(folder / f"{tag}.json") for tag in ("server", "server8")]
    custom = load(folder / "custom.json")
    for row in custom:
        assert row["grid"] == [3, 2]
    for tag, rows in (
        ("custom", custom),
        ("server", servers[0]["rows"]),
        ("server8", servers[1]["rows"]),
    ):
        for r in rows:
            r.update(series=tag, cores=len(r["mask"].split(",")))
        audit(rows)
    out.mkdir(exist_ok=True, parents=True)
    (out / "p15-summary.json").write_text(
        json.dumps(
            dict(
                matrix=matrix,
                servers=servers,
                custom=custom,
                recovery=recovery,
                lifecycle=lifecycle,
                verified=len(all_rows),
            ),
            indent=2,
        )
        + "\n"
    )
    (out / "p15-trials.json.gz").write_bytes(
        gzip.compress(json.dumps(all_rows, separators=(",", ":")).encode(), mtime=0)
    )
    values = {(r["series"], r["cores"], r["workers"], r["op"]): r["wall_ms"] for r in matrix}
    lines = [
        "# P1.5 CPU 与执行端完整矩阵",
        "",
        "每格为三轮上传至下载耗时中位数，单位为毫秒。粗体表示同核数、同执行端数下，新版四块快于新版整图，未做显著性检验。",
        "",
        "各模式独立启动。尤其是 8 端整图，若部分端首次接单，启动会拉高耗时。请结合[同服务交替配对](../P15_RESULTS.md)判断收益，避免直接用最大的比值估算长期加速。均分、共享、后台、新四块依次加入 2×2 均分、共享输出、后台事务和事件回收。",
        "",
    ]
    for op, name in zip(OPS, ("中值", "高斯", "反色")):
        lines += [
            "## " + name,
            "",
            "| CPU | 执行端 | 原整图 | 原固定四块 | 均分 | 共享 | 后台 | 新四块 | 新整图 | 新八块 | 四块加速比 |",
            "|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
        ]
        for c in CORE_COUNTS:
            for w in CORE_COUNTS:
                times = [values[m, c, w, op] for m in MODES]
                ratio = times[6] / times[5]
                cells = [str(c), str(w)] + [f"{v:.1f}" for v in times] + [f"{ratio:.2f}×"]
                if ratio > 1:
                    cells[-1] = "**" + cells[-1] + "**"
                lines.append("| " + " | ".join(cells) + " |")
        lines.append("")
    (out / "p15-matrix.md").write_text("\n".join(lines) + "\n")
    print(len(all_rows), "correct outputs", len(matrix), "groups")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--checks", type=Path, default=Path("course-runtime/p15"))
    parser.add_argument("--out", type=Path, default=Path("course/results"))
    args = parser.parse_args()
    report(args.folder, args.checks, args.out)
