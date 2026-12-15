"""Verify native admission/dispatch order on a homogeneous, fault-free benchmark farm."""
from collections import Counter
import heapq


def audit_schedule(policy, jobs):
    """jobs supplies (priority, expected tile count or None, event records).

    Both sequences are global but independent. Order admissions against other
    admissions, and dispatches against other dispatches. A mixed-priority
    decision additionally needs a strictly earlier admission timestamp.
    """
    if policy not in {"fifo", "priority", "sjf", "fair", "weighted", "aging", "adaptive"}:
        raise ValueError("unsupported policy")
    entered, sent, priorities = {}, {}, {}
    limited=set()
    ready_numbers, dispatch_numbers = set(), set()
    errors = Counter()
    unknown_sizes = retries = total = 0
    for job, (priority, expected, records) in enumerate(jobs):
        priorities[job] = priority
        if expected is None:
            unknown_sizes += 1
        else:
            total += expected
        seen = Counter()
        for e in records:
            state = e["state"]
            if state == "requeued" or (state == "dispatched" and e.get("attempt", 1) > 1):
                retries += 1
                continue
            if state not in ("queued", "dispatched"):
                continue
            key = (job, e["tile"])
            table, numbers = (entered, ready_numbers) if state == "queued" else (sent, dispatch_numbers)
            seq = e.get("dispatch_sequence")
            expected_attempt = 0 if state == "queued" else 1
            if (not isinstance(seq, int) or seq <= 0 or seq in numbers or key in table
                    or e.get("attempt") != expected_attempt):
                errors["duplicate_or_invalid_" + state] += 1
                continue
            if expected is not None and not 0 <= key[1] < expected:
                errors["unexpected_tile"] += 1
                continue
            if state=="dispatched" and e.get("decision",{}).get("quota_limited"):
                d=e["decision"]
                slots=d["slots"]
                if priority=="normal" and d["both_ready"] and (
                    (slots==1 and d["high_streak"]>=3) or
                    (slots>1 and d["urgent_running"]>=slots-(slots+3)//4)):
                    limited.add(key)
                else:
                    errors["invalid_quota"]+=1
            table[key] = (seq, e["time_ms"])
            numbers.add(seq)
            seen[state] += 1
        if expected is not None:
            for state in ("queued", "dispatched"):
                errors["missing_" + state] += expected - seen[state]

    matched = entered.keys() & sent.keys()
    errors["unmatched_tiles"] += len(entered.keys() ^ sent.keys())
    ordered = sorted(matched, key=lambda key: sent[key][0])
    # Each item stores the most recently observed maximum admission sequence.
    greatest, previous_job = {}, {}
    comparisons = cross_job = inversions = 0
    examples = []
    waiting = {"high": [], "normal": []}
    for key, (_, timestamp) in entered.items():
        waiting[priorities[key[0]]].append((timestamp, key))
    for queue in waiting.values():
        heapq.heapify(queue)
    dispatched = set()
    checks = skipped = ties = high_picks = 0
    # A backwards wall-clock jump makes cross-stream timestamp evidence ambiguous.
    monotonic = all(all(a[1] <= b[1] for a, b in zip(seq, seq[1:]))
                    for seq in (sorted(entered.values()), sorted(sent.values())))
    monotonic = monotonic and all(entered[k][1] <= sent[k][1] for k in matched)
    for key in ordered:
        job = key[0]
        cls = priorities[job] if policy in ("fifo", "priority") else job
        seq, _ = entered[key]
        if cls in greatest:
            comparisons += 1
            cross_job += previous_job[cls] != job
            if seq < greatest[cls][0]:
                inversions += 1
                if len(examples) < 5:
                    examples.append(dict(rule="fifo", earlier_admitted=key,
                                         dispatched_ahead=greatest[cls][1]))
        if cls not in greatest or seq > greatest[cls][0]:
            greatest[cls] = (seq, key)
        previous_job[cls] = job
        if monotonic and key not in limited:
            normal = priorities[job] == "normal"
            checks += normal
            competing = waiting["high" if normal else "normal"]
            while competing and competing[0][1] in dispatched:
                heapq.heappop(competing)
            if competing:
                admission, other = competing[0]
                when = sent[key][1]
                if not normal:
                    high_picks += admission < when
                elif admission < when:
                    skipped += 1
                    if len(examples) < 5:
                        examples.append(dict(rule="priority", normal_dispatched=key, high_waiting=other))
                elif admission == when:
                    ties += 1   # No older high was proven ready. This tie cannot fail the trial.
        dispatched.add(key)
    record_errors = {k: v for k, v in errors.items() if v}
    complete = not unknown_sizes and not record_errors and not retries and total > 0
    # This gate is meaningful only for this benchmark's immediately eligible, identical slots.
    ok = None
    if not retries:
        if record_errors or inversions or skipped:
            ok = False
        elif complete and (monotonic or len(set(priorities.values())) <= 1):
            ok = True
    return dict(policy=policy, known_expected_tiles=total, jobs_with_unknown_size=unknown_sizes,
                matched_tiles=len(matched), record_errors=record_errors, retry_events=retries,
                coverage_complete=complete, fifo_comparisons=comparisons, cross_job_boundaries=cross_job,
                fifo_out_of_order_dispatches=inversions, timestamps_ordered=monotonic,
                quota_reserved_grants=len(limited), normal_dispatches_checked=checks, normal_dispatches_skipping_ready_high=skipped,
                high_dispatches_ahead_of_already_ready_normal=high_picks,
                normal_dispatches_with_only_same_ms_high=ties, examples=examples,
                ok=ok)
