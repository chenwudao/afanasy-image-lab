"""Live, admin-only process membership, restricted to the launcher's sampled PIDs."""
import os
from pathlib import Path
import threading
import time

from memory_manager import _assignment


# Only publish known role labels. Never send arguments, environments or arbitrary thread names.
THREADS = {
    "tileflow-source": ("memory", "source"),
    "source-budget": ("memory", "budget"),
    "admission-recovery": ("maintenance", "recovery"),
    "online-calibration": ("maintenance", "calibration"),
    "disk-backup": ("maintenance", "timer"),
    "vault-copy": ("backup", "copy"),
    "vault-restore": ("backup", "restore"),
    "vault-verify": ("backup", "verify"),
    "vault-mount": ("io", "mount"),
}


def stat(path):
    fields = (path/"stat").read_bytes().rsplit(b")",1)[1].split()
    if fields[0] in (b"Z", b"X"):
        raise ProcessLookupError()
    return int(fields[19]), int(fields[11])+int(fields[12]), fields[0].decode("ascii")


def classify(name, command=b""):
    if name == "afserver":
        return "scheduler", name
    if name == "afrender":
        return "renders", name
    if name == "af-image-worker":
        return "workers", name
    if name == "af-image-fs":
        if command in (b"backup", b"restore"):
            return "backup", command.decode()
        if command in (b"repack", b"init"):
            return "maintenance", "volume"
        return "io", name
    if name == "sh":
        return "maintenance", name
    return "services", name


def apportion(row, previous, current):
    """Split out named service threads. Never add thread memory to the process PSS."""
    pid = (row["pid"],row["started"])
    ticks = row.pop("ticks")
    current[pid] = ticks
    elapsed = ticks - previous.get(pid,ticks)
    total = row.get("cpu_pct")
    remaining = round(total*100) if total is not None else None
    for task in row["threads"]:
        key = (*pid,task["tid"],task["started"],task["role"])
        current[key] = task["ticks"]
        delta = task["ticks"] - previous.get(key,task["ticks"])
        task["cpu_seconds"] = round(task.pop("ticks") / os.sysconf("SC_CLK_TCK"),2)
        if "category" not in task:
            continue
        task["cpu_pct"] = None
        if remaining is not None and key in previous and delta >= 0:
            # /proc rounds to ticks and a thread may exit between two reads.
            # Bound attributed CPU by the sampled process total, even at tick boundaries.
            share = min(remaining,round(total*100*delta/elapsed)) if elapsed>0 else 0
            task["cpu_pct"] = share/100
            remaining -= share
    row["cpu_pct"] = remaining/100 if remaining is not None else None


class Activity:
    def __init__(self, store):
        self.store = store
        self.lock = threading.Lock()
        self.previous = {}
        self.stamp = None
        self.rows = []

    def sample(self, memory):
        # Reuse a single interval for all dashboards; a second tab must not reset CPU counters.
        with self.lock:
            stamp = memory.get("time_ms")
            if not stamp or abs(time.time()*1000-stamp)>10000:
                self.previous, self.rows, self.stamp = {}, [], None
                return []
            if stamp == self.stamp:
                return self.rows
            if self.stamp and (stamp < self.stamp or stamp-self.stamp>5000):
                self.previous = {}
            roles = {t.native_id: THREADS[t.name] for t in threading.enumerate()
                     if t.name in THREADS and t.is_alive()}
            current, rows, seen = {}, [], set()
            for item in memory.get("process_rows",[]):
                pid = item["pid"]
                if pid in seen:
                    continue
                try:
                    row = self.read(item,roles)
                except (OSError,ValueError,IndexError):
                    continue  # Exited or reused between the launcher sample and the Web request.
                seen.add(pid)
                apportion(row,self.previous,current)
                rows.append(row)
            self.stamp, self.rows, self.previous = stamp, rows, current
            return rows

    def read(self, item, roles):
        pid = item["pid"]
        proc = Path("/proc")/str(pid)
        if stat(proc)[0]!=item["started"]:
            raise ProcessLookupError()
        name = (proc/"comm").read_text().strip()
        if pid == os.getpid():
            name = "web"
        elif item["name"] == "launcher":
            name = "launcher"
        command = b""
        if name == "af-image-fs":
            with (proc/"cmdline").open("rb") as stream:
                command = (stream.read(512).split(b"\0")+[b""])[1]
        category, label = classify(name,command)
        row = dict(item,category=category,name=label,threads=[])
        if name == "af-image-worker":
            try:
                row["assignment"] = _assignment(proc,self.store)
            except OSError:
                row["assignment"] = None
        for task in (proc/"task").iterdir():
            try:
                started,ticks,state = stat(task)
            except (OSError,ValueError,IndexError):
                continue
            tid = int(task.name)
            entry = dict(tid=tid,started=started,state=state,ticks=ticks,
                         role="main" if tid==pid else "thread")
            if pid==os.getpid() and tid in roles:
                entry["category"],entry["role"] = roles[tid]
            row["threads"].append(entry)
        row["threads"].sort(key=lambda e:e["tid"])
        started,row["ticks"],row["state"] = stat(proc)
        if started!=row["started"]:
            raise ProcessLookupError()
        return row
