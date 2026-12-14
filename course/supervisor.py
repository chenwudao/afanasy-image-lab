"""Bounded restarts for child services owned by one ImageNexus launcher."""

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

    def retire_render(self, index):
        name = f"image-render-{index}"
        child = self.children[name]
        if child.poll() is None:
            child.terminate()
            try:
                child.wait(timeout=2)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()
        del self.children[name]
        self.commands.pop(name, None)
        self.failures.pop(name, None)

    def resize_workers(self, monitor, request):
        """Drain before retiring. Only this supervisor starts or stops its own renders."""
        from cluster_driver import worker_holds
        from resource_settings import read_json
        pending = self.root / "workers.pending"
        change = read_json(pending)
        target, old = change["workers"], monitor.cap
        holds = self.root / "worker-holds"
        held = set(change.get("held", worker_holds(self.root)))
        def write_holds(indices):
            atomic_text(holds, " ".join(map(str, sorted(indices))))

        def finish(error=None):
            write_holds({i for i in held if i < monitor.cap})
            atomic_text(self.root / "workers.result", json.dumps(dict(
                token=change["token"], workers=monitor.cap, error=error)))
            pending.unlink()

        if (self.root / "cpu-fallback").exists():
            for i in range(old, target):
                if f"image-render-{i}" in self.children:
                    self.retire_render(i)
            return finish("memory_protection")
        if target < old and "held" not in change:
            if not set(range(target)) - held:
                return finish("last_worker")
            change["held"] = sorted(held)
            atomic_text(pending, json.dumps(change))
            write_holds(held.union(range(target, old)))
            return  # Let the native scheduler observe the holds before checking tasks.
        if target > old and "started" not in change:
            change.update(started=time.monotonic(), held=sorted(held))
            atomic_text(pending, json.dumps(change))
            # Keep new renders out of the work queue until the full group registers.
            write_holds(held.union(range(old, target)))
            try:
                for i in range(old, target):
                    self.launch(["afrender"], f"image-render-{i}")
            except OSError:
                for i in range(old, target):
                    if f"image-render-{i}" in self.children:
                        self.retire_render(i)
                return finish("worker_launch")
        renders = request({"get": {"type": "renders"}}).get("renders", [])
        online = {r["name"]: r for r in renders if "ONL" in r.get("state", "").split()}
        if target > old:
            if not all(f"image-render-{i}" in online for i in range(old, target)):
                if time.monotonic() - change["started"] < 15:
                    return
                for i in range(old, target):
                    self.retire_render(i)
                return finish("worker_launch")
        elif target < old:
            if not any(f"image-render-{i}" in online for i in set(range(target)) - held):
                return finish("last_worker")
            for i in range(target, old):
                render = online.get(f"image-render-{i}")
                if not render:
                    return finish("worker_offline")
                if render.get("tasks"):
                    return
            for i in reversed(range(target, old)):
                self.retire_render(i)
        if monitor.slots.exists() and int(monitor.slots.read_text()) > target:
            atomic_text(monitor.slots, target)
        monitor.cap = target
        settings = self.root / "resources.json"
        saved = read_json(settings, dict(mode=os.environ.get("TILEFLOW_RESOURCE_MODE", "auto"), manual={}))
        if saved["mode"] == "auto":
            saved["goal"] = (self.root / "route-goal").read_text().strip()
        saved["manual"]["workers"] = target
        atomic_text(settings, json.dumps(saved))
        finish()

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
