"""Local, bounded feedback from completed CPU attempts only."""

import json
import math
import threading
import time

from memory_manager import atomic_text


def bucket(w, h, op):
    return (op, (max(w, h) + 255) // 256)


def geometry(w, h, side, slots, compute):
    return ("whole" if w <= side and h <= side else str(side), slots, compute)


def timing(lines, tiles):
    dispatched, committed = {}, {}
    for line in lines.splitlines():
        ns, tile, attempt, state, *_ = line.split("\t")
        if state in ("requeued", "failed", "recovered", "commit_failed", "killed") or int(attempt) > 1:
            return False
        if state in ("dispatched", "committed"):
            group = dispatched if state == "dispatched" else committed
            if tile in group:
                return False
            group[tile] = int(ns)
    if len(committed) < tiles:
        return None
    if dispatched.keys() != committed.keys() or set(committed) != {str(i) for i in range(tiles)}:
        return False
    if any(committed[t] < dispatched[t] for t in dispatched):
        return False
    return (max(committed.values()) - min(dispatched.values())) / 1e6


class Calibration:
    def __init__(self, store):
        self.store = store
        self.pending = {}
        self.lock = threading.Lock()
        self.signal = threading.Event()
        self.table = {}
        self.samples = self.skipped = 0
        self.thread = None

    def learn(self, group, option, ms):
        if not math.isfinite(ms) or ms <= 0 or ms > 30000:
            self.skipped += 1
            return
        options = self.table.setdefault(group, {})
        n, avg = options.get(option, (0, ms))
        bounded = min(2 * avg, max(avg / 2, ms))
        options[option] = (n + 1, 0.8 * avg + 0.2 * bounded)
        self.samples += 1

    def estimate(self, w, h, op):
        with self.lock:
            return dict(self.table.get(bucket(w, h, op), {}))

    def track(self, key, op, w, h, plan):
        if not plan or plan.get("policy") != "profile" or plan["backend"] != "cpu":
            return
        with self.lock:
            if len(self.pending) >= 128:
                self.skipped += 1
                return
            self.pending[key] = (
                bucket(w, h, op),
                geometry(w, h, plan["side"], plan["planned_slots"], plan["compute"]),
                plan["tiles"],
                time.monotonic(),
            )
            if not self.thread:
                self.thread = threading.Thread(target=self.watch, daemon=True, name="online-calibration")
                self.thread.start()
            self.signal.set()

    def collect(self, key):
        with self.lock:
            job = self.pending.get(key)
        if not job:
            return
        group, option, tiles, stamp = job
        try:
            trace = (self.store / key / "profile.tsv").read_text()
            elapsed = timing(trace[: trace.rfind("\n") + 1], tiles)
        except (OSError, ValueError):
            elapsed = None
        if elapsed is None and time.monotonic() - stamp < 120:
            return
        with self.lock:
            if self.pending.pop(key, None):
                if elapsed:
                    self.learn(group, option, elapsed)
                else:
                    self.skipped += 1

    def exclude(self, key):
        # Paused time must not look like a slow operator.
        with self.lock:
            if self.pending.pop(key, None):
                self.skipped += 1

    def snapshot(self):
        with self.lock:
            return dict(
                samples=self.samples,
                skipped=self.skipped,
                pending=len(self.pending),
                groups=len(self.table),
                ready=sum(n >= 3 for v in self.table.values() for n, _ in v.values()),
            )

    def watch(self):
        while True:
            self.signal.wait()
            time.sleep(0.08)
            with self.lock:
                keys = list(self.pending)
                self.signal.clear()
            for key in keys:
                self.collect(key)
            with self.lock:
                if self.pending:
                    self.signal.set()
            try:
                atomic_text(self.store / "online.json", json.dumps(self.snapshot()))
            except OSError:
                pass


def feedback(options, option):
    # Compare only like-for-like samples. No latency extrapolation from the queue.
    n, avg = options.get(option, (0, 0))
    if n < 3:
        return 1.0
    mature = [m for count, m in options.values() if count >= 3]
    if len(mature) < 2:
        return 1.0
    return max(0.85, min(1.15, avg / (sum(mature) / len(mature))))
