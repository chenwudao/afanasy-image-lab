"""Bounded restarts for child services owned by one TileFlow launcher."""

from collections import defaultdict, deque
import ctypes
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time

from memory_manager import atomic_text


class Supervisor:
    def __init__(self, root):
        self.root = root
        self.children = {}
        self.commands = {}
        self.failures = defaultdict(deque)
        self.log = root / "service-events.jsonl"
        # Adopt calculation children left by a crashed afrender.
        if sys.platform == "linux":
            if ctypes.CDLL(None).prctl(36, 1, 0, 0, 0) != 0:  # PR_SET_CHILD_SUBREAPER
                raise RuntimeError("cannot enable orphan reaping")

    def launch(self, command, name):
        with (self.root / (name + ".log")).open("a") as stream:
            child = subprocess.Popen(
                command,
                env=dict(os.environ, AF_HOSTNAME=name),
                stdout=stream,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
        self.children[name] = child
        self.commands[name] = command
        return child

    def record(self, name, reason, **fields):
        entry = dict(time_ms=time.time_ns() // 1000000, service=name, reason=reason, **fields)
        with self.log.open("a") as stream:
            print(json.dumps(entry), file=stream, flush=True)

    def reduce_pressure(self):
        atomic_text(self.root / "slot-mode", "fixed")
        atomic_text(self.root / "active-slots", 1)
        atomic_text(self.root / "trim-pool", 1)
        atomic_text(self.root / "cpu-fallback", 1)
        self.record("cluster", "memory_pressure", active_slots=1)

    def reap(self):
        children = Path(f"/proc/self/task/{os.getpid()}/children")
        if not children.exists():
            return
        managed = {p.pid for p in self.children.values()}
        for pid in map(int, children.read_text().split()):
            if pid not in managed:
                try:
                    reaped, _ = os.waitpid(pid, os.WNOHANG)
                    if reaped:
                        (self.root / f"resident-{reaped}").unlink(missing_ok=True)
                except ChildProcessError:
                    pass

    def tick(self, wait_for_server, request):
        self.reap()
        for name, child in list(self.children.items()):
            code = child.poll()
            if code is None:
                continue
            # Afanasy rejects a replacement while its predecessor still owns
            # the registered name. Let the server requeue outstanding attempts.
            if name.startswith("image-render-"):
                renders = request({"get": {"type": "renders"}}).get("renders", [])
                if any(r["name"] == name and "ONL" in r.get("state", "").split() for r in renders):
                    continue
            self.record(name, "exit", pid=child.pid, code=code)
            recent = self.failures[name]
            now = time.monotonic()
            while recent and recent[0] < now - 60:
                recent.popleft()
            if len(recent) >= 3:
                self.record(name, "restart_limit")
                raise RuntimeError(f"{name} failed repeatedly; inspect {self.log}")
            recent.append(now)
            time.sleep(0.2 * 2 ** (len(recent) - 1))
            replacement = self.launch(self.commands[name], name)
            if name == "image-manager":
                wait_for_server(replacement)
            self.record(name, "restart", previous=child.pid, pid=replacement.pid)

    def shutdown(self):
        for child in reversed(list(self.children.values())):
            if child.poll() is None:
                try:
                    os.killpg(child.pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass
            try:
                child.wait(timeout=5)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(child.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                child.wait()
        self.reap()
