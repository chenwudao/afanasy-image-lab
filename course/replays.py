"""Curated examples are separate from the playback of an individual run."""
from datetime import datetime
from functools import lru_cache
import base64
import gzip
import hashlib
import json
from pathlib import Path
import re
import zlib

from preset_archive import read_record, runs, write_record
from test_plan import ENUM, presets, expand
from check_catalog import EXPERIMENTS, GROUPS, PRESETS, directory, check_code, CORRECT


def category(plan):
    # Auto layout drops the side length. Use declared factors, not derived changes.
    if plan.get("category"):
        return plan["category"]
    factors = set(plan.get("sweep", {}))
    return next((item["code"] for item in presets()
                 if not item.get("core") and factors == set(item["plan"]["sweep"])), "custom")


def eligibility(report):
    matrix = report["matrix"]
    options = matrix["execution"]
    rows = matrix["rows"]
    reps = options["repetitions"]
    plan = report["plan"]
    group = category(plan)
    core = next((k for k in GROUPS.get(group, ()) if k in EXPERIMENTS), None)
    if matrix.get("core") or group=="special":
        checks = matrix["checks"]
        if rows or report.get("trials") or not checks:
            return None
        if group=="special":
            if plan.get("special") not in PRESETS or [c["id"] for c in checks]!=[plan["special"]]:
                return None
        else:
            if not core or core!=matrix["core"] or reps<3:
                return None
            expected = expand(plan, {})
            if expected["checks"]!=checks or expected["execution"]!=options or expected["trials"]!=matrix.get("trials"):
                return None
        events = report.get("verification", [])
        if any(e["state"] in ("cancelled","failed") for e in events):
            return None
        if [e["id"] for e in events if e["state"]=="passed"] != [c["id"] for c in checks]:
            return None
        evidence = {e["id"]:e["evidence"] for e in events if e.get("evidence")}
        for check in checks:
            data = evidence.get(check["id"], {})
            if not data.get("rows") or (core and data.get("kind")!=core):
                return None
            if core:
                count = {"paging":8,"blocks":6,"snapshot":3,"restart":3,"contention":6}[core]
                if core=="restart" and check["options"]["point"]!="all":
                    count = 1
                if len(data["rows"])!=count:
                    return None
        return dict(group=group, datasets=[], trials=len(checks), kind="core" if core else "special")
    if core and [c["id"] for c in matrix.get("checks",[])]!=[core]:
        return None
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
        if not item and state["status"]=="passed" and state.get("special"):
            # Old standalone runs had no publication metadata. Revalidate before opting in.
            item = publication(read_record(folder/"report.json"), folder)
        if (state["status"] == "passed" and item and item.get("sha256") and state["completed"] == state["total"] == item["trials"]
                and (item.get("kind") in ("core","special") or (item["datasets"] and set(item["datasets"]).issubset(ENUM["dataset"])))):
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
    info["group"] = code
    matrix = report["matrix"]
    variants = [dict(id=row["id"], values={k: row["values"].get(k) for k in report["plan"]["sweep"]})
                for row in matrix["rows"]]
    return dict(id="example-" + code, title=report["plan"]["name"], source="developer", variants=variants,
                created=datetime.fromisoformat(report["environment"]["time"]).timestamp(),
                sha256=hashlib.sha256(raw).hexdigest(), **info)


def developer_cases():
    paths = (*sorted(BUNDLED.glob("T[01][0-9].json.gz")), *sorted(BUNDLED.glob("check-*.json.gz")))
    for path in paths:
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
    plan = report["plan"]
    code = category(plan)
    if code == "special":
        key = plan["special"]
        if (key in PRESETS and check_code(key).startswith("check-")
                and plan == dict(version=1, name=PRESETS[key][0], category="special", special=key)):
            return check_code(key)
        raise ValueError("Invalid or duplicate single-check example")
    item = next((item for item in presets() if item["code"] == code), None)
    if not item:
        raise ValueError("A developer example must use a standard test")
    for template in (item["plan"], item.get("baseline")):
        if not template:
            continue
        if "workload" in template:
            template["workload"]["dataset"] = plan["workload"]["dataset"]
            if "checks" in plan:
                template["checks"] = []
        if dict(template, category=code) == dict(plan, category=code):
            return code
    raise ValueError("Only the input dataset may differ from the standard plan")


