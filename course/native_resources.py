"""Linux /proc observations scoped to the native daemons of one Afanasy trial."""
from pathlib import Path
from threading import Event, Thread
from time import monotonic_ns


def process_stat(node):
    # A command name in parentheses can contain spaces or ')'.
    fields = (node / "stat").read_text(errors="replace").rsplit(")", 1)[1].split()
    return int(fields[1]), int(fields[3]), int(fields[19])  # PPID, session, start ticks


def process_snapshot(roots, root_start_ticks=None):
    roots = set(roots)
    proc = Path("/proc")
    table = {}
    for node in proc.iterdir():
        if node.name.isdecimal():
            try:
                table[int(node.name)] = process_stat(node)
            except (FileNotFoundError, ProcessLookupError, PermissionError):
                continue
    if root_start_ticks and any(pid not in table or table[pid][2] != started
                                for pid, started in root_start_ticks.items()):
        raise RuntimeError("a persistent native daemon exited")
    # Each integration daemon leads a private session. This includes orphaned
    # native children in that session, and descendants that made a new session.
    members = roots | {pid for pid, (_, session, _) in table.items() if session in roots}
    while True:
        children = {pid for pid, (parent, _, _) in table.items() if parent in members}
        if children <= members:
            break
        members.update(children)

    rows = []
    for pid in sorted(members.intersection(table)):
        node = proc / str(pid)
        try:
            status = dict(line.split(":", 1) for line in (node / "status").read_text().splitlines())
            try:
                fds = sum(1 for _ in (node / "fd").iterdir())
            except PermissionError:
                if pid in roots:
                    raise
                fds = None
            if process_stat(node)[2] != table[pid][2]:
                continue  # A PID was reused after the initial tree scan.
            rows.append(dict(pid=pid, ppid=int(status["PPid"]), name=status["Name"].strip(),
                             zombie=status["State"].strip().startswith("Z"), fds=fds,
                             rss_kib=int(status.get("VmRSS", "0").split()[0])))
        except (FileNotFoundError, ProcessLookupError):
            continue
    if not roots <= {r["pid"] for r in rows if not r["zombie"]}:
        raise RuntimeError("a persistent native daemon exited")
    return dict(processes=len(rows), workers=sum(r["name"] == "af-image-worker" for r in rows),
                zombies=sum(r["zombie"] for r in rows), fds=sum(r["fds"] for r in rows if r["fds"] is not None),
                unreadable_fd_counts=sum(r["fds"] is None for r in rows),
                rss_kib=sum(r["rss_kib"] for r in rows), daemons=[r for r in rows if r["pid"] in roots],
                descendants=[r for r in rows if r["pid"] not in roots])


class ResourceSampler:
    def __init__(self, root_pids, interval_s=0.1):
        if not root_pids or interval_s <= 0:
            raise ValueError("native roots and a positive sampling interval are required")
        self.roots = {pid: process_stat(Path("/proc") / str(pid))[2] for pid in root_pids}
        self.interval_s = interval_s
        self.samples = []
        self.error = None
        self.done = Event()
        self.thread = Thread(target=self._run, name="native-resource-sampler", daemon=True)

    def _sample(self):
        row = process_snapshot(self.roots, self.roots)
        self.samples.append(dict(monotonic_ns=monotonic_ns(), processes=row["processes"],
                                 workers=row["workers"], zombies=row["zombies"], rss_kib=row["rss_kib"],
                                 fds=row["fds"] if not row["unreadable_fd_counts"] else None))

    def _run(self):
        try:
            while not self.done.wait(self.interval_s):
                self._sample()
        except (OSError, RuntimeError, ValueError) as exc:
            self.error = str(exc)

    def start(self):
        self._sample()  # Include the live idle daemons before the first submission.
        self.thread.start()

    def stop(self):
        self.done.set()
        if self.thread.ident is not None:
            self.thread.join()
        if self.error:
            raise RuntimeError(self.error)
        complete_fds = [r["fds"] for r in self.samples if r["fds"] is not None]
        return dict(root_pids=sorted(self.roots), interval_ms=self.interval_s * 1000,
                    scope="native server/render trees; summed per-process RSS includes shared pages",
                    peak_note="Sampled peaks can miss short-lived children and between-sample maxima.",
                    sample_count=len(self.samples), complete_fd_samples=len(complete_fds),
                    peak_rss_kib=max((r["rss_kib"] for r in self.samples), default=None),
                    peak_fds=max(complete_fds, default=None),
                    peak_processes=max((r["processes"] for r in self.samples), default=None), samples=self.samples)
