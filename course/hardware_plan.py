"""CPU topology, conservative server sizing and proportional tile rectangles."""

import math
import os
import re
from pathlib import Path

MIB = 1024**2


def cpu_groups(allowed, sysfs=Path("/sys/devices/system/cpu")):
    groups = {}
    for cpu in sorted(allowed):
        try:
            topo = sysfs / f"cpu{cpu}" / "topology"
            identity = tuple(int((topo / f).read_text()) for f in ("physical_package_id", "core_id"))
        except (OSError, ValueError):
            identity = (0, cpu)
        groups.setdefault(identity, []).append(cpu)
    return list(groups.values())


def recommend(cores, quota, memory, goal):
    scale = {"eco": 0.5, "balanced": 1.0, "performance": 1.5}[goal]
    cpu = max(1, math.ceil(min(cores, quota) * scale))
    # Budget includes idle daemons, dispatch messages, output and a writer backlog.
    return min(cpu, max(1, (memory - 192 * MIB) // (48 * MIB)))


def setup(args, parser):
    from resource_router import Resources

    groups = cpu_groups(os.sched_getaffinity(0))
    if getattr(args, "logical", False):
        # Spread work across physical cores before selecting SMT siblings.
        groups = [[g[i]] for i in range(max(map(len, groups))) for g in groups if i < len(g)]
    if args.cpu_cores:
        try:
            count = len(groups) if args.cpu_cores == "auto" else int(args.cpu_cores)
        except ValueError:
            parser.error("expected --cpu-cores N or auto")
        if not 1 <= count <= len(groups):
            parser.error(f"allowed CPU affinity has {len(groups)} visible core groups")
        os.sched_setaffinity(0, {g[0] for g in groups[:count]})
        groups = groups[:count]
    state, _ = Resources().sample()
    available = state["headroom"]
    if args.memory_mib:
        available = min(available, args.memory_mib * MIB)
    suggested = recommend(len(groups), state["cpu_budget"], available, args.goal)
    try:
        args.workers = suggested if args.workers == "auto" else int(args.workers)
    except ValueError:
        parser.error("expected --workers N or auto")
    if args.workers < 1:
        parser.error("worker count must be positive")
    if getattr(args, "rules", None):
        from policy_trap import select
        args.scheduler = select(args.rules, "schedule", minCPU=len(groups),
                                minWorkers=args.workers) or args.scheduler
    args.pipeline = args.pipeline or ("fast" if args.route == "auto" else "legacy")
    if args.tile_side is not None:
        if not 1 <= args.tile_side <= 4096:
            parser.error("tile side must be 1..4096")
        os.environ["IMAGE_LAB_TILE_SIDE"] = str(args.tile_side)
    if args.grid:
        match = re.fullmatch(r"([1-9][0-9]{0,3})x([1-9][0-9]{0,3})", args.grid)
        if not match or int(match[1]) * int(match[2]) > 4096 or args.route == "auto":
            parser.error("use --grid COLSxROWS with legacy routing and at most 4096 cells")
        os.environ["TILEFLOW_GRID"] = args.grid
    else:
        os.environ.pop("TILEFLOW_GRID", None)
    return dict(
        visible_cores=len(groups),
        affinity=sorted(os.sched_getaffinity(0)),
        logical_cpus=len(os.sched_getaffinity(0)),
        cpu_budget=state["cpu_budget"],
        headroom_mib=available // MIB,
        recommended_workers=suggested,
        configured_workers=args.workers,
        pipeline=args.pipeline,
    )


def bounds(w, h, cols, rows, tile):
    if not (1 <= cols <= w and 1 <= rows <= h and 0 <= tile < cols * rows):
        raise ValueError("invalid rectangle")
    y, x = divmod(tile, cols)
    x0, y0 = x * w // cols, y * h // rows
    return x0, y0, (x + 1) * w // cols - x0, (y + 1) * h // rows - y0


def layout(w, h, target):
    # Among grids with the desired task count, minimize internal halo length.
    options = [
        (c, target // c) for c in range(1, min(w, target) + 1) if target % c == 0 and target // c <= h
    ]
    return min(options, key=lambda cr: (cr[0] - 1) * h + (cr[1] - 1) * w)


def apply_grid(plan, w, h, cols, rows):
    cols, rows = min(w, cols), min(h, rows)
    if max(math.ceil(w / cols), math.ceil(h / rows)) > 4096:
        raise ValueError("grid cells too large")
    return dict(
        plan,
        cols=cols,
        rows=rows,
        tiles=cols * rows,
        planned_slots=min(plan["planned_slots"], cols * rows),
        side=max(math.ceil(w / cols), math.ceil(h / rows)),
    )


def plan_parallel(decision, width, height, operation, state, hardware):
    """Use the P1 profile for lifecycle selection, size CPU waves independently."""
    from resource_router import cpu_capacity, goal_capacity

    if decision["backend"] != "cpu" or state.get("degraded") or hardware.get("pipeline") != "fast":
        return decision
    goal = decision["goal"]
    limit = state.get("maximum", 1)
    cores = max(1, math.floor(min(hardware.get("visible_cores", 1), state.get("cpu_budget", 1))))
    worker_cap = limit
    if state.get("automatic"):
        limit = goal_capacity(cpu_capacity(limit, state), goal, state.get("cpu_budget"))
    else:
        limit = min(limit, state.get("active_limit", 1))
    peers = state.get("competing", 0)
    headroom = decision["headroom_mib"]
    # Reserve room for the writer's canvas and encoded PNG. Keep the existing
    # conservative geometry under pressure or when an image is unusually wide.
    area = width * height
    available = headroom * MIB - 9 * area
    if available < 32 * MIB or max(width, height) > 4096 or min(width, height) < 64:
        return decision
    memory_cap = available // (16 * MIB)
    explanation = dict(workers=worker_cap, cpu_cap=cores, memory_cap=memory_cap,
                       slot_cap=limit, peers=peers, goal=goal, headroom_mib=headroom)
    limit = max(1, min(limit, cores, memory_cap))
    explanation["before_sharing"] = limit
    if peers:
        limit = max(1, limit // min(limit, peers + 1))
    # Conservative starting thresholds from the fixed-grid CPU study.
    pixels_per_lane = {"median": 680000, "gaussian": 1030000, "sobel": 1800000}.get(operation, 4000000)
    if operation == "gaussian" and cores >= 8 and limit >= 4:
        pixels_per_lane = 530000
    if goal == "eco":
        pixels_per_lane *= 1.35
    if goal == "performance":
        pixels_per_lane *= 0.9
    demand = max(1, math.floor(area / pixels_per_lane))
    count = min(limit, demand)
    if peers and area <= 1_500_000:
        count = 1
    # Keep the maximum local buffer bounded even with one active process.
    buffer_tiles = math.ceil(3 * area / (12 * MIB))
    units = max(count, buffer_tiles)
    explanation.update(source="cpu", shared_cap=limit, demand=demand,
                       threshold=math.ceil(2 * pixels_per_lane), buffer_tiles=buffer_tiles,
                       small_peer=bool(peers and area <= 1_500_000))
    cols, rows = layout(width, height, units)
    result = apply_grid(dict(decision, planned_slots=count, policy="profile"), width, height, cols, rows)
    result["explanation"] = explanation
    result["layout_reason"] = (
        "peer" if peers else "compute" if count > 1 else "whole" if units == 1 else "memory"
    )
    return result
