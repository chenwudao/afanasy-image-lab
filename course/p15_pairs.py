"""Within one warm service, rotate four rectangular decompositions of each input."""

import argparse
import json
import os
from pathlib import Path
from filter_benchmark import benchmark_cluster
from memory_acceptance import ports
from p15_study import inputs
from single_profile import measure


def run(out, workers, rounds, png="auto"):
    os.environ["TILEFLOW_STUDY"] = "layout"
    cfg = ports()
    cfg.workers = workers
    cfg.cores = len(os.sched_getaffinity(0))
    flags = ["--png", png, "--compute", "resident", "--pipeline", "fast", "--grid", "1x1"]
    cases = list(inputs())
    rows = []
    with benchmark_cluster(
        cfg, "cpu", False, memory_limit="768M", launcher_args=flags, profile=True
    ) as cluster:
        switch = cluster[0] / "study-grid"
        switch.write_text("4x2")
        measure(cluster, (640, 480, "gaussian"))
        for rep in range(rounds):
            for j, item in enumerate(cases):
                grids = ["1x1", "2x1", "2x2", "4x2"]
                offset = (rep + j) % len(grids)
                for grid in grids[offset:] + grids[:offset]:
                    switch.write_text(grid)
                    row = measure(cluster, (1792, item[2]["h"], item[2]["op"]), item)
                    assert row["grid"] == list(map(int, grid.split("x"))), row["grid"]
                    rows.append(dict(row, png=png, rep=rep, workers=workers, cores=cfg.cores))
                out.write_text(json.dumps(rows))
                print(rep, item[2]["op"], [round(r["wall_ms"]) for r in rows[-4:]], flush=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("out", type=Path)
    p.add_argument("--workers", type=int, default=4)
    p.add_argument("--rounds", type=int, default=4)
    p.add_argument("--png", choices=("auto", "compact"), default="auto")
    a = p.parse_args()
    run(a.out, a.workers, a.rounds, a.png)
