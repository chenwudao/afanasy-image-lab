"""Validate and aggregate matched single-image timings from single_profile and single_libraries."""

import argparse
import json
from collections import defaultdict
from pathlib import Path
from statistics import median


def aggregate(rows):
    hashes = defaultdict(set)
    groups = defaultdict(list)
    for row in rows:
        case = (row["w"], row["h"], row["op"])
        hashes[case].add(row["sha256"])
        if row["wrong_pixels"]:
            raise ValueError("pixel comparison failed")
        if "workers" in row:
            phases = [row[k] for k in ("to_dispatch_ms", "execution_ms", "visibility_ms", "download_ms")]
            if min(phases) < 0 or abs(sum(phases) - row["wall_ms"]) > 0.01:
                raise ValueError("phase durations inconsistent")
        groups[case, row["mode"], row.get("workers")].append(row)
    if any(len(s) != 1 for s in hashes.values()):
        raise ValueError("mismatched inputs")
    out = []
    for (case, mode, n), g in sorted(groups.items()):
        if sorted(x["rep"] for x in g) != [0, 1, 2]:
            raise ValueError(f"missing or duplicate run: {case} {mode} {n}")
        fields = [k for k in g[0] if k.endswith("_ms") and not isinstance(g[0][k], dict)]
        data = {k: median(x[k] for x in g) for k in fields}
        if n:
            for k in ("mean_tile_ms", "final_ms"):
                data[k] = {f: median(x[k][f] for x in g) for f in g[0][k]}
            data.update(tiles=[x["tiles"] for x in g], peak_mib=max(x["peak_mib"] for x in g))
        out.append(
            dict(
                w=case[0],
                h=case[1],
                op=case[2],
                mode=mode,
                workers=n,
                range_ms=[min(x["wall_ms"] for x in g), max(x["wall_ms"] for x in g)],
                **data,
            )
        )
    return out


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("source", type=Path)
    p.add_argument("output", type=Path)
    args = p.parse_args()
    trials = []
    for name in ["time1", "time2", "time4", "time8", "time44", "time45", "time46", "libraries"]:
        trials.extend(json.loads((args.source / (name + ".json")).read_text()))
    summary = aggregate(trials)
    if len(summary) != 60:
        raise ValueError(f"expected 60 groups, got {len(summary)}")
    args.output.write_text(json.dumps(dict(summary=summary, trials=trials), indent=2) + "\n")
