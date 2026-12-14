"""Local Linux resource probes and conservative per-job placement decisions."""

from pathlib import Path
import math
import os
import shutil
import subprocess
import time

from tile_layout import tile_count

MIB = 1024**2


def charged_memory(sample):
    """Proportional resident and swapped pages share the service soft budget."""
    return sample.get("pss", 0) + sample.get("swap", 0)


def numbers(path):
    return {
        line.split()[0].rstrip(":"): int(line.split()[1])
        for line in path.read_text().splitlines()
        if len(line.split()) >= 2
    }


def cgroup_path():
    for row in Path("/proc/self/cgroup").read_text().splitlines():
        if row.startswith("0::"):
            return Path("/sys/fs/cgroup") / row[3:].lstrip("/")
    return None


def device():
    smi = shutil.which("nvidia-smi") or "/usr/lib/wsl/lib/nvidia-smi"
    try:
        output = subprocess.check_output(
            [
                smi,
                "-i",
                "0",
                "--query-gpu=memory.free,memory.total,utilization.gpu",
                "--format=csv,noheader,nounits",
            ],
            text=True,
            stderr=subprocess.DEVNULL,
            timeout=1,
        )
        free, total, busy = map(int, output.strip().split(","))
        return dict(free_mib=free, total_mib=total, busy_pct=busy)
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


class Resources:
    def __init__(self):
        self.group = cgroup_path()
        self.last = None
        self.gpu = None
        self.next_gpu = 0
        self.allowed = os.sched_getaffinity(0)
        self.last_kills = self.kills()
        self.cpu_counter = None
        self.service_group = bool(self.group and self.group.name.endswith(".service"))

    def kills(self):
        if (
            self.group
            and self.group.name.endswith(".service")
            and (self.group / "memory.events.local").is_file()
        ):
            return numbers(self.group / "memory.events.local").get("oom_kill", 0)
        return 0

    def sample(self):
        total = idle = 0
        for line in Path("/proc/stat").read_text().splitlines():
            fields = line.split()
            if (
                fields[0].startswith("cpu")
                and fields[0][3:].isdigit()
                and int(fields[0][3:]) in self.allowed
            ):
                ticks = list(map(int, fields[1:9]))
                total += sum(ticks)
                idle += ticks[3] + ticks[4]
        busy = None
        if self.last and total > self.last[0]:
            busy = max(0, min(100, 100 * (1 - (idle - self.last[1]) / (total - self.last[0]))))
        self.last = (total, idle)
        info = numbers(Path("/proc/meminfo"))
        headroom = info["MemAvailable"] * 1024
        cpus = float(len(self.allowed))
        if self.group:
            group = self.group
            while group.is_relative_to("/sys/fs/cgroup"):
                if (group / "memory.max").is_file():
                    limit = (group / "memory.max").read_text().strip()
                    if limit != "max":
                        headroom = min(headroom, int(limit) - int((group / "memory.current").read_text()))
                if (group / "cpu.max").is_file():
                    quota, period = (group / "cpu.max").read_text().split()
                    if quota != "max":
                        cpus = min(cpus, int(quota) / int(period))
                group = group.parent
        if time.monotonic() >= self.next_gpu and os.getenv("TILEFLOW_ROUTE") == "auto":
            self.gpu = device()
            self.next_gpu = time.monotonic() + 5
        service_busy = None
        if self.service_group and (self.group / "cpu.stat").exists():
            stamp = time.monotonic()
            usage = numbers(self.group / "cpu.stat")["usage_usec"]
            if self.cpu_counter:
                before, old = self.cpu_counter
                service_busy = (usage - old) / 1e6 / (stamp - before) / cpus * 100
            self.cpu_counter = (stamp, usage)
        killed = self.kills()
        pressure = killed > self.last_kills
        self.last_kills = killed
        return (
            dict(
                cpu_pct=busy,
                service_cpu_pct=service_busy,
                cpu_budget=cpus,
                host_memory_pct=100 * (1 - info["MemAvailable"] / info["MemTotal"]),
                headroom=max(headroom, 0),
                gpu=self.gpu,
                oom_kills=killed,
            ),
            pressure,
        )


