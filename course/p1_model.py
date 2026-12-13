"""Build a small frozen CPU lookup table from the fixed-configuration experiment."""

import argparse
from collections import defaultdict
import json
from pathlib import Path
from statistics import median


def fit(rows):
    cases = defaultdict(list)
    for row in rows:
        if row["wrong_pixels"] or row["goal"] != "fixed":
            raise ValueError("training requires verified fixed trials")
        cases[row["op"], row["sha256"], row["side"], row["workers"], row["compute"]].append(row)
    samples = {}
    for (op, digest, side, n, mode), group in sorted(cases.items()):
        if sorted(t["rep"] for t in group) != [0, 1]:
            raise ValueError("incomplete training pair")
        t = group[0]
        case = samples.setdefault(
            (op, digest), dict(op=op, w=t["w"], h=t["h"], encoded=t["encoded"], options=[])
        )
        case["options"].append(
            [
                side,
                n,
                mode,
                *[round(median(r[k] for r in group), 2) for k in ("wall_ms", "cpu_ms", "sampled_mib")],
            ]
        )
    if len(samples) != 18 or any(len(x["options"]) != 24 for x in samples.values()):
        raise ValueError("incomplete grid")
    return dict(version=1, cpu_budget=2, examples=list(samples.values()))


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("folder", type=Path)
    p.add_argument("output", type=Path)
    a = p.parse_args()
    data = [r for f in sorted(a.folder.glob("fit-*.json")) for r in json.loads(f.read_text())]
    a.output.write_text(json.dumps(fit(data), separators=(",", ":")) + "\n")
