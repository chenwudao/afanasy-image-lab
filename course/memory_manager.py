"""Linux resource accounting and bounded, optional read-only source sharing."""

from collections import Counter, OrderedDict
from contextlib import contextmanager
import json
import os
from pathlib import Path
import socket
import struct
import tempfile
from threading import Lock, Thread
import time

from resource_router import Resources, MIB, cpu_capacity, goal_capacity, current_goal


def atomic_text(path, value):
    with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False) as f:
        f.write(str(value))
    os.replace(f.name, path)


class SourcePool:
    """Own immutable inputs. Each receiver retains its own reference until unmap."""

    def __init__(self, capacity, owner_capacity):
        self.capacity = capacity
        self.owner_capacity = min(owner_capacity, capacity)
        self.lock = Lock()
        self.entries = OrderedDict()
        self.used = 0
        self.bytes_by_user = Counter()
        self.hits = self.misses = self.evictions = self.bypassed = 0
        self.listener = None

    def start(self, address):
        self.listener = socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        self.listener.bind("\0" + address)
        self.listener.listen(32)
        Thread(target=self.serve, daemon=True, name="tileflow-source").start()

    def serve(self):
        while True:
            conn, _ = self.listener.accept()
            with conn:
                try:
                    conn.settimeout(0.2)
                    _, uid, _ = struct.unpack(
                        "3i", conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12)
                    )
                    if uid != os.geteuid():
                        continue
                    key = conn.recv(33).decode("ascii")
                    with self.lock:
                        if key not in self.entries:
                            self.misses += 1
                            continue
                        fd, _, _ = self.entries[key]
                        socket.send_fds(conn, [b"R"], [fd])
                        self.entries.move_to_end(key)
                        self.hits += 1
                except (OSError, UnicodeError):
                    continue

    def _drop(self, key):
        fd, owner, size = self.entries.pop(key)
        os.close(fd)
        self.used -= size
        self.bytes_by_user[owner] -= size
        if not self.bytes_by_user[owner]:
            del self.bytes_by_user[owner]

    def discard(self, key):
        with self.lock:
            if key in self.entries:
                self._drop(key)

    def trim(self):
        with self.lock:
            while self.entries:
                self._drop(next(iter(self.entries)))
                self.evictions += 1

    def put(self, key, owner, pixels):
        import fcntl

        size = len(pixels)
        with self.lock:
            if key in self.entries:
                return
            if size > self.owner_capacity or not hasattr(os, "memfd_create"):
                self.bypassed += 1
                return
            while self.bytes_by_user[owner] + size > self.owner_capacity:
                self._drop(next(k for k, (_, who, _) in self.entries.items() if who == owner))
                self.evictions += 1
            while self.used + size > self.capacity:
                self._drop(next(iter(self.entries)))
                self.evictions += 1
            fd = None
            try:
                fd = os.memfd_create("tileflow-rgb", os.MFD_CLOEXEC | os.MFD_ALLOW_SEALING)
                with os.fdopen(fd, "wb", closefd=False) as f:
                    f.write(pixels)
                fcntl.fcntl(
                    fd,
                    fcntl.F_ADD_SEALS,
                    fcntl.F_SEAL_WRITE | fcntl.F_SEAL_GROW | fcntl.F_SEAL_SHRINK | fcntl.F_SEAL_SEAL,
                )
            except OSError:
                if fd is not None:
                    os.close(fd)
                self.bypassed += 1
                return
            self.entries[key] = (fd, owner, size)
            self.used += size
            self.bytes_by_user[owner] += size

    def snapshot(self):
        with self.lock:
            return dict(
                capacity=self.capacity,
                owner_capacity=self.owner_capacity,
                used=self.used,
                entries=len(self.entries),
                hits=self.hits,
                misses=self.misses,
                evictions=self.evictions,
                bypassed=self.bypassed,
            )


