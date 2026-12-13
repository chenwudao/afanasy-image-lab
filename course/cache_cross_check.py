"""Matched input-cache ablation. Each trial has its own cluster and new image."""

from argparse import ArgumentParser
from pathlib import Path
import json

from pareto_study import run


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--lane", type=int, choices=range(3))
    args = parser.parse_args()
    rows = []
    for round_number in range(3):
        for pos in range(3):
            if args.lane is not None and pos != args.lane:
                continue
            policy = ("lru", "fifo", "clock")[(pos + round_number) % 3]
            for pool in (0, 32) if round_number % 2 == 0 else (32, 0):
                trial = run(
                    769,
                    641,
                    "gaussian",
                    4,
                    256,
                    options=["--pool-mib", str(pool), "--cache-policy", policy],
                )
                assert trial["shared_tiles"] == (trial["tiles"] if pool else 0)
                rows.append(dict(trial, policy=policy, pool_mib=pool, round=round_number + 1))
                args.output.parent.mkdir(parents=True, exist_ok=True)
                args.output.write_text(json.dumps(rows, indent=2))
                print(policy, pool, trial["wall_s"], trial["io"]["data_preads"], flush=True)
