"""Compare no fault, native single-tile repair, and a whole-image restart on Linux.

Run after building afserver, afrender, af-image-worker and af-image-fs and adding
them to PATH. Each arm uses its own four-render cluster and inode image. The same
last tile pauses after computing but before staging. With every other tile
committed, the driver releases or kills that calculation, then submits one peer
job for another owner. Only the whole-image arm disables native tile retries on
the first generation. After native failure detection it submits the same input
under a fresh key. All normal work and replacement attempts have zero demo delay.
"""
import argparse
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import platform
import signal
import statistics
import tempfile
import time

import cv2
import numpy as np

from control import read_events, terminate_attempt
from image_acceptance import serial_reference
from image_store import names, read
from integration import OUT, shutdown, start, until
from submit import submit


ARMS = ("no_fault", "tile_retry", "whole_image")
SIDE = 64
TARGET_TILES = 9
VICTIM = TARGET_TILES - 1
PEER_TILES = 6


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def fixture(width, height, seed, operation, owner):
    y, x = np.indices((height, width))
    bgr = np.stack(((5*x + y + seed) % 256, (x*y + seed*7) % 256,
                    (3*x + 9*y + seed) % 256), axis=-1).astype(np.uint8)
    ok, encoded = cv2.imencode(".png", bgr)
    require(ok, "fixture encoding failed")
    decoded = cv2.imdecode(encoded, cv2.IMREAD_COLOR)
    arguments = dict(pixels=decoded[:, :, ::-1].tobytes(), width=width, height=height,
                     operation=operation, original=("png", encoded.tobytes()),
                     owner=owner, filename=f"{owner}.png", side=SIDE)
    return arguments, serial_reference(decoded, operation)


def timeline(directory):
    return read_events(directory.name)[1]


def wait_event(directory, state, attempt=1, timeout=120):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        matching = [e for e in timeline(directory) if e["tile"] == VICTIM
                    and e["attempt"] == attempt and e["state"] == state]
        if matching:
            return matching[0]
        time.sleep(0.01)
    raise RuntimeError(f"timed out waiting for tile {VICTIM} attempt {attempt} {state}")


def native_state(job_id):
    import af
    jobs = af.Cmd().getJobList(ids=[job_id]) or []
    return jobs[0].get("state", "").split() if jobs else []


def wait_finished(job_id, failed=False):
    def terminal():
        state = native_state(job_id)
        if "ERR" in state and not failed:
            raise RuntimeError(f"unexpected error for native job {job_id}")
        if "DON" in state and failed:
            raise RuntimeError(f"discarded native job {job_id} was published")
        return ("ERR" if failed else "DON") in state
    until(f"native job {job_id} terminal", terminal, 120)


def pixels_match(directory, expected, expected_tiles):
    png = read(directory, "result.png")
    result = cv2.imdecode(np.frombuffer(png, np.uint8), cv2.IMREAD_UNCHANGED)
    require(result is not None and result.dtype == expected.dtype and result.shape == expected.shape,
            "incorrect result dimensions or type")
    differences = int(np.count_nonzero(np.any(result != expected, axis=2)))
    require(differences == 0, f"{directory.name}: {differences} differing pixels")
    events = timeline(directory)
    expected_set = set(range(expected_tiles))
    commits = [e for e in events if e["state"] == "committed"]
    require(Counter(e["tile"] for e in commits) == Counter(expected_set), "missing or duplicate commits")
    files = set(names(directory))
    require({f"tile-{tile}.rgb" for tile in expected_set} ==
            {f for f in files if f.startswith("tile-") and f.endswith(".rgb")},
            "incorrect published tile files")
    return dict(key=directory.name, sha256=hashlib.sha256(png).hexdigest(),
                compared_pixels=expected.shape[0] * expected.shape[1], differing_pixels=differences,
                queued_ms=min(e["time_ms"] for e in events if e["state"] == "queued"),
                ready_ms=max(e["time_ms"] for e in commits))