class Admission:
    """Reserve transient decode and IPC workspaces before invoking OpenCV."""

    def __init__(self, limit, owner_limit, pool):
        self.limit, self.owner_limit, self.pool = limit, owner_limit, pool
        self.lock = Lock()
        self.users = Counter()
        self.reserved = self.peak = self.refused = 0

    @contextmanager
    def reserve(self, owner, size, resident):
        with self.lock:
            if self.owner_limit and self.users[owner] + size > self.owner_limit:
                self.refused += 1
                raise MemoryError("owner upload memory budget")
            needed = resident + self.reserved + size
            if self.limit and needed <= self.limit < needed + self.pool.snapshot()["used"]:
                self.pool.trim()
            if self.limit and needed > self.limit:
                self.refused += 1
                raise MemoryError("upload memory budget")
            self.reserved += size
            self.users[owner] += size
            self.peak = max(self.peak, self.reserved)
        try:
            yield
        finally:
            with self.lock:
                self.reserved -= size
                self.users[owner] -= size
                if not self.users[owner]:
                    del self.users[owner]

    def snapshot(self):
        with self.lock:
            return dict(
                limit=self.limit,
                owner_limit=self.owner_limit,
                reserved=self.reserved,
                peak_reserved=self.peak,
                refused=self.refused,
            )


def workspace_bytes(encoded):
    # Header-only size inspection. OpenCV still validates the complete stream.
    from io import BytesIO
    from PIL import Image

    try:
        with Image.open(BytesIO(encoded), formats=("PNG", "JPEG")) as image:
            w, h = image.size
    except Image.DecompressionBombError as error:
        raise OverflowError("image exceeds pixel limit") from error
    if w * h > 16 * 1024 * 1024:
        raise OverflowError("image exceeds pixel limit")
    # BGR, RGB, wire and native copies plus possible shared input and encoded buffers.
    return w * h * 3 * 6 + len(encoded) * 3 + MIB


def memory_sample(pids):
    """Read only this console's process tree, excluding independent preset clusters."""
    pending = list(pids)
    seen = set()
    totals = Counter()
    breakdown = Counter()
    for pid in pending:
        if pid in seen:
            continue
        seen.add(pid)
        proc = Path("/proc") / str(pid)
        try:
            fields = (proc / "stat").read_text().rsplit(")", 1)[1].split()
            status = (proc / "smaps_rollup").read_text().splitlines()
            memory = {
                line.split(":")[0]: int(line.split()[1]) * 1024
                for line in status
                if line.startswith(("Pss:", "Rss:", "SwapPss:"))
            }
            name = (proc / "comm").read_text().strip()
            label = "launcher" if pid == pids[0] else "web" if pid == pids[-1] else name
            breakdown[label] += memory["Pss"]
            totals.update(
                pss=memory["Pss"],
                rss=memory["Rss"],
                swap=memory.get("SwapPss", 0),
                virtual=int(fields[20]),
                minor=int(fields[7]) + int(fields[8]),
                major=int(fields[9]) + int(fields[10]),
                processes=1,
            )
            totals.update(open_fds=sum(1 for _ in (proc / "fd").iterdir()))
            for thread in (proc / "task").iterdir():
                for child in (thread / "children").read_text().split():
                    if (Path("/proc") / child / "comm").read_text().strip() in (
                        "af-image-worker",
                        "af-image-fs",
                        "sh",
                    ):
                        pending.append(int(child))
        except (OSError, ValueError, KeyError):
            continue
    return dict(totals, by_process=dict(breakdown))


