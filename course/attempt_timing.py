"""Phase timings from one host's Afanasy event logs (millisecond wall clock)."""
from collections import defaultdict
import math
import statistics


def latency_summary(values):
    values = sorted(values)
    return {
        "n": len(values),
        "median": statistics.median(values) if values else None,
        "p95": values[math.ceil(0.95 * len(values)) - 1] if len(values) >= 20 else None,
        "max": values[-1] if values else None,
    }


def elapsed(first, last):
    if first is None or last is None:
        return None
    difference = last["time_ms"] - first["time_ms"]
    return difference if difference >= 0 else None


def union_ms(intervals):
    total = 0
    end = None
    for start, stop in sorted(intervals):
        total += stop - start if end is None else max(0, stop - max(start, end))
        end = stop if end is None else max(end, stop)
    return total


def attempt_timings(events_by_job, workers, complete_batch):
    """Each group is one physical job generation. Failed attempts have no commit lag.

    Worker busy time is the union per assigned render of native started -> render
    observed child exit intervals. Includes I/O, waits and child reaping latency.
    Denominator is configured render slots x first queued -> final committed. A
    fraction is available only for a complete batch with all attempts attributable.
    """
    attempts = defaultdict(dict)
    queues, commits = [], []
    for job, records in enumerate(events_by_job):
        for e in records:
            state = e["state"]
            if state == "queued":
                queues.append(e["time_ms"])
            if state == "committed":
                commits.append(e["time_ms"])
            if state.startswith(("exit-", "signal-")):
                state = "exit"
            if state not in {"dispatched", "started", "exit", "committed"}:
                continue
            key = (job, e["tile"], e["attempt"])
            phases = attempts[key]
            # Duplicate observations are ambiguous, even if they share a timestamp.
            phases[state] = None if state in phases else e

    slots = {f"image-render-{n}": [] for n in range(workers)}
    dispatch_lags, native_lifetimes, commit_lags = [], [], []
    covered = failed_exits = 0
    first = min(queues) if queues and complete_batch else None
    last = max(commits) if commits and complete_batch else None
    span = last - first if first is not None and last is not None and last > first else None
    for phases in attempts.values():
        dispatch, start, exit_event, commit = (phases.get(k) for k in ("dispatched", "started", "exit", "committed"))
        lag = elapsed(dispatch, start)
        if lag is not None:
            dispatch_lags.append(lag)
        lifetime = elapsed(start, exit_event)
        matching_pid = (start and exit_event and start.get("pid", 0) > 0
                        and start["pid"] == exit_event.get("pid"))
        if lifetime is not None and matching_pid:
            native_lifetimes.append(lifetime)
            worker = dispatch.get("worker") if dispatch else None
            within_window = span is None or first <= start["time_ms"] <= exit_event["time_ms"] <= last
            if worker in slots and lag is not None and within_window:
                slots[worker].append((start["time_ms"], exit_event["time_ms"]))
                covered += 1
        if exit_event is not None and exit_event["state"] != "exit-0":
            failed_exits += 1
            continue
        lag = elapsed(exit_event, commit)
        if lag is not None and (start is None or matching_pid):
            commit_lags.append(lag)

    busy_ms = {worker: union_ms(intervals) for worker, intervals in slots.items()}
    raw_ms = sum(end - start for intervals in slots.values() for start, end in intervals)
    denominator = span * workers if span is not None and workers > 0 else None
    fraction = (sum(busy_ms.values()) / denominator
                if denominator and attempts and covered == len(attempts) else None)
    return dict(attempts=len(attempts), failed_exits=failed_exits,
                dispatch_to_start_ms=latency_summary(dispatch_lags),
                start_to_observed_exit_ms=latency_summary(native_lifetimes),
                successful_exit_to_durable_commit_ms=latency_summary(commit_lags),
                worker_busy=dict(covered_attempts=covered, window_start_ms=first, window_end_ms=last,
                                 configured_slots=workers, denominator_slot_ms=denominator,
                                 per_render_observed_union_ms=busy_ms, overlap_removed_ms=raw_ms-sum(busy_ms.values()),
                                 fraction=fraction))
