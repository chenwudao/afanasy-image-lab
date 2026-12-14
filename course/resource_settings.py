"""Typed preferences. Only the launcher applies machine-wide changes, between jobs."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time

from cluster_driver import POLICIES
from hardware_plan import cpu_groups
from policy_trap import validate_rules
from memory_manager import MIB, atomic_text
from resource_router import GOALS, Resources

VALUES = {
    "cpuMode": ("groups", "logical"),
    "layout": ("side", "grid"),
    "compute": ("isolated", "resident"),
    "pipeline": ("legacy", "shared", "async", "fast"),
    "png": ("compact", "fast", "store"),
    "cache": ("lru", "fifo", "clock"),
    "scheduler": POLICIES,
    "backend": ("cpu", "cuda"),
}
RANGES = {
    "cpu": (1, 4096),
    "workers": (1, 4096),
    "memory": (256, 1048576),
    "virtual": (128, 1048576),
    "disk": (4, 4096),
    "side": (1, 4096),
    "cols": (1, 4096),
    "rows": (1, 4096),
    "pool": (0, 65536),
    "poolUser": (0, 65536),
    "decode": (8, 1048576),
    "cacheBlocks": (0, 262144),
    "maxActive": (1, 4096),
    "ownerActive": (0, 4096),
    "uploadQuota": (0, 1048576),
    "aging": (1, 2147483647),
    "gpuPool": (0, 1024),
}

AUTO = {"mode": "auto", "goal": "balanced", "manual": {}}


def read_json(path, default=None):
    try:
        return json.loads(path.read_text())
    except FileNotFoundError:
        return default


def limits():
    allowed = cpu_groups(os.sched_getaffinity(0))
    state, _ = Resources().sample()
    worker = shutil.which("af-image-worker")
    return dict(
        cpu=len(allowed), logical=sum(map(len, allowed)),
        quota=state["cpu_budget"],
        ceiling=int(os.getenv("TILEFLOW_UNIT_MEMORY_MIB", "0")),
        available=state["headroom"] // MIB,
        cuda=bool(worker and Path(worker).resolve().with_name("image-filter.ptx").exists()),
    )


def grid_size(m):
    return m.get("cols", 1) * m.get("rows", 1)


def worker_limit(hardware, memory=768):
    budget = min(memory, hardware["available"], hardware.get("ceiling") or memory)
    return min(4096, max(1, (budget - 128) // 16))


def validate(body, hardware):
    if not isinstance(body, dict) or set(body) - {"mode", "goal", "manual"}:
        raise ValueError("invalid_settings")
    mode = body.get("mode")
    manual = body.get("manual", {})
    if not isinstance(manual, dict):
        raise ValueError("invalid_settings")
    if mode == "auto":
        # A fixed pool size still permits automatic dispatch and goal selection.
        if set(manual) - {"workers"} or body.get("goal", "balanced") not in GOALS:
            raise ValueError("conflicting_mode")
        if "workers" in manual:
            validate(dict(mode="manual", manual=manual), hardware)
        return dict(mode=mode, manual=manual, goal=body.get("goal", "balanced"))
    if mode != "manual" or body.get("goal") is not None or not manual:
        raise ValueError("conflicting_mode")
    for k, v in manual.items():
        if k == "rules":
            validate_rules(v)
            if ("schedule" in v and "scheduler" in manual) or ("tiles" in v and "layout" in manual):
                raise ValueError("policy_conflict")
        elif k in VALUES:
            if v not in VALUES[k]:
                raise ValueError("invalid_" + k)
        elif k in RANGES:
            low, high = RANGES[k]
            if type(v) is not int or not low <= v <= high:
                raise ValueError("invalid_" + k)
        else:
            raise ValueError("unknown_field")
    cpu_key = "logical" if manual.get("cpuMode") == "logical" else "cpu"
    if manual.get("cpu", 1) > hardware.get(cpu_key, 1):
        raise ValueError("invalid_cpu")
    if hardware.get("ceiling") and manual.get("memory", 0) > hardware["ceiling"]:
        raise ValueError("invalid_memory")
    if manual.get("memory", 0) > hardware["available"]:
        raise ValueError("invalid_memory")
    if manual.get("workers", 1) > worker_limit(hardware, manual.get("memory", 768)):
        raise ValueError("worker_budget")
    if max(manual.get("pool", 0), manual.get("decode", 0)) > manual.get("memory", 768) or manual.get("pool", 0) > hardware["available"]:
        raise ValueError("memory_budget")
    if manual.get("poolUser", 0) > manual.get("pool", min(manual.get("memory", 768), hardware["available"])):
        raise ValueError("pool_budget")
    if manual.get("backend") == "cuda" and not hardware["cuda"]:
        raise ValueError("cuda_unavailable")
    if manual.get("gpuPool") and (
        manual.get("compute") != "resident" or manual.get("backend") != "cuda"
    ):
        raise ValueError("gpu_pool_requires_cuda")
    if manual.get("virtual") and manual.get("backend") == "cuda":
        raise ValueError("cuda_address_space")
    grid = manual.get("layout")
    if grid == "grid":
        if (
            "side" in manual
            or not {"cols", "rows"} <= manual.keys()
            or manual["cols"] * manual["rows"] > 4096
        ):
            raise ValueError("invalid_grid")
    elif grid == "side":
        if "side" not in manual or {"cols", "rows"} & manual.keys():
            raise ValueError("invalid_grid")
    elif {"cols", "rows", "side"} & manual.keys():
        raise ValueError("invalid_grid")
    return dict(mode=mode, manual=manual)


def boot(args, store, hardware):
    os.environ["TILEFLOW_ELASTIC_QUEUE"]="0"
    saved = read_json(store / "resources.json")
    os.environ["TILEFLOW_LIMITS"] = json.dumps(hardware)
    if not saved:
        if args.route=="auto" and "IMAGE_LAB_MAX_ACTIVE" not in os.environ:
            os.environ["TILEFLOW_ELASTIC_QUEUE"]="1"
        mode = "auto" if args.route == "auto" else "manual"
        os.environ["TILEFLOW_RESOURCE_MODE"] = mode
        return
    os.environ["TILEFLOW_RESOURCE_MODE"] = saved["mode"]
    if saved["mode"]=="auto":
        os.environ["TILEFLOW_ELASTIC_QUEUE"]="1"
    m = saved["manual"]
    # Use neutral safety thresholds for fields left on automatic in manual mode.
    args.goal = saved.get("goal", "balanced")
    args.logical = m.get("cpuMode") == "logical"
    capacity = hardware["logical" if args.logical else "cpu"]
    args.workers = min(m["workers"], worker_limit(hardware, m.get("memory", 768))) if "workers" in m else "auto"
    args.cpu_cores = str(min(m["cpu"], capacity)) if "cpu" in m else "auto"
    args.rules = m.get("rules")
    args.memory_mib = m.get("memory", 768)
    args.user_memory_mib = m.get("decode", min(384, args.memory_mib))
    args.pool_mib = m.get("pool")
    args.pool_user_mib = m.get("poolUser")
    args.cache_policy = m.get("cache", "lru")
    args.png = m.get("png", "auto")
    args.pipeline = m.get("pipeline", "fast")
    # With no explicit policy, the settings page delegates to the adaptive scheduler.
    # An instance started without saved settings still honors its CLI classroom policy.
    args.scheduler = m.get("scheduler", "adaptive")
    args.aging_ms = m.get("aging", 30000)
    args.compute = m.get("compute", "auto")
    args.route = "auto"
    args.auto_slots = True
    args.grid = None
    args.tile_side = None
    args.gpu_pool_mib = m.get("gpuPool", 0)
    os.environ.update(
        IMAGE_LAB_BACKEND=m.get("backend", "cpu"),
        IMAGE_LAB_CACHE_BLOCKS=str(m.get("cacheBlocks", 64)),
        IMAGE_LAB_MAX_ACTIVE=str(m.get("maxActive", 32)),
        IMAGE_LAB_OWNER_ACTIVE=str(m.get("ownerActive", 0)),
        IMAGE_LAB_USER_UPLOAD_BYTES=str(m.get("uploadQuota", 0) * MIB),
        TILEFLOW_WORKER_AS_MIB=str(m.get("virtual", 0)),
    )
    if "disk" in m:
        args.image_mib = m["disk"]


def resize(store, capacity):
    from image_store import fs

    image = store / "disk.img"
    if not capacity or image.stat().st_size == capacity * MIB:
        return None
    # Only called while this launcher's children are stopped. No in-place truncation.
    with tempfile.TemporaryDirectory(dir=store, prefix="resize-") as tmp:
        fs("repack", tmp, capacity * 256, root=store)
        fs("verify", root=Path(tmp))
        old = store / ("disk-before-" + str(time.time_ns()) + ".img")
        os.link(image, old)
        try:
            os.replace(Path(tmp) / "disk.img", image)
            fd = os.open(store, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
        except OSError:
            os.replace(old, image)
            raise
        return old


def apply_pending(store):
    pending = store / "resources.pending"
    body = read_json(pending)
    if body is None:
        return
    result = store / "resources-result.json"
    original = None
    try:
        apply_memory_limit(body["manual"])
        approved = body.pop("approved_disk", None)
        original = resize(store, approved or body["manual"].get("disk"))
        if approved:
            # A capacity approval does not convert command-line defaults to saved overrides.
            if "disk" in body["manual"]:
                atomic_text(store / "resources.json", json.dumps(body))
            pending.unlink(missing_ok=True)
        else:
            os.replace(pending, store / "resources.json")
    except (OSError, RuntimeError, subprocess.SubprocessError):
        if original:
            os.replace(original, store / "disk.img")
        apply_memory_limit(read_json(store / "resources.json", AUTO)["manual"])
        pending.unlink(missing_ok=True)
        atomic_text(result, json.dumps(dict(ok=False, error="migration_failed")))
    else:
        atomic_text(result, json.dumps(dict(ok=True)))


def apply_memory_limit(manual):
    """Only a dedicated, explicitly enabled systemd user unit may change its own ceiling."""
    ceiling = int(os.getenv("TILEFLOW_UNIT_MEMORY_MIB", "0"))
    if not ceiling:
        return None
    from resource_router import cgroup_path

    group = cgroup_path()
    if group is None or not group.name.endswith(".service"):
        raise RuntimeError("memory controller requires a dedicated user service")
    unit = group.name
    pid = subprocess.check_output(
        ["systemctl", "--user", "show", unit, "-p", "MainPID", "--value"], text=True, timeout=8
    )
    if int(pid) != os.getpid():
        raise RuntimeError("only the service main process may manage its own limit")
    target = min(ceiling, manual.get("memory", ceiling))
    if target < 256:
        raise RuntimeError("invalid service ceiling")
    limit = group / "memory.max"
    if limit.read_text().strip() != str(target * MIB):
        subprocess.run(
            ["systemctl", "--user", "set-property", "--runtime", unit, "MemoryMax=" + str(target) + "M"],
            check=True,
            timeout=10,
        )
    if limit.read_text().strip() != str(target * MIB):
        raise RuntimeError("memory.max was not applied")
    return target