def target_slots(cap, pending, active, available, slot_bytes):
    by_memory = max(1, active + available // slot_bytes)
    return min(cap, max(1, pending + active), by_memory)


class Monitor:
    def __init__(self, root, cap, limit, automatic):
        self.root, self.cap, self.limit = root, cap, limit
        self.resources = Resources()
        self.mode = root / "slot-mode"
        self.slots = root / "active-slots"
        path = root / "storage-metrics.tsv"
        self.offset = path.stat().st_size if path.exists() else 0
        self.io = Counter()
        self.history = []
        self.fd_peak = 0
        self.target = cap
        self.shrink_count = 0
        if automatic:
            self.target = 1
            atomic_text(self.slots, 1)
        atomic_text(self.mode, "auto" if automatic else "fixed")

    def collect_io(self):
        path = self.root / "storage-metrics.tsv"
        if not path.exists():
            return
        import fcntl

        with path.open("r+b") as stream:
            fcntl.flock(stream, fcntl.LOCK_EX)
            if stream.seek(0, os.SEEK_END) < self.offset:
                self.offset = 0
            stream.seek(self.offset)
            for line in stream:
                if not line.endswith(b"\n"):
                    break
                self.offset += len(line)
                cells = line.split(b"\t")
                if len(cells) == 13:
                    try:
                        self.io.update(
                            accesses=int(cells[9]),
                            hits=int(cells[10]),
                            preads=int(cells[11]),
                            metadata_preads=int(cells[12]),
                            reads=int(cells[2] == b"read"),
                            writes=int(cells[2] == b"write"),
                            persist_ns=int(cells[7]),
                            lock_wait_ns=int(cells[3]) if cells[2] == b"write" else 0,
                        )
                    except ValueError:
                        continue
            # Rotate only the console's already-accounted trace, under the same lock as writers.
            if self.offset >= 16 * MIB and self.offset == os.fstat(stream.fileno()).st_size:
                stream.truncate(0)
                self.offset = 0

    def sample(self, pids, request):
        mem = memory_sample(pids)
        observation,pressure = self.resources.sample()
        mem.update(observation, degraded=(self.root/"cpu-fallback").is_file(),route=os.getenv("TILEFLOW_ROUTE","legacy"))
        self.collect_io()
        automatic = self.mode.read_text().strip() == "auto"
        self.target = int(self.slots.read_text()) if self.slots.exists() else self.cap
        if automatic:
            jobs = request({"get": {"type": "jobs"}}).get("jobs", [])
            ready = sum(
                b.get("p_tasks_ready", 0)
                for j in jobs
                if "OFF" not in j.get("state", "").split()
                for b in j.get("blocks", [])
                if b.get("service") == "image_tile"
            )
            renders = request({"get": {"type": "renders"}}).get("renders", [])
            busy = sum(bool(r.get("tasks")) for r in renders)
            workspace = 128 * MIB if os.getenv("IMAGE_LAB_BACKEND") in ("cuda", "auto") else 16 * MIB
            available = self.limit - mem.get("pss", 0) - 32 * MIB if self.limit else self.cap * workspace
            available = min(available,mem["headroom"]-32*MIB)
            cpu_cap = goal_capacity(cpu_capacity(self.cap,mem),current_goal(self.root),
                                    mem.get("cpu_budget") if mem["route"]=="auto" else None)
            goal = target_slots(cpu_cap, ready, busy, available, workspace)
            self.shrink_count = self.shrink_count + 1 if goal < self.target else 0
            if goal > self.target or self.shrink_count >= 3 or available < 0:
                self.target = goal
                if self.mode.read_text().strip() == "auto":
                    atomic_text(self.slots, goal)
            mem.update(ready=ready, busy=busy, estimated_slot_bytes=workspace)
        if self.limit and mem.get("pss", 0) > self.limit:
            atomic_text(self.root / "trim-pool", "1")
        self.history = (self.history + [mem.get("pss", 0)])[-60:]
        self.fd_peak = max(self.fd_peak, mem.get("open_fds", 0))
        mem.update(
            fd_peak=self.fd_peak,
            samples=self.history,
            peak=max(self.history),
            time_ms=int(time.time() * 1000),
            maximum=self.cap,
            active_limit=self.target,
            automatic=automatic,
            io=dict(self.io),
        )
        atomic_text(self.root / "memory.json", json.dumps(mem))
        # Bounded server-level telemetry, kept separately from private job event logs.
        trace = self.root / "usage.jsonl"
        try:
            if trace.exists() and trace.stat().st_size >= 4*MIB:
                os.replace(trace,self.root/"usage.previous.jsonl")
            with trace.open("a",encoding="utf-8") as output:
                output.write(json.dumps({"time_ms":mem["time_ms"],"mib":round(mem.get("pss",0)/MIB,2),
                    "cpu":mem.get("cpu_pct"), "busy":mem.get("busy"),"ready":mem.get("ready")})+"\n")
        except OSError:
            pass
        return pressure
