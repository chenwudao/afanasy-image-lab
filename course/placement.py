"""Single policy boundary shared by browser and CLI submissions."""

import json
import os
from io import BytesIO
from PIL import Image

from hardware_plan import apply_grid, plan_parallel
from profile_route import select
from resource_router import choose_route, current_goal, cpu_capacity, goal_capacity
from tile_layout import tile_count


def decide(encoded, op, state, budget, store, active, calibration, personal, system, default_side):
    auto = os.getenv("TILEFLOW_ROUTE") == "auto"
    fixed = os.getenv("TILEFLOW_GRID")
    manual = system.get("manual", {})
    own = personal["manual"]
    if not (auto or fixed or own or manual):
        return None
    with Image.open(BytesIO(encoded), formats=("PNG", "JPEG")) as image:
        size = image.size
    if calibration and not state.get("degraded"):
        history = calibration.estimate(*size, op) if os.getenv("TILEFLOW_CALIBRATION") == "apply" else {}
        state.update(competing=len(active), history=history)
    compute = os.getenv("TILEFLOW_COMPUTE", "isolated")
    backend = os.getenv("IMAGE_LAB_BACKEND", "cpu")
    hw = json.loads(os.getenv("TILEFLOW_HARDWARE", "{}"))
    cap = state.get("maximum", hw.get("configured_workers", 1))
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
        shape = manual if "layout" in manual else own
    if state.get("automatic") and auto:
        cap = goal_capacity(cpu_capacity(cap, state), decision["goal"], state.get("cpu_budget"))
        workspace = 128 if decision["backend"] in ("cuda", "auto") else 16
        cap = max(1, min(cap, decision["headroom_mib"] // workspace))
    if state.get("degraded"):
        cap = 1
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
        decision.update(mode="grid", layout_reason="manual")
    if own or manual:
        if "layout" in shape and decision["tiles"] > 128 and not (manual.get("layout") or fixed):
            raise ValueError("too_many_tiles")
        decision.update(
            mode="manual",
            policy="profile",
            planned_slots=max(1, min(decision["planned_slots"], cap, own.get("workers", cap))),
        )
    if compute in ("isolated", "resident") and (
        decision["backend"] == "cpu" or os.getenv("TILEFLOW_GPU_POOL_MIB")
    ):
        decision["compute"] = compute
    decision["dimensions"] = list(size)
    return decision
