"""Durable run and job indexes for isolated course presets."""
import json
import os
from pathlib import Path
import re
import time


def write_record(path, record):
    temporary = path.with_suffix(".new")
    temporary.write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
    temporary.replace(path)


def record_action(output, key, action):
    """Record only an acknowledged control change on the isolated workload."""
    with (Path(output)/"actions.jsonl").open("a", encoding="utf-8") as stream:
        print(json.dumps(dict(key=key, action=action, time_ms=time.time_ns()//1000000)), file=stream)


def register_job(directory, native_id, **metadata):
    output = os.environ.get("IMAGE_LAB_PRESET_ROOT")
    if not output:
        return
    run = Path(output)
    catalog = run / "jobs"
    catalog.mkdir(exist_ok=True)
    metadata.update(key=directory.name, id=native_id, root=str(directory.parent.relative_to(run)),
                    run_id=run.name, created=time.time_ns())
    write_record(catalog / (directory.name + ".json"), metadata)


def read_record(path):
    return json.loads(path.read_text(encoding="utf-8"))


def runs(parent):
    return sorted((folder for folder in parent.glob("*") if folder.is_dir() and
                   re.fullmatch(r"[a-z]+-[a-z0-9_]+", folder.name) and (folder / "check.log").is_file()),
                  key=lambda folder: (folder / "check.log").stat().st_mtime_ns, reverse=True)
