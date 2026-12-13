"""Score measured CPU configurations; never override hard limits or GPU placement."""

from functools import lru_cache
import json
import math
from pathlib import Path

from resource_router import cpu_capacity, goal_capacity
from tile_layout import tile_count
from online_calibration import geometry, feedback


@lru_cache(maxsize=1)
def profile():
    try:
        data = json.loads(Path(__file__).with_name("p1_cpu.json").read_text())
        if data["version"] == 1:
            return data["examples"]
    except (OSError, ValueError, KeyError):
        pass
    return []


def select(base, w, h, op, encoded, snapshot, compute, control="full"):
    fallback = dict(
        base,
        compute="resident" if compute == "resident" and base["backend"] == "cpu" else "isolated",
        policy="heuristic",
    )
    if (
        base["backend"] != "cpu"
        or max(w, h) > 2048
        or min(w, h) < 128
        or snapshot.get("degraded")
        or base["headroom_mib"] < 32
        or control == "heuristic"
    ):
        return fallback
    samples = [x for x in profile() if x["op"] == op]
    if not samples:
        return fallback

    def distance(x):
        area = x["w"] * x["h"]
        return (
            abs(math.log(max(w, h) / max(x["w"], x["h"])))
            + 0.35 * abs(math.log(w * h / area))
            + 0.18 * abs(math.log(max(1, encoded) * area / (x["encoded"] * w * h)))
        )

    sample = min(samples, key=distance)
    goal = base["goal"]
    cap = snapshot.get("maximum", 1)
    if snapshot.get("automatic"):
        cap = goal_capacity(cpu_capacity(cap, snapshot), goal, snapshot.get("cpu_budget"))
    else:
        cap = min(cap, snapshot.get("active_limit", 1))
    cap = min(cap, max(1, base["headroom_mib"] // 16))
    peers = snapshot.get("competing", 0)
    history = snapshot.get("history", {})
    # Under contention, allow jobs to run alongside one another instead of
    # splitting a modest image whenever an unrelated job is ready.
    compact = peers > 0 and w * h <= 1_500_000
    if peers:
        cap = max(1, math.ceil(cap / min(cap, peers + 1)))
    choices = []
    for side, n, mode, wall, cpu, ram in sample["options"]:
        if n > cap or (compute != "auto" and mode != compute):
            continue
        if side > 1024 and (
            base["headroom_mib"] < (144 if goal == "eco" else 96)
            or (snapshot.get("ready") and not compact)
        ):
            continue
        if goal == "eco" and compute == "auto" and mode == "resident":
            continue
        count = tile_count(w, h, side)
        if n > count or (max(w, h) <= 1024 and count != 1):
            continue
        redo = min(w, side) * min(h, side) / (w * h)
        factor = feedback(history, geometry(w, h, side, n, mode))
        choices.append((side, n, mode, wall * factor, cpu, ram, redo))
    if not choices:
        return fallback
    weights = {
        "eco": (0.13, 0.48, 0.39, 0.03),
        "balanced": (0.45, 0.27, 0.28, 0.19),
        "performance": (0.89, 0.08, 0.03, 0.02),
    }[goal]
    minima = [min(row[j] for row in choices) for j in (3, 4, 5)]

    def score(row):
        # Ratios are relative to this workload, not absolute latency predictions.
        value = sum(weights[j] * row[j + 3] / minima[j] for j in range(3)) + row[6] * weights[3]
        if compact:
            value += 0.14 * math.log2(tile_count(w, h, row[0]))
        return value, row[1], row[2]

    side, n, mode, *_ = min(choices, key=score)
    if control == "no-side":
        side = base["side"]
    if control == "no-slots":
        n = cap
    if control == "no-reuse":
        mode = "isolated"
    if max(w, h) <= 1024 and side > max(w, h):
        side = next(v for v in (64, 128, 256, 512, 1024) if v >= max(w, h))
    count = tile_count(w, h, side)
    return dict(
        base,
        side=side,
        tiles=count,
        planned_slots=min(n, count),
        compute=mode,
        policy="profile",
        online=(
            dict(
                peers=peers,
                samples=sum(x[0] for x in history.values()),
                factor=round(feedback(history, geometry(w, h, side, n, mode)), 3),
            )
            if "history" in snapshot
            else None
        ),
        basis=max(sample["w"], sample["h"]),
    )
