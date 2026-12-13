"""Reconstruct matched workload and compare three definitions of non-domination."""

from collections import Counter
import gzip
import json
import argparse
from pathlib import Path
from statistics import mean, quantiles
from pareto_report import dominates


def p95(values):
    return quantiles(values, n=20, method="inclusive")[-1]


def jain(values):
    return sum(values) ** 2 / (len(values) * sum(x * x for x in values))


def summarize(z):
    submitted = z["rows"]
    jobs = [x for x in submitted if x["status"] == 201]
    assert all(x["errors"] == 0 for x in jobs)
    assert len({(r["wave"], r["user"]) for r in submitted}) == len(submitted)
    elapsed = z["wall"] / 1000
    rates = []
    users = []
    for user in range(4):
        owned = [x for x in jobs if x["user"] == user]
        service = mean(x["done"] - x["sent"] for x in owned)
        rates.append(1 / service)
        users.append(
            dict(
                count=len(owned),
                ms=service,
                urgent=sum(x["high"] for x in owned),
                normal=mean(x["done"] - x["sent"] for x in owned if not x["high"]),
            )
        )
    stats = {}
    for tag, group in [
        ("all", jobs),
        ("urgent", [j for j in jobs if j["high"]]),
        ("normal", [j for j in jobs if not j["high"]]),
    ]:
        values = {}
        for name, end, begin in [
            ("response", "ack", "sent"),
            ("queue", "dispatch", "queued"),
            ("dispatch", "dispatch", "sent"),
            ("first", "first", "sent"),
            ("latency", "done", "sent"),
            ("planned", "done", "scheduled"),
        ]:
            data = [r[end] - r[begin] for r in group]
            assert min(data) >= 0
            values[name] = dict(avg=mean(data), p95=p95(data), worst=max(data))
        stats[tag] = values
    active = [(x["sent"], 1) for x in submitted] + [(x.get("done", x["ack"]), -1) for x in submitted]
    running = max_active = 0
    for _, diff in sorted(active):
        running += diff
        max_active = max(max_active, running)
    return dict(
        workers=z["workers"],
        mode=z["mode"],
        goal=z["goal"],
        jobs=len(jobs),
        offer=len(submitted),
        rejected=dict(Counter(str(x["status"]) for x in submitted if x["status"] != 201)),
        elapsed=elapsed,
        throughput=len(jobs) / elapsed,
        mpix=sum(x["w"] * x["h"] for x in jobs) / 1e6 / elapsed,
        avg=stats["all"]["latency"]["avg"],
        cpu_ms=z["cpu"] * 1000 / len(jobs),
        cpu_pct=100 * z["cpu"] / (elapsed * 2),
        memory=z["memory"],
        sampled=z["sampled"],
        fairness=jain(rates),
        imbalance=1 - jain(rates),
        users=users,
        user_spread=max(t["ms"] for t in users) - min(t["ms"] for t in users),
        first_high=stats["urgent"]["dispatch"]["p95"],
        tail=stats["normal"]["latency"]["p95"],
        inverse_rate=elapsed / len(jobs),
        max_outstanding=max_active,
        max_launch_ms=max(x["sent"] - x["scheduled"] for x in submitted),
        corrected=sum((x.get("online") or {}).get("factor", 1) != 1 for x in jobs),
        peers=sum((x.get("online") or {}).get("peers", 0) > 0 for x in jobs),
        redo=mean(x["redo"] for x in jobs),
        tiles=sum(x["tiles"] for x in jobs),
        stats=stats,
    )


def front(rows):
    for row in rows:
        for name, axes in (
            ("comparable", ("avg", "cpu_ms", "sampled")),
            ("time_ram", ("avg", "sampled")),
            ("recovery_front", ("avg", "cpu_ms", "sampled", "redo")),
            ("load", ("inverse_rate", "tail", "first_high", "imbalance", "memory")),
            ("rate_ram", ("inverse_rate", "memory")),
        ):
            row[name] = not any(dominates(other, row, axes) for other in rows)
    return rows


def signature(z):
    return {(r["user"], r["scheduled"], r["high"], r["op"], r["sha"]) for r in z["rows"]}


def validate(runs):
    assert len({(r["workers"], r["goal"], r["mode"]) for r in runs}) == len(runs)
    assert all(signature(r) == signature(runs[0]) for r in runs)
    return [summarize(r) for r in runs]


def collect(folder, out):
    def load(pattern):
        return [
            z
            for f in sorted(folder.glob(pattern))
            if pattern != "*-1-*.json" or f.name.startswith(("baseline-", "512-", "2048-"))
            for z in json.loads(f.read_text())
        ]

    result = {}
    raw = {}
    excluded = []
    for name, pattern in [
        ("online", "online-2-*.json"),
        ("frozen", "frozen-2-*.json"),
        ("pressure_only", "pressure-only-2-*.json"),
        ("grain", "pair-*.json"),
        ("pressure", "*-1-*.json"),
    ]:
        records = load(pattern)
        if name == "pressure_only":
            records.extend(load("observe-2-*.json"))
        if not records:
            continue
        if name == "frozen":
            # A driver stalled by a whole arrival period no longer represents the schedule.
            reruns = load("retest-2-*.json")
            for r in reruns:
                index = next(
                    i
                    for i, z in enumerate(records)
                    if (z["workers"], z["goal"]) == (r["workers"], r["goal"])
                )
                old = records[index]
                assert signature(r) == signature(old) and r["mask"] == old["mask"]
                assert max(t["sent"] - t["scheduled"] for t in old["rows"]) >= old["period"]
                excluded.append(old)
                records[index] = r
        raw[name] = records
        table = validate(records)
        if name in ("online", "frozen", "pressure_only"):
            assert len(table) == 12 and all(x["jobs"] == 192 for x in table)
            assert all(r["max_launch_ms"] < 900 for r in table)
            front(table)
        result[name] = table
    for name in ("frozen","pressure_only"):
        if name in raw:
            assert signature(raw[name][0]) == signature(raw["online"][0])
    if excluded:
        raw["driver_lag"] = excluded
        result["driver_lag"] = validate(excluded)
    out.mkdir(parents=True, exist_ok=True)
    (out / "continuous-summary.json").write_text(json.dumps(result, indent=2) + "\n")
    (out / "continuous-trials.json.gz").write_bytes(
        gzip.compress(json.dumps(raw, separators=(",", ":")).encode(), mtime=0)
    )
    for name, table in result.items():
        print(name)
        for r in table:
            print(
                r["mode"],
                r["workers"],
                r["goal"],
                r["jobs"],
                *[
                    round(r[k], 3)
                    for k in (
                        "throughput",
                        "avg",
                        "tail",
                        "first_high",
                        "cpu_pct",
                        "cpu_ms",
                        "memory",
                        "fairness",
                        "max_launch_ms",
                    )
                ],
                r["tiles"],
                r.get("comparable"),
                r.get("load")
            )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("folder", type=Path)
    p.add_argument("out", type=Path)
    args = p.parse_args()
    collect(args.folder, args.out)
