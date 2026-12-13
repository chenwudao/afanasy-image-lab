"""Validate the recommended CPU mask, render count and per-job placement."""

from pathlib import Path
import json
import os
import sys
from hardware_plan import cpu_groups, recommend, MIB
from filter_benchmark import benchmark_cluster
from memory_acceptance import ports
from p15_study import inputs
from single_profile import measure


def check():
    groups = cpu_groups(os.sched_getaffinity(0))
    cfg = ports()
    cfg.cores = len(os.sched_getaffinity(0))
    cfg.workers = "auto"
    flags = ["--route", "auto", "--cpu-cores", "auto", "--no-online"]
    rows = []
    with benchmark_cluster(
        cfg, "cpu", False, memory_limit="768M", launcher_args=flags, profile=True
    ) as cluster:
        _, client, _, _, url, _ = cluster
        plan = client.get(url + "memory", timeout=8).json()["hardware"]
        assert plan["visible_cores"] == plan["logical_cpus"] == len(groups)
        assert plan["recommended_workers"] == plan["configured_workers"]
        assert plan["configured_workers"] == recommend(
            len(groups), plan["cpu_budget"], plan["headroom_mib"] * MIB, "balanced"
        )
        print(plan, flush=True)
        for item in inputs():
            row = measure(cluster, (1792, item[2]["h"], item[2]["op"]), item)
            row["mask"] = ",".join(map(str, plan["affinity"]))
            row["cpu_pct"] = 100 * row["cpu_ms"] / row["wall_ms"] / plan["cpu_budget"]
            rows.append(row)
            print(row["op"], row["grid"], row["workers_used"], row["decision"], flush=True)
    return dict(plan=plan, rows=rows)


if __name__ == "__main__":
    Path(sys.argv[1]).write_text(json.dumps(check(), indent=2))
