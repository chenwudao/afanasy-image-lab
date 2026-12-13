"""Validate the matched P1 experiment, compute per-workload and aggregate fronts."""

import argparse
import gzip
import itertools
import json
from pathlib import Path
from statistics import mean

from p1_model import fit
from pareto_report import dominates

GOALS = ("eco", "balanced", "performance")
WORKERS = (1, 2, 4, 8)
CONTROLS = ("full", "no-side", "no-slots", "no-reuse", "heuristic")
KINDS = ("photo", "document", "screen")


def stats(rows):
    wall = sum(t["wall_ms"] for t in rows)
    cpu = sum(t["cpu_ms"] for t in rows)
    return dict(
        count=len(rows),
        ms=wall / len(rows),
        cpu=cpu / len(rows),
        cpu_pct=50 * cpu / wall,
        jobs_s=len(rows) * 1000 / wall,
        mpix_s=sum(t["w"] * t["h"] for t in rows) / (1000 * wall),
        ram=max(t["sampled_mib"] for t in rows),
        redo=mean(t["max_redo"] for t in rows),
        tiles=sum(t["tiles"] for t in rows),
        single=sum(t["tiles"] == 1 for t in rows),
        peak=max(t.get("peak_concurrent", 0) for t in rows),
        reuse=sum((t["decision"] or {}).get("compute") == "resident" for t in rows),
    )


def mark(rows):
    for r in rows:
        for label, keys in (
            ("front", ("ms", "cpu", "ram")),
            ("recovery_front", ("ms", "cpu", "ram", "redo")),
            ("time_ram", ("ms", "ram")),
        ):
            r[label] = not any(dominates(o, r, keys) for o in rows)
    return rows


def matrix(records):
    return mark(
        [
            dict(goal=g, workers=n, **stats([r for r in records if r["workers"] == n and r["goal"] == g]))
            for n, g in itertools.product(WORKERS, GOALS)
        ]
    )


def report(rows):
    reference = {(r["sha256"], r["op"], r["rep"]) for r in rows}
    if len(rows) != 2160 or len(reference) != 36:
        raise ValueError("mismatched inputs")
    for n, g, c in itertools.product(WORKERS, GOALS, CONTROLS):
        selected = [r for r in rows if (r["workers"], r["goal"], r["control"]) == (n, g, c)]
        keys = {(r["sha256"], r["op"], r["rep"]) for r in selected}
        if len(keys) != 36 or len(selected) != 36 or keys != reference:
            raise ValueError(f"incomplete grid {n} {g} {c}")
        for r in selected:
            d = r["decision"]
            if (
                r["wrong_pixels"]
                or d["goal"] != g
                or (d["policy"] == "profile" and r["peak_concurrent"] > d["planned_slots"])
            ):
                raise ValueError("invalid pixel, goal or dispatch cap")
    full = [r for r in rows if r["control"] == "full"]
    views = {"all": matrix(full)}
    for kind in KINDS:
        views[kind] = matrix([r for r in full if r["kind"] == kind])
    for size in (640, 1280, 1920):
        views[str(size)] = matrix([r for r in full if r["size"] == size])
    per_case = {}
    for r in full:
        key = f'{r["kind"]}-{r["op"]}-{r["size"]}'
        per_case.setdefault(key, []).append(r)
    details = {k: matrix(v) for k, v in per_case.items()}
    ablations = {
        goal: {c: stats([r for r in rows if r["goal"] == goal and r["control"] == c]) for c in CONTROLS}
        for goal in GOALS
    }
    return dict(views=views, cases=details, ablations=ablations)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    data = {}
    for label, pattern, count in (("fit", "fit-*.json", 864), ("paired", "paired-auto-*.json", 2160)):
        group = [
            row for path in sorted(args.directory.glob(pattern)) for row in json.loads(path.read_text())
        ]
        if len(group) != count:
            raise ValueError((pattern, len(group)))
        data[label] = group
    train = {x["source_sha256"] for x in data["fit"]}
    test = {x["source_sha256"] for x in data["paired"]}
    if train & test or len(test) != 3 or len(train) != 3:
        raise ValueError("reused or missing source")
    if fit(data["fit"]) != json.loads(Path(__file__).with_name("p1_cpu.json").read_text()):
        raise ValueError("timings do not match frozen profile")
    result = report(data["paired"])
    args.output.mkdir(parents=True, exist_ok=True)
    (args.output / "p1-summary.json").write_text(json.dumps(result, indent=2) + "\n")
    (args.output / "p1-trials.json.gz").write_bytes(
        gzip.compress(json.dumps(data, separators=(",", ":")).encode(), mtime=0)
    )
    for r in result["views"]["all"]:
        print(
            r["goal"],
            r["workers"],
            *[round(r[k], 2) for k in ("ms", "cpu", "ram", "redo", "jobs_s")],
            r["single"],
            r["reuse"],
            int(r["front"]),
            int(r["recovery_front"]),
            int(r["time_ram"]),
        )


if __name__ == "__main__":
    main()
