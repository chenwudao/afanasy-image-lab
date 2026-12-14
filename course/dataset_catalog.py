"""Logical memberships of seeded gallery files, in test fixture order."""
from functools import lru_cache
import json
from pathlib import Path
import re

PARALLEL = "单图并行大图"
PARALLEL_FILES = ("parallel-4096x3072.jpg", "parallel-4096x4096.jpg")

ROOT = Path(__file__).parents[1] / "dataset"


@lru_cache(maxsize=1)
def sources():
    manifest = json.loads((ROOT / "natural120.json").read_bytes())
    return {Path(p["name"]).name: p for p in manifest["photos"]}


@lru_cache(maxsize=1)
def datasets():
    natural = list(sources())
    sipi = json.loads((ROOT / "sipi70.json").read_bytes())
    return {
        PARALLEL: list(PARALLEL_FILES),
        "Natural120-v1": natural,
        "Kodak24-v1": natural[:24],
        "SIPI70-v1": [p["name"] for p in sipi],
    }


@lru_cache(maxsize=1)
def positions():
    result = {}
    for dataset, names in datasets().items():
        for index, name in enumerate(names, 1):
            result.setdefault(name, {})[dataset] = index
    return result


def public_info(raw):
    # Match the stored name, never the display name of a user upload.
    groups = positions().get(raw, {})
    case = re.fullmatch(r"case-(\d+)x\d+\.(?:jpg|png)", raw)
    if re.match(r"^[0-9a-f]{16}-", raw):
        group = "公共上传"
    elif PARALLEL in groups:
        group = PARALLEL
    elif case:
        group = "放大样例" if int(case[1]) >= 1920 else "边界样例"
    else:
        group = sources().get(raw, {}).get("collection", "SIPI" if groups else "其他公共图片")
    return dict(group=group, datasets=groups)