def cpu_capacity(ceiling, sample):
    # A quota-limited service can saturate its allocation on an otherwise idle host.
    busy = max(sample.get("cpu_pct") or 0, sample.get("service_cpu_pct") or 0)
    return max(1, ceiling // 2) if busy >= 85 else ceiling


GOALS = ("eco", "balanced", "performance")


def current_goal(root):
    try:
        selected = (root / "route-goal").read_text().strip()
    except FileNotFoundError:
        selected = os.getenv("TILEFLOW_GOAL", "balanced")
    return selected if selected in GOALS else "balanced"


def goal_capacity(cap, goal, cpus=None):
    if goal == "eco":
        return min(cap, 2)
    if goal == "balanced" and cpus:
        # Allow overlap with I/O but bound oversubscription on small servers.
        return min(cap, max(1, math.ceil(2 * cpus)))
    return cap


def choose_route(width, height, operation, snapshot, budget, backend, goal="balanced"):
    """Minimize dispatch waves, then a proxy for work lost on a single failed tile."""
    headroom = snapshot.get("headroom", 0)
    if budget:
        headroom = min(headroom, budget - charged_memory(snapshot))
    headroom -= 32 * MIB
    slots = snapshot.get("maximum", 1) if snapshot.get("automatic") else snapshot.get("active_limit", 1)
    slots = cpu_capacity(slots, snapshot)
    if snapshot.get("automatic"):
        slots = goal_capacity(slots, goal, snapshot.get("cpu_budget"))
    slots = min(slots, max(1, headroom // (16 * MIB)))
    halo = {"gaussian": 2, "median": 1, "sobel": 1}.get(operation, 0)

    def cost(side):
        count = tile_count(width, height, side)
        waves = math.ceil(count / slots)
        chunk = min(width, side) * min(height, side)
        # Relative cost only, not a time prediction. Small blocks have more borders.
        weight = {"median": 9, "gaussian": 6, "sobel": 3}.get(operation, 1)
        work = weight * (min(width, side) + 2 * halo) * (min(height, side) + 2 * halo)
        dispatch, redo = {"eco": (0.12, 0.05), "balanced": (0.005, 0.5), "performance": (0.002, 0.1)}[
            goal
        ]
        scale = 8_000_000 if goal == "performance" else 32_000_000
        return waves * (1 + work / scale) + count * dispatch + redo * chunk / (width * height)

    sides = [v for v in (64, 128, 256, 512, 1024) if tile_count(width, height, v) <= 128]
    if not sides:
        sides = [1024]
    # Single-wave fast path. Keep expensive neighborhoods tiled above 1K.
    if max(width, height) <= 1024:
        side = next(v for v in sides if v >= max(width, height))
    elif (
        operation in ("gray", "invert")
        and max(width, height) <= 2048
        and headroom >= 96 * MIB
        and not snapshot.get("degraded")
        and not snapshot.get("ready")
        and goal != "eco"
    ):
        side = 2048
    else:
        side = min(sides, key=cost)
    gpu = snapshot.get("gpu")
    allow_gpu = (
        goal != "eco"
        and backend != "cpu"
        and operation == "gaussian"
        and min(width, height) >= 2048
        and side == 1024
        and gpu
        and gpu["free_mib"] >= 512
        and gpu["busy_pct"] < 70
        and headroom >= 256 * MIB
        and not snapshot.get("degraded")
    )
    planned = min(slots, tile_count(width, height, side))
    if allow_gpu:
        planned = min(planned, max(1, headroom // (128 * MIB)), max(1, (gpu["free_mib"] - 256) // 128))
    return dict(
        side=side,
        backend="auto" if allow_gpu else "cpu",
        planned_slots=planned,
        tiles=tile_count(width, height, side),
        cpu_pct=snapshot.get("cpu_pct"),
        headroom_mib=max(0, headroom // MIB),
        gpu=gpu,
        mode="auto",
        goal=goal,
    )
