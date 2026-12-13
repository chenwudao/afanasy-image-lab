"""Pareto fronts compare only completed, pixel-correct trials of the same input."""

import argparse
from collections import defaultdict
import json
from pathlib import Path
from statistics import median


def dominates(left, right, metrics):
    return all(left[k] <= right[k] for k in metrics) and any(left[k] < right[k] for k in metrics)


def aggregate(trials, rounds=3):
    grouped = defaultdict(list)
    for t in trials:
        grouped[t["operation"], t["width"], t["height"], t["workers"], t["requested_side"]].append(t)
    rows = []
    for (op, w, h, n, side), group in sorted(grouped.items()):
        if len(group) != rounds or {r["round"] for r in group} != set(range(1, rounds + 1)):
            raise ValueError("missing or duplicate measurement")
        if any("error" in r or r["wrong_pixels"] for r in group):
            raise ValueError("invalid comparison group")
        if len({r["sha256"] for r in group}) != 1:
            raise ValueError("input changed across repetitions")
        metrics = (
            "wall_s",
            "cpu_s",
            "cpu_pct",
            "mpix_s",
            "jobs_s",
            "largest_tile_pixels",
            "tiles",
            "workers_used",
        )
        row = {k: median(r[k] for r in group) for k in metrics}
        rows.append(
            dict(
                row,
                operation=op,
                width=w,
                height=h,
                workers=n,
                side=side,
                sha256=group[0]["sha256"],
                peak_mib=max(r["peak_mib"] for r in group),
                fastest_s=min(r["wall_s"] for r in group),
                slowest_s=max(r["wall_s"] for r in group),
            )
        )
    for r in rows:
        peers = [o for o in rows if (o["operation"], o["sha256"]) == (r["operation"], r["sha256"])]
        for name, metrics in [
            ("latency_memory", ("wall_s", "peak_mib")),
            ("with_recovery_bound", ("wall_s", "peak_mib", "largest_tile_pixels")),
        ]:
            r[name] = not any(dominates(other, r, metrics) for other in peers)
    return rows


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inputs", nargs="+", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    trials = [r for path in args.inputs for r in json.loads(path.read_text())]
    rows = aggregate(trials)
    for row in rows:
        print(
            row["operation"],
            row["workers"],
            row["side"],
            round(row["wall_s"], 2),
            round(row["peak_mib"], 1),
            round(row["cpu_pct"], 1),
            round(row["mpix_s"], 3),
            int(row["latency_memory"]),
            int(row["with_recovery_bound"]),
        )
    args.output.write_text(json.dumps(dict(trials=trials, summary=rows), indent=2))
