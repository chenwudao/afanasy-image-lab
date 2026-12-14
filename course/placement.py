"""Single policy boundary shared by browser and CLI submissions."""

import json
import os
from io import BytesIO
from PIL import Image

from hardware_plan import apply_grid, plan_parallel
from profile_route import select
from resource_router import choose_route, current_goal, cpu_capacity, goal_capacity
from tile_layout import tile_count


def decide(encoded, op, state, budget, store, active, calibration, system, default_side, *, parallel_sample=False):
    auto = os.getenv("TILEFLOW_ROUTE") == "auto"
    fixed = os.getenv("TILEFLOW_GRID")
    manual = system.get("manual", {})
    if not (auto or fixed or manual):
        return None
    with Image.open(BytesIO(encoded), formats=("PNG", "JPEG")) as image:
        size = image.size
    state = dict(state, competing=len(active))
    if calibration and not state.get("degraded"):
        history = calibration.estimate(*size, op) if os.getenv("TILEFLOW_CALIBRATION") == "apply" else {}
        state.update(competing=len(active), history=history)
    compute = os.getenv("TILEFLOW_COMPUTE", "isolated")
    backend = os.getenv("IMAGE_LAB_BACKEND", "cpu")
    hw = json.loads(os.getenv("TILEFLOW_HARDWARE", "{}"))
    cap = state.get("maximum", hw.get("configured_workers", 1))
    workers = cap
    if auto:
        base = choose_route(*size, op, state, budget, backend, current_goal(store))
        control = os.getenv("TILEFLOW_STUDY", "full")
        if control == "paired" and os.getenv("TILEFLOW_PROFILE"):
            control = (store / "study-control").read_text().strip()
        decision = select(base, *size, op, len(encoded), state, compute, control)
        decision = plan_parallel(decision, *size, op, state, hw)
    else:
        from tile_layout import adaptive_side

        side = adaptive_side(*size, default_side)
        decision = dict(
            mode="grid",
            backend=backend,
            planned_slots=cap,
            compute=compute,
            side=side,
            tiles=tile_count(*size, side),
            goal="balanced",
        )
    if manual.get("backend") == "cuda" and op in ("gaussian", "sobel") and not state.get("degraded"):
        decision.update(backend="cuda", compute=compute if compute != "auto" else "isolated")
    if fixed:
        if os.getenv("TILEFLOW_PROFILE") and os.getenv("TILEFLOW_STUDY") == "layout":
            fixed = (store / "study-grid").read_text().strip()
        x, y = map(int, fixed.split("x"))
        shape = dict(layout="grid", cols=x, rows=y)
    else:
        shape = manual
    if state.get("automatic") and auto:
        cap = goal_capacity(cpu_capacity(cap, state), decision["goal"], state.get("cpu_budget"))
        workspace = 128 if decision["backend"] in ("cuda", "auto") else 16
        cap = max(1, min(cap, decision["headroom_mib"] // workspace))
    if state.get("degraded"):
        cap = 1
    from policy_trap import select as policy_select
    rule = policy_select(manual.get("rules"), "tiles", minPixels=size[0]*size[1],
                         minPeers=len(active), minWidth=size[0], minHeight=size[1])
    if rule and rule != "auto" and not state.get("degraded") and not fixed:
        x, y = rule
        # A rule cannot bypass the original buffer or native geometry constraints.
        w, h = (size[0]+x-1)//x, (size[1]+y-1)//y
        if max(w, h) <= 4096 and w*h*3 <= 12*1024**2:
            shape = dict(layout="grid", cols=x, rows=y)
    # Only the built-in gallery signal uses extra waves. Explicit geometry,
    # protection, competing jobs and non-CPU routes keep their usual policies.
    demo = (parallel_sample and auto and not fixed and not rule and "layout" not in shape
            and not active and not state.get("degraded") and decision["backend"] == "cpu"
            and decision["goal"] != "eco" and decision.get("explanation", {}).get("source") == "cpu")
    if demo:
        limits = decision["explanation"]
        slots = min(8, limits["slot_cap"], limits["memory_cap"])
        # The landscape sample uses the image grid, the square uses the large tile map.
        cols, rows = (12, 9) if size[0] > size[1] else (16, 16)
        decision = apply_grid(dict(decision, planned_slots=slots), *size, cols, rows)
        decision["layout_reason"] = "parallel_sample"
        decision["explanation"] = dict(source="parallel_sample", workers=workers, peers=0,
                                       headroom_mib=decision["headroom_mib"])
    if "layout" in shape:
        decision.pop("cols", None)
        decision.pop("rows", None)
        decision["planned_slots"] = cap
        if shape["layout"] == "grid":
            decision = apply_grid(decision, *size, shape["cols"], shape["rows"])
        else:
            side = shape["side"]
            count = tile_count(*size, side)
            if count > 128:
                raise ValueError("too_many_tiles")
            decision.update(side=side, tiles=count, planned_slots=min(cap, count))
        decision.update(mode="grid", layout_reason="rule" if shape is not manual and not fixed else "manual")
    if manual:
        decision.update(
            mode="manual",
            policy="profile",
            planned_slots=max(1, min(decision["planned_slots"], cap)),
        )
    if compute in ("isolated", "resident") and (
        decision["backend"] == "cpu" or os.getenv("TILEFLOW_GPU_POOL_MIB")
    ):
        decision["compute"] = compute
    # Snapshot the decision before registration. A later replay must not use live load.
    if "layout" in shape or "explanation" not in decision:
        if "layout" in shape:
            source = "rule" if decision["layout_reason"] == "rule" else shape["layout"]
        elif state.get("degraded"):
            source = "protected"
        elif decision["backend"] != "cpu":
            source = "gpu"
        elif auto and hw.get("pipeline") == "fast":
            source = "geometry" if max(size)>4096 or min(size)<64 else "headroom"
        else:
            source = "fallback"
        decision["explanation"] = dict(source=source, workers=workers, peers=len(active),
                                       headroom_mib=decision.get("headroom_mib"))
    decision["explanation"]["protected"] = bool(state.get("degraded"))
    decision["dimensions"] = list(size)
    return decision
