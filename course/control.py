"""D's local, server-side adapter. Call after checking session role / job ownership."""
import os
from pathlib import Path
import re
import shutil
import signal
import sys


def directory(key, *, root=None):
    if not isinstance(key, str) or not re.fullmatch("[0-9a-f]{32}", key):
        raise ValueError("invalid job key")
    return Path(root if root is not None else os.environ["IMAGE_LAB_ROOT"]) / key


def read_events(key, cursor=0, *, root=None):
    """Return whole TSV records and the next byte offset for this job."""
    if cursor < 0:
        raise ValueError("negative event cursor")
    events = []
    try:
        location = directory(key, root=root)
        stream = (location / "events.tsv").open("rb")
    except FileNotFoundError:
        return cursor, events
    with stream:
        if sys.platform == 'linux':
            import fcntl
            # Match the native writer's exclusive lock while taking a snapshot.
            fcntl.flock(stream, fcntl.LOCK_SH)
        stream.seek(cursor)
        for line in stream:
            if not line.endswith(b"\n"):
                break
            millis, tile, attempt, state, pid, sequence, *worker = line.decode("utf-8").rstrip("\n").split("\t", 7)
            events.append(dict(time_ms=int(millis), tile=int(tile), attempt=int(attempt),
                               state=state, pid=int(pid), dispatch_sequence=int(sequence),
                               worker=worker[0] if worker else None))
            if len(worker)==2 and state=="dispatched":
                mode, rule, priority, size, weight, waited, threshold, streak, mixed, order, *quota = worker[1].split(",")
                events[-1]["decision"] = dict(policy=mode, rule=rule, priority=priority, tiles=int(size),
                    weight=int(weight), waited_ms=int(waited), aging_ms=int(threshold),
                    high_streak=int(streak), both_ready=mixed=="1", ready_order=int(order))
                if len(quota)==4:
                    events[-1]["decision"].update(slots=int(quota[0]), urgent_running=int(quota[1]),
                                                  urgent_limit=int(quota[2]), quota_limited=quota[3]=="1")
            cursor += len(line)
    return cursor, events


def terminate_attempt(key, tile, attempt, pid, *, signum=signal.SIGTERM):
    """Terminate the specified calculation after pinning and validating its identity."""
    directory(key)
    if min(tile, attempt-1, pid-1) < 0:
        raise ValueError("invalid attempt identity")
    descriptor = os.pidfd_open(pid)
    try:
        proc = Path("/proc") / str(pid)
        expected = {f"IMAGE_JOB_KEY={key}", f"AF_TASK_ID={tile}", f"IMAGE_ATTEMPT={attempt}"}
        environ = set((proc / "environ").read_bytes().split(b"\0"))
        worker = shutil.which("af-image-worker")
        if not worker or not (proc / "exe").samefile(worker):
            raise ValueError("PID does not belong to the requested attempt")
        if b"--resident" in (proc / "cmdline").read_bytes().split(b"\0"):
            import fcntl
            with (directory(key).parent / f"resident-{pid}").open("rb") as lease:
                fcntl.flock(lease, fcntl.LOCK_EX)
                if lease.read() != f"{key} {tile} {attempt}".encode():
                    raise ValueError("resident has switched attempts")
                signal.pidfd_send_signal(descriptor, signum)
            return
        if not {item.encode() for item in expected}.issubset(environ):
            raise ValueError("PID does not belong to the requested attempt")
        signal.pidfd_send_signal(descriptor, signum)
    finally:
        os.close(descriptor)