def trial(folder, arm, target, peer):
    marker = folder / "pause-before-stage"
    marker.touch()
    os.environ.update(IMAGE_LAB_SCHEDULER="priority", IMAGE_LAB_TEST_GATE_TILE=str(VICTIM),
                      IMAGE_LAB_TEST_GATE_MARKER=str(marker), IMAGE_LAB_DEMO_DELAY_MS="0")
    start(folder, workers=4, image_blocks=4096)
    original_id, original = submit(**target[0], max_retries=0 if arm == "whole_image" else 3)
    gate = wait_event(original, "test-before-stage")
    before = set(range(VICTIM))
    until("all other tiles committed while last tile is gated",
          lambda: {e["tile"] for e in timeline(original) if e["state"] == "committed"} == before, 20)
    saved = {i: hashlib.sha256(read(original, f"tile-{i}.rgb")).hexdigest() for i in sorted(before)}
    require("result.png" not in names(original), "image published before the final tile")

    # The two clocks below are on the single test host. Event TSVs use wall time.
    triggered = time.time_ns() // 1_000_000
    if arm != "no_fault":
        terminate_attempt(original.name, VICTIM, 1, gate["pid"], signum=signal.SIGKILL)
    marker.unlink()
    peer_submit_ms = time.time_ns() // 1_000_000
    peer_id, other = submit(**peer[0])
    target_id, published = original_id, original
    exit_ms = restart_ms = None
    if arm != "no_fault":
        failure = wait_event(original, "signal-9")
        require(failure["pid"] == gate["pid"], "wrong PID exited")
        exit_ms = failure["time_ms"]
    if arm == "whole_image":
        # This is the supervisor observing the server's failure notification.
        # At errors_retries=0 the original cannot race a native retry.
        wait_event(original, "killed")
        target_id, published = submit(**target[0])
        wait_finished(original_id, failed=True)
    wait_finished(target_id)
    wait_finished(peer_id)
    outcome = pixels_match(published, target[1], TARGET_TILES)
    peer_outcome = pixels_match(other, peer[1], PEER_TILES)
    for tile, digest in saved.items():
        require(hashlib.sha256(read(original, f"tile-{tile}.rgb")).hexdigest() == digest,
                "previously committed tile changed")
    physical = [original] if published == original else [original, published]
    traces = {p.name: timeline(p) for p in [*physical, other]}
    starts = [(key, e) for key in (p.name for p in physical)
              for e in traces[key] if e["state"] == "started"]
    counts = Counter(e["tile"] for _, e in starts)
    expected = Counter(range(TARGET_TILES))
    if arm == "tile_retry":
        expected[VICTIM] += 1
        recovered = [e for key, e in starts if e["tile"] == VICTIM and e["attempt"] == 2]
        require(len(recovered) == 1 and recovered[0]["pid"] != gate["pid"], "expected a new victim PID")
        restart_ms = recovered[0]["time_ms"]
    elif arm == "whole_image":
        expected.update(range(TARGET_TILES))
        require(all(e["attempt"] == 1 for _, e in starts), "unexpected native retry on whole-image arm")
        files = set(names(original))
        require("result.png" not in files and f"tile-{VICTIM}.rgb" not in files,
                "discarded generation published work after fault")
        original_commits = [e["tile"] for e in traces[original.name] if e["state"] == "committed"]
        require(Counter(original_commits) == Counter(before), "wrong discard checkpoint")
        restart_ms = min(e["time_ms"] for key, e in starts if key == published.name)
    require(counts == expected, f"unexpected physical work: {counts}")
    peer_starts = [e["tile"] for e in traces[other.name] if e["state"] == "started"]
    require(Counter(peer_starts) == Counter(range(PEER_TILES)), "unexpected peer restart")
    first_queue = min(e["time_ms"] for e in traces[original.name] if e["state"] == "queued")
    physical_commits = sum(e["state"] == "committed" for p in physical for e in traces[p.name])
    metrics = dict(target_starts=len(starts), extra_target_starts=len(starts)-TARGET_TILES,
                   extra_target_computed_pixels=(len(starts)-TARGET_TILES)*SIDE*SIDE,
                   physical_target_commits=physical_commits, logical_target_commits=TARGET_TILES,
                   discarded_commits=physical_commits-TARGET_TILES,
                   barrier_hold_ms=triggered-gate["time_ms"], peer_submit_lag_ms=peer_submit_ms-triggered,
                   trigger_to_target_ready_ms=outcome["ready_ms"]-triggered,
                   exit_to_replacement_start_ms=restart_ms-exit_ms if exit_ms is not None else None,
                   exit_to_target_ready_ms=outcome["ready_ms"]-exit_ms if exit_ms is not None else None,
                   target_turnaround_ms=outcome["ready_ms"]-first_queue,
                   peer_turnaround_ms=peer_outcome["ready_ms"]-peer_outcome["queued_ms"],
                   peer_submit_to_ready_ms=peer_outcome["ready_ms"]-peer_submit_ms,
                   batch_makespan_ms=max(outcome["ready_ms"], peer_outcome["ready_ms"])-first_queue)
    require(all(value is None or value >= 0 for value in metrics.values()), "negative metric")
    return dict(arm=arm, metrics=metrics, trigger_ms=triggered, exit_ms=exit_ms,
                checkpoint_tile_sha256=saved, target=outcome, peer=peer_outcome,
                original_key=original.name, physical_native_ids=[original_id] if published == original
                else [original_id, target_id], peer_native_id=peer_id, gate_pid=gate["pid"],
                traces=traces)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rounds", type=int, default=3, help="paired triplets with rotating arm order")
    args = parser.parse_args()
    if args.rounds < 1:
        parser.error("--rounds must be positive")
    OUT.mkdir(exist_ok=True)
    output = Path(tempfile.mkdtemp(prefix="fault-ablation-", dir=OUT))
    print(f"Evidence: {output}", flush=True)
    target = fixture(192, 192, 1, "invert", "fault-owner")
    peer = fixture(130, 75, 2, "gray", "peer-owner")
    report = dict(rounds=args.rounds, workers=4, tile_side=SIDE, demo_delay_ms=0,
                  target_tiles=TARGET_TILES, peer_tiles=PEER_TILES, gate="last tile before stage",
                  kernel=platform.release(), visible_cpus=len(os.sched_getaffinity(0)),
                  inputs_sha256=[hashlib.sha256(f[0]["original"][1]).hexdigest() for f in (target, peer)],
                  trials=[], paired_deltas={})
    evidence = output / "fault-ablation.json"
    os.environ.pop("IMAGE_LAB_PRESET_ROOT", None)
    per_round = []
    for number in range(args.rounds):
        offset = number % len(ARMS)
        results = {}
        for arm in ARMS[offset:] + ARMS[:offset]:
            folder = output / f"{number+1}-{arm}"
            folder.mkdir()
            try:
                result = trial(folder, arm, target, peer)
                result["round"] = number+1
                report["trials"].append(result)
                results[arm] = result
                print(arm, json.dumps(result["metrics"]), flush=True)
            except Exception as exc:
                report["failure"] = dict(round=number+1, arm=arm, reason=str(exc), directory=folder.name)
                raise
            finally:
                (folder / "pause-before-stage").unlink(missing_ok=True)
                shutdown()
                evidence.write_text(json.dumps(report, indent=2) + "\n")
        for key in ("target", "peer"):
            require(len({r[key]["sha256"] for r in results.values()}) == 1, f"{key} varied across arms")
        per_round.append(results)
    for arm, baseline in (("tile_retry", "no_fault"), ("whole_image", "no_fault"),
                          ("whole_image", "tile_retry")):
        deltas = {}
        for key in ("trigger_to_target_ready_ms", "peer_turnaround_ms", "batch_makespan_ms", "extra_target_starts"):
            values = [r[arm]["metrics"][key]-r[baseline]["metrics"][key] for r in per_round]
            deltas[key] = dict(per_round=values, median=statistics.median(values))
        report["paired_deltas"][arm+"_minus_"+baseline] = deltas
    evidence.write_text(json.dumps(report, indent=2) + "\n")
    print(evidence, flush=True)


if __name__ == "__main__":
    main()
