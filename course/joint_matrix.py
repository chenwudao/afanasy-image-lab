"""Reproduce the four-condition recovery comparison with isolated child processes."""

import argparse
import json
from pathlib import Path
import subprocess
import sys
import tempfile


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rounds", type=int, default=5)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.rounds < 1:
        parser.error("rounds must be positive")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    script = Path(__file__).with_name("mixed_fault_check.py")
    records = []
    with tempfile.TemporaryDirectory() as folder:
        for number in range(args.rounds):
            for position in range(4):
                condition = (number + position) % 4
                policy = "priority" if condition < 2 else "fifo"
                path = Path(folder) / "trial.json"
                cmd = [
                    sys.executable,
                    str(script),
                    "--workers",
                    "4",
                    "--background-jobs",
                    "16",
                    "--policy",
                    policy,
                    "--output",
                    str(path),
                ]
                if condition % 2 == 0:
                    cmd.append("--no-fault")
                subprocess.run(cmd, check=True)
                row = json.loads(path.read_text())
                jobs = row["jobs"]
                first = min(j["queued_ms"] for j in jobs)
                row.update(
                    round=number + 1,
                    batch_ms=max(j["ready_ms"] for j in jobs) - first,
                    normal_finish_ms=max(j["ready_ms"] for j in jobs[1:])
                    - min(j["queued_ms"] for j in jobs[1:]),
                    high_wait_ms=jobs[0]["first_wait_ms"],
                    high_turnaround_ms=jobs[0]["ready_ms"] - jobs[0]["queued_ms"],
                )
                records.append(row)
                temp = args.output.with_suffix(".tmp")
                temp.write_text(json.dumps(records, separators=(",", ":")))
                temp.replace(args.output)


if __name__ == "__main__":
    main()
