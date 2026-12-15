"""Testing Center · validate, preview, execute or retrieve a local test plan."""
import argparse
import json
import os
from pathlib import Path
import re
import sys

from preset_archive import read_record
from test_plan import expand, presets
from test_runner import machine, new_run, run


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("template", "validate", "preview", "run", "report"))
    parser.add_argument("source", help="T01–T14 / plan.json / run ID")
    parser.add_argument("--baseline", action="store_true", help="导出单算子高斯基线")
    parser.add_argument("--archive", type=Path,
                        default=Path(os.getenv("IMAGE_LAB_ROOT", "course-runtime")) / "preset-runs")
    args = parser.parse_args()
    if args.baseline and args.action != "template":
        parser.error("--baseline 仅用于导出模板")
    if args.action == "template":
        options = {p["code"]: p.get("baseline",p["plan"]) if args.baseline else p["plan"] for p in presets()}
        if args.source not in options:
            parser.error("模板编号应为 T01 至 T14")
        result = dict(options[args.source], category=args.source)
        if "workload" in result:
            result["checks"]=[]
    elif args.action == "report":
        if not re.fullmatch(r"matrix-[a-z0-9_]+", args.source):
            parser.error("无效记录编号")
        result = read_record(args.archive / args.source / "report.json")
    else:
        plan = read_record(Path(args.source))
        matrix = expand(plan, machine())
        if args.action == "run":
            folder = new_run(args.archive, plan)
            print(folder.name, flush=True)
            return 0 if run(folder) else 1
        result = matrix if args.action == "preview" else dict(valid=True, trials=matrix["trials"], jobs=matrix["jobs"])
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ValueError, OSError, RecursionError) as error:
        sys.exit(str(error))
