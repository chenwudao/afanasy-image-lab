"""Validate P0 comparison runs by image SHA, trial and CPU mask before aggregation."""

import argparse
import json
from pathlib import Path
from statistics import median

CASES = [(257, "invert"), (769, "invert"), (769, "gaussian"), (2048, "invert")]


def collect(root):
    trials = {}
    summary = {}
    inputs = {}
    masks = {}

    def load(label):
        return json.loads((root / (label + ".json")).read_text())

    for n in (1, 2, 4, 8):
        for mode in ("before", "final-isolated", "final-resident"):
            label = f"{mode}{n}"
            trials[label] = load(label)
            assert all(t["workers"] == n for t in trials[label])
            masks.setdefault(n, trials[label][0]["mask"])
            assert all(t["mask"] == masks[n] for t in trials[label])
    for label in (
        "pngcompact",
        "pngauto",
        "pngfast",
        "pngstore",
        "tiled-resident",
        "tiled-isolated",
        "warm",
        "fixed-ref",
        "fixed-png",
        "fixed-io",
        "fixed-resident",
    ):
        trials[label] = load(label)
        if label.startswith("fixed-"):
            assert all(t["tiles"] == 1 and t["mask"] == masks[4] for t in trials[label])
    libs = load("lib")
    for mode in ("opencv", "opencv-warm", "libvips"):
        trials[mode] = [t for t in libs if t["mode"] == mode]
    for label, rows in trials.items():
        cases = CASES[:-1] if label.startswith("tiled") else CASES
        assert len(rows) == 3 * len(cases)
        stats = {}
        for width, op in cases:
            group = [t for t in rows if (t["w"], t["op"]) == (width, op)]
            assert sorted(t["rep"] for t in group) == [0, 1, 2]
            for t in group:
                assert not t["wrong_pixels"] and t["wall_ms"] > 0
                inputs.setdefault(width, t["sha256"])
                assert inputs[width] == t["sha256"]
            stats[f"{width}-{op}"] = round(median(t["wall_ms"] for t in group), 2)
        if "cpu_ms" in rows[0]:
            cpu = sum(t["cpu_ms"] for t in rows)
            elapsed = sum(t["wall_ms"] for t in rows)
            stats.update(
                cpu_s=round(cpu / 1000, 3),
                cpu_pct=round(cpu * 50 / elapsed, 2),
                peak_mib=round(max(t["peak_mib"] for t in rows), 1),
                tiles=sum(t["tiles"] for t in rows),
            )
            if "pids" in rows[0]:
                stats["distinct_pids"] = len({p for t in rows for p in t["pids"]})
                if "resident" in label:
                    assert stats["distinct_pids"] < stats["tiles"]
        summary[label] = stats
        print(label, *stats.values())
    return dict(summary=summary, trials=trials)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    result = collect(args.root)
    args.output.write_text(json.dumps(result, indent=2) + "\n")
