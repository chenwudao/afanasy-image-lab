"""Crash only supervised children of a new, isolated benchmark unit."""

import argparse
from collections import Counter
import json
import os
from pathlib import Path
import signal
import shutil
import subprocess
import secrets

import cv2
import numpy as np
import requests

from filter_benchmark import benchmark_cluster
from memory_acceptance import ports
from control import read_events
from image_acceptance import serial_reference
from image_store import names, read
from integration import until


def check(target, resident=False, fast=False):
    checkpoint = target if target in ("before-publish", "after-publish", "before-stitch") else None
    if checkpoint:
        target = "image-manager"
        fast = True
    args = ports()
    flags = ["--compute", "resident"] if resident else []
    if fast:
        flags += ["--pipeline", "fast", "--grid", "5x4"]
        args.checkpoint = checkpoint
        if target != "resident":
            flags += ["--attempt-delay-ms", "160"]
    if target == "resident":
        flags += ["--attempt-delay-ms", "300"]
    with benchmark_cluster(
        args, "cpu", False, memory_limit="768M", restart=target == "whole-unit", launcher_args=flags
    ) as (
        root,
        admin,
        cg,
        mask,
        url,
        unit,
    ):
        main = int(
            subprocess.check_output(
                ["systemctl", "--user", "show", unit, "--property=MainPID", "--value"]
            )
        )
        assert main > 1 and str(root).encode() in (Path("/proc") / str(main) / "environ").read_bytes()
        name = "fault-" + secrets.token_hex(5)
        password = secrets.token_urlsafe(18)
        client = requests.Session()
        client.trust_env = False
        client.headers["X-Image-Lab"] = "1"
        user = dict(name=name, password=password)
        client.post(url + "register", json=dict(user, role="user"), timeout=5).raise_for_status()
        client.post(url + "login", json=user, timeout=5).raise_for_status()
        image = np.random.default_rng(47).integers(0, 256, (385, 513, 3), np.uint8)
        upload = cv2.imencode(".png", image)[1].tobytes()
        headers = {"Idempotency-Key": secrets.token_hex(16)}

        def submit():
            response = client.post(
                url + "jobs",
                files={"image": ("test.png", upload)},
                headers=headers,
                data={"operation": "median"},
                timeout=10,
            )
            response.raise_for_status()
            return response.json()["key"]

        key = submit()

        def logs():
            return read_events(key, root=root)[1]

        if checkpoint:
            until("writer checkpoint", lambda: (root / "crash-point").exists(), 30)
            # afserver is stopped while holding its lock. Inspect a private copy.
            copy = root / "snapshot"
            copy.mkdir()
            shutil.copyfile(root / "disk.img", copy / "disk.img")
            stored = names(root / key, root=copy)
            saved = {i for i in range(20) if f"tile-{i}.rgb" in stored}
            assert "result.png" not in stored
            assert (not saved) if checkpoint == "before-publish" else (0 < len(saved) < 20)
        else:
            until("saved work", lambda: any(e["state"] == "committed" for e in logs()))
            saved = {e["tile"] for e in logs() if e["state"] == "committed"}
            assert 0 < len(saved) < 20
        victim = None
        if target == "resident":

            def reused():
                started = [e for e in logs() if e["state"] == "started"]
                for item in reversed(started):
                    pid = item["pid"]
                    earlier = [e for e in started if e["pid"] == pid and e["tile"] in saved]
                    if earlier and item["tile"] not in saved:
                        return earlier[0], item

            old, victim = until("resident PID reuse", reused, 20)

            def stop(item):
                return admin.post(
                    url + "jobs/" + key + "/terminate",
                    json={k: item[k] for k in ("pid", "tile", "attempt")},
                    timeout=5,
                )

            assert stop(old).status_code == 409
            assert stop(victim).status_code == 200
        elif target == "whole-unit":
            # Only the transient test cluster, never the host or the demo service.
            assert (
                unit.startswith("image-filter-")
                and str(main) in (cg / "cgroup.procs").read_text().split()
            )
            subprocess.run(
                ["systemctl", "--user", "kill", "--signal=SIGKILL", "--kill-whom=all", unit], check=True
            )

            def relaunched():
                pid = int(
                    subprocess.check_output(
                        ["systemctl", "--user", "show", unit, "-p", "MainPID", "--value"]
                    )
                )
                return pid > 1 and pid != main

            until("unit restart", relaunched, 40)
        elif target == "disconnect":
            client.close()
            client = requests.Session()
            client.trust_env = False
            client.headers["X-Image-Lab"] = "1"
            client.post(url + "login", json=user, timeout=5).raise_for_status()
            assert submit() == key
        else:
            if target.startswith("image-render-"):
                until(
                    "render has an assignment",
                    lambda: any(
                        w["worker"] == target and w.get("key") == key
                        for w in admin.get(url + "workers", timeout=5).json()
                    ),
                )
            children = (Path("/proc") / str(main) / "task" / str(main) / "children").read_text().split()

            def matches(pid):
                proc = Path("/proc") / pid
                try:
                    return (b"AF_HOSTNAME=" + target.encode()) in (proc / "environ").read_bytes().split(
                        b"\0"
                    )
                except FileNotFoundError:
                    return False

            pid = int(next(p for p in children if matches(p)))
            assert str(pid) in (cg / "cgroup.procs").read_text().split()
            fd = os.pidfd_open(pid)
            try:
                assert matches(str(pid))
                signal.pidfd_send_signal(fd, signal.SIGKILL)
            finally:
                os.close(fd)
            until(
                "supervisor restart",
                lambda: (root / "service-events.jsonl").exists()
                and '"restart"' in (root / "service-events.jsonl").read_text(),
                30,
            )

        def complete():
            try:
                r = client.get(url + "jobs/" + key, timeout=4)
                return r.ok and r.json()["complete"]
            except requests.RequestException:
                return False

        until("completion after failure", complete, 90)
        r = client.get(url + "jobs/" + key + "/download", timeout=10)
        r.raise_for_status()
        np.testing.assert_array_equal(
            cv2.imdecode(np.frombuffer(r.content, np.uint8), cv2.IMREAD_COLOR),
            serial_reference(image, "median"),
        )
        assert len(client.get(url + "jobs", timeout=5).json()) == 1
        events = logs()
        if victim:
            attempts = [e for e in events if e["state"] == "started" and e["tile"] == victim["tile"]]
            assert (
                len(attempts) == 2 and attempts[1]["pid"] != victim["pid"] and attempts[1]["attempt"] == 2
            )
            assert sum(e["state"] == "dispatched" for e in events) == 21
        # The server can die between publishing a tile and appending its event.
        # Verify the authoritative files, including each fragment's real dimensions.
        directory = root / key
        files = names(directory, root=root)
        assert not any(".attempt-" in name for name in files)
        assert {f for f in files if f.startswith("tile-")} == {f"tile-{i}.rgb" for i in range(20)}
        expected = serial_reference(image, "median")[:, :, ::-1]
        for i in range(20):
            y, x = divmod(i, 5)
            if fast:
                from hardware_plan import bounds

                left, top, w, h = bounds(513, 385, 5, 4, i)
                part = expected[top : top + h, left : left + w]
                if i in (0, 19):
                    preview = client.get(url + "jobs/" + key + f"/tiles/{i}", timeout=5)
                    np.testing.assert_array_equal(
                        cv2.imdecode(np.frombuffer(preview.content, np.uint8), 1), part[:, :, ::-1]
                    )
            else:
                part = expected[y * 128 : (y + 1) * 128, x * 128 : (x + 1) * 128]
            assert read(directory, f"tile-{i}.rgb", root=root) == part.tobytes()
        commits = Counter(e["tile"] for e in events if e["state"] == "committed")
        recovered = {e["tile"] for e in events if e["state"] == "recovered"}
        assert all(v == 1 for v in commits.values()), commits
        assert set(commits) | recovered == set(range(20)), (commits, recovered)
        if target not in ("image-manager", "whole-unit"):
            assert len(commits) == 20
        assert all(
            sum(e["state"] == "dispatched" and e["tile"] == index for e in events) == 1 for index in saved
        )
        until(
            "all slots back",
            lambda: sum(w["state"] == "idle" for w in admin.get(url + "workers", timeout=5).json()) == 4,
            60,
        )
        log = root / "service-events.jsonl"
        return dict(
            target=checkpoint or target,
            fast=fast,
            batched_tiles=sum(e["state"] == "batch-saved" for e in events),
            resident=resident,
            stale_stop_rejected=bool(victim),
            saved=len(saved),
            commits=20,
            commit_events=len(commits),
            recovered_without_event=sorted(recovered - set(commits)),
            pixel_errors=0,
            online=4,
            retries=sum(e["state"] == "dispatched" for e in events) - 20,
            restarts=[json.loads(line) for line in log.read_text().splitlines()] if log.exists() else [],
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "target",
        choices=[
            "before-publish",
            "after-publish",
            "before-stitch",
            "resident",
            "image-render-0",
            "image-manager",
            "image-web",
            "disconnect",
            "whole-unit",
        ],
    )
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--resident", action="store_true")
    parser.add_argument("--fast", action="store_true")
    args = parser.parse_args()
    case = check(args.target, args.resident or args.target == "resident", args.fast)
    args.output.parent.mkdir(exist_ok=True, parents=True)
    args.output.write_text(json.dumps(case, indent=2))
    print(case)
