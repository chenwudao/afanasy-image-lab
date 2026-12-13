"""Draw time and memory for every fixed Gaussian configuration, marking each frontier."""

import argparse
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
from matplotlib import font_manager, pyplot as plt
from matplotlib.colors import LinearSegmentedColormap, LogNorm, Normalize
import numpy as np


def draw(source, output):
    rows = [r for r in json.loads(source.read_text())["summary"] if r["operation"] == "gaussian"]
    assert len({(r["sha256"], r["width"], r["height"]) for r in rows}) == 1
    data = {(r["workers"], r["side"]): r for r in rows}
    sides = sorted({s for _, s in data})
    workers = sorted({w for w, _ in data})
    windows_font = Path("C:/Windows/Fonts/msyh.ttc")
    if windows_font.exists():
        font_manager.fontManager.addfont(str(windows_font))
    plt.rcParams["font.family"] = ["Microsoft YaHei" if windows_font.exists() else "Noto Sans CJK SC"]
    ink, green = "#142e37", "#007865"
    fig, axes = plt.subplots(1, 2, figsize=(11.4, 5.9))
    fig.subplots_adjust(top=0.685, bottom=0.24, left=0.09, right=0.973, wspace=0.16)
    fig.text(0.041, 0.905, "分块与并发如何影响单张高斯模糊", size=21, weight="bold", color=ink)
    fig.text(
        0.043,
        0.833,
        "769 × 641 像素   /   每组 3 轮   /   2 个逻辑 CPU   /   768 MiB 上限   /   颜色越深，数值越大",
        size=11,
        color="#44606a",
    )
    for ax, title, key, color in zip(
        axes,
        ["上传到下载 · 中位秒数", "服务组内存 · 三轮最高 MiB"],
        ["wall_s", "peak_mib"],
        ["#046c64", "#25557f"],
    ):
        values = np.array([[data[w, s][key] for w in workers] for s in sides])
        norm = (
            LogNorm(values.min(), values.max())
            if key == "wall_s"
            else Normalize(values.min(), values.max())
        )
        ax.imshow(
            values,
            aspect="auto",
            norm=norm,
            cmap=LinearSegmentedColormap.from_list(key, ["#ecf5f6", color]),
        )
        ax.set_title(title, loc="left", color=ink, fontsize=14, pad=13)
        ax.set_yticks(range(len(sides)), labels=sides)
        ax.set_xticks(range(len(workers)), labels=[f"{w} 端" for w in workers])
        ax.tick_params(length=0, labelcolor=ink, pad=8, labelsize=11)
        for spine in ax.spines.values():
            spine.set_visible(False)
        for i, s in enumerate(sides):
            for j, w in enumerate(workers):
                value = values[i, j]
                text = f"{value:.2f}" if key == "wall_s" else f"{value:.1f}"
                fg = "#ffffff" if norm(value) > 0.58 else ink
                ax.text(j, i, text, ha="center", va="center", color=fg, fontsize=15)
                if data[w, s]["latency_memory"]:
                    ax.scatter(j + 0.355, i - 0.305, s=27, c=fg)
        for j in range(1, len(workers)):
            ax.axvline(j - 0.5, color="white", lw=3)
        for i in range(1, len(sides)):
            ax.axhline(i - 0.5, color="white", lw=3)
    fig.text(
        0.042,
        0.096,
        "纵轴为块边长（像素）。圆点表示在本组中没有其他配置能同时改善耗时与内存，或改善一项且另一项持平。",
        size=10.5,
        color=green,
    )
    fig.text(
        0.042,
        0.046,
        "1024 边长只产生 1 块，512 边长产生 4 块，256 边长产生 12 块。小于轮间波动的差异不宜据此排名。",
        size=10.5,
        color=ink,
    )
    fig.savefig(output, dpi=150)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    draw(args.source, args.output)
