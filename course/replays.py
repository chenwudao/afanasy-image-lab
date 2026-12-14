"""Curated examples are separate from the playback of an individual run."""
from datetime import datetime
from functools import lru_cache
import gzip
import hashlib
import json
from pathlib import Path
import re
import zlib

from preset_archive import read_record, runs, write_record
from test_plan import ENUM, presets


def category(plan):
    # Auto layout drops the side length. Use declared factors, not derived changes.
    if plan.get("category"):
        return plan["category"]
    factors = set(plan.get("sweep", {}))
    return next((item["code"] for item in presets()
                 if factors == set(item["plan"]["sweep"])), "custom")


def eligibility(report):
    matrix = report["matrix"]
    options = matrix["execution"]
    rows = matrix["rows"]
    reps = options["repetitions"]
    if not rows or reps < 3 or not options["verifyPixels"]:
        return None
    if matrix.get("checks"):
        passed = [e["id"] for e in report.get("verification", []) if e["state"] == "passed"]
        if passed != [check["id"] for check in matrix["checks"]]:
            return None
        if any(e["state"] in ("cancelled", "failed") for e in report["verification"]):
            return None
    expected = {(row["id"], rep): row["jobs"] for row in rows for rep in range(1, reps + 1)}
    if len(expected) != len(rows) * reps:
        return None
    for trial in report["trials"]:
        jobs = expected.pop((trial["id"], trial["rep"]), None)
        if (not jobs or trial["status"] != "passed" or trial["pixelErrors"] != 0
                or trial["verified"] != jobs or len(trial["rows"]) != jobs):
            return None
    if expected:
        return None
    datasets = sorted({row["workload"]["dataset"] for row in rows})
    if not set(datasets).issubset(ENUM["dataset"]):
        return None
    group = category(report["plan"])
    return dict(group=group, datasets=datasets, trials=len(report["trials"]))


def publication(report, folder):
    # Eligibility only. Publishing a case always requires an explicit selection.
    info = eligibility(report)
    if info:
        info["sha256"] = hashlib.sha256((folder / "report.json").read_bytes()).hexdigest()
    return info


def entry(folder):
    if folder.is_symlink() or not re.fullmatch(r"matrix-[a-z0-9_]+", folder.name):
        return None
    for filename in ("report.json", "status.json", "plan.json"):
        path = folder / filename
        if path.is_symlink() or not path.is_file():
            return None
    try:
        state = read_record(folder / "status.json")
        item = state.get("replay")
        if (state["status"] == "passed" and item and item.get("sha256") and state["completed"] == state["total"] == item["trials"]
                and item["datasets"] and set(item["datasets"]).issubset(ENUM["dataset"])):
            return dict(id=folder.name, title=state["name"], created=(folder / "status.json").stat().st_mtime,
                        **item)
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


BUNDLED = Path(__file__).with_name("cases")


@lru_cache(maxsize=24)
def bundled_item(path, mtime, size):
    raw = gzip.decompress(path.read_bytes())
    report = json.loads(raw)
    code = standard_code(report)
    if path.name != code + ".json.gz":
        raise ValueError("Unexpected case category")
    info = eligibility(report)
    if not info:
        raise ValueError("Incomplete example")
    matrix = report["matrix"]
    variants = [dict(id=row["id"], values={k: row["values"].get(k) for k in report["plan"]["sweep"]})
                for row in matrix["rows"]]
    return dict(id="example-" + code, title=report["plan"]["name"], source="developer", variants=variants,
                created=datetime.fromisoformat(report["environment"]["time"]).timestamp(),
                sha256=hashlib.sha256(raw).hexdigest(), **info)


def developer_cases():
    for path in sorted(BUNDLED.glob("T[01][0-9].json.gz")):
        if path.is_symlink():
            continue
        try:
            meta = path.stat()
            yield bundled_item(path, meta.st_mtime_ns, meta.st_size)
        except (OSError, EOFError, ValueError, KeyError, TypeError, AttributeError, zlib.error):
            continue


def selected_item(folder):
    path = folder / "case.json"
    if not path.is_file() or path.is_symlink():
        return False
    try:
        item = entry(folder)
        if item and read_record(path) == {"sha256": item["sha256"]}:
            return item
    except (OSError, ValueError, KeyError):
        return False


def selected(folder):
    return bool(selected_item(folder))


def verified(folder):
    item = entry(folder)
    if not item:
        return None
    try:
        raw = (folder / "report.json").read_bytes()
        if hashlib.sha256(raw).hexdigest() != item["sha256"]:
            return None
        report = json.loads(raw)
        info = eligibility(report)
        if (report["id"] == folder.name and info and all(item[k] == v for k,v in info.items())
                and read_record(folder / "plan.json") == report["plan"]):
            return report
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


def standard_code(report):
    code = category(report["plan"])
    item = next((item for item in presets() if item["code"] == code), None)
    if not item:
        raise ValueError("A developer example must use a standard test")
    for template in (item["plan"], item.get("baseline")):
        if template:
            template["workload"]["dataset"] = report["plan"]["workload"]["dataset"]
            if {k:v for k,v in template.items() if k != "category"} == {k:v for k,v in report["plan"].items() if k != "category"}:
                return code
    raise ValueError("Only the input dataset may differ from the standard plan")


def package(folder, output):
    """Explicit offline export. The web console cannot create developer cases."""
    report = verified(folder)
    if not report:
        raise ValueError("Incomplete or modified test report")
    code = standard_code(report)
    output.mkdir(parents=True, exist_ok=True)
    path = output / (code + ".json.gz")
    with path.open("xb") as stream:
        stream.write(gzip.compress(json.dumps(report, separators=(",", ":"), ensure_ascii=False,
                                               allow_nan=False).encode(), mtime=0))
    return path


def select_case(folder, include):
    marker = folder / "case.json"
    if not include:
        marker.unlink(missing_ok=True)
        return
    if verified(folder) is None:
        raise ValueError("仅可收录全部通过且报告完整的三轮及以上测试")
    write_record(marker, {"sha256": entry(folder)["sha256"]})


def catalog(archive):
    groups = [dict(code=t["code"], title=t["plan"]["name"], question=t["question"]) for t in presets()]
    groups.append(dict(code="custom", title="自定义与多因素", question="对比自定义配置和工作负载。"))
    cases = list(developer_cases())
    for folder in runs(archive):
        if item := selected_item(folder):
            cases.append(dict(item, source="local"))
    return dict(groups=groups, cases=cases)


def lookup(archive, name):
    if re.fullmatch(r"example-T[0-9]{2}", name):
        item = next((c for c in developer_cases() if c["id"] == name), None)
        if item:
            raw = gzip.decompress((BUNDLED / (item["group"] + ".json.gz")).read_bytes())
            if hashlib.sha256(raw).hexdigest() == item["sha256"]:
                return json.loads(raw)
    if re.fullmatch(r"matrix-[a-z0-9_]+", name):
        folder = archive / name
        if selected(folder):
            return verified(folder)
    return None


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Package an explicitly selected developer run")
    parser.add_argument("folder", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    print(package(args.folder, args.output))
