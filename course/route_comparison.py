"""Alternate legacy and resource-aware placement under the same CPU-only budget."""

import argparse
import json
from pathlib import Path
from statistics import median

from pareto_study import CASES, run


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--rounds", type=int, default=3)
    args = parser.parse_args()
    if args.rounds <= 0:
        parser.error("expected a positive repetition count")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    records = []
    for rep in range(args.rounds):
        for index, (width, height, op, _) in enumerate(CASES):
            pair = []
            for auto in (True, False) if (rep + index) % 2 else (False, True):
                result = run(width, height, op, workers=8, side=64, auto=auto)
                pair.append(
                    dict(
                        result,
                        operation=op,
                        width=width,
                        height=height,
                        auto=auto,
                        round=rep + 1,
                        workers=8,
                    )
                )
                print(rep + 1, op, auto, result["side"], result["wall_s"], flush=True)
            for key in ("sha256", "mask"):
                if pair[0][key] != pair[1][key]:
                    raise RuntimeError(f"unpaired {key}")
            records.extend(pair)
            args.output.write_text(json.dumps(records, indent=2))
    for _, _, op, _ in CASES:
        for auto in (False, True):
            trials = [r for r in records if r["operation"] == op and r["auto"] == auto]
            print(op, auto, median(r["wall_s"] for r in trials), max(r["peak_mib"] for r in trials))


if __name__ == "__main__":
    main()