def preview_keys(report):
    for trial in report["trials"]:
        for job in trial["rows"]:
            if job.get("preview"):
                yield job["preview"]
    for event in report.get("verification", []):
        for job in event.get("updates", []):
            for field in ("original", "preview"):
                if job.get(field):
                    yield job[field]


def packaged_images(report, folder):
    # Matrix IDs hash the PNG, while the preview itself is a scaled JPEG.
    images = {}
    for digest in sorted(set(preview_keys(report))):
        if not re.fullmatch("[0-9a-f]{64}", digest):
            raise ValueError("Invalid preview ID")
        path = folder/"previews"/(digest+".jpg")
        if path.is_symlink() or path.resolve().parent != folder.resolve()/"previews":
            raise ValueError("Invalid preview location")
        data = path.read_bytes()
        if not data.startswith(b"\xff\xd8") or not data.endswith(b"\xff\xd9"):
            raise ValueError("Incomplete JPEG preview")
        images[digest] = base64.b64encode(data).decode("ascii")
    return images


def package(folder, output):
    """Explicit offline export. The web console cannot create developer cases."""
    report = verified(folder)
    if not report:
        raise ValueError("Incomplete or modified test report")
    code = standard_code(report)
    images = packaged_images(report, folder)
    if images:
        report["_previews"] = images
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
        raise ValueError("需完整通过功能验证，或完成至少三轮且全部通过的预设实验")
    write_record(marker, {"sha256": entry(folder)["sha256"]})


def removed(archive, kind):
    root = archive / ".removed" / kind
    return {p.name for p in root.iterdir() if p.is_file()} if root.is_dir() else set()


def catalog(archive):
    groups = directory(presets())
    hidden = removed(archive, "replays")
    bundled = list(developer_cases())
    cases = [c for c in bundled if c["id"] not in hidden]
    deleted = [dict(id=c["id"], title=c["title"], group=c["group"]) for c in bundled if c["id"] in hidden]
    for folder in runs(archive):
        if item := selected_item(folder):
            if item["group"] == "special":
                try:
                    key = read_record(folder/"plan.json").get("special")
                except (OSError, ValueError, AttributeError):
                    continue
                if not isinstance(key, str) or key not in PRESETS:
                    continue
                item = dict(item, group=check_code(key))
            cases.append(dict(item, source="local", recordDeleted=(folder/"record.deleted").exists()))
    if any(item["group"] == "custom" for item in cases):
        groups.append(dict(code="custom", title="自定义与多因素", question="对比自定义配置和工作负载。",
                           purpose=CORRECT, topic="综合验证"))
    return dict(groups=groups, cases=cases, deleted=deleted)


def bundled_case(archive, name):
    if not name.startswith("example-") or name in removed(archive, "replays"):
        return None
    return next((item for item in developer_cases() if item["id"] == name), None)


@lru_cache(maxsize=3)
def read_bundle(path, checksum):
    raw = gzip.decompress(path.read_bytes())
    if hashlib.sha256(raw).hexdigest() != checksum:
        raise ValueError("Example changed during lookup")
    data = json.loads(raw)
    return data.pop("_previews", {}), json.dumps(data, ensure_ascii=False, separators=(",", ":"))


def bundle_data(item):
    return read_bundle(BUNDLED / (item["group"] + ".json.gz"), item["sha256"])


def preview(archive, name, digest):
    item = bundled_case(archive, name)
    if item:
        data = bundle_data(item)[0].get(digest)
        if data:
            return base64.b64decode(data, validate=True)
    return None


def lookup(archive, name):
    if item := bundled_case(archive, name):
        return json.loads(bundle_data(item)[1])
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
