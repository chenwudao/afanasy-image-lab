"""Real HTTP and Linux tests for settings, access, migration and worker bounds."""

import hashlib
import json
import os
from pathlib import Path
import sqlite3
import time
import sys
import cv2
import numpy as np
import requests
from filter_benchmark import benchmark_cluster
from memory_acceptance import ports
from worker_scaling import login
from integration import until
from image_store import fs
from hardware_plan import cpu_groups


def exercise():
    args = ports()
    args.cores = 4
    auto_cores = len(cpu_groups(sorted(os.sched_getaffinity(0))[:args.cores]))
    args.unit_memory = 768
    with benchmark_cluster(
        args,
        "cpu",
        False,
        memory_limit="768M",
        launcher_args=["--route", "auto", "--attempt-delay-ms", "140"],
    ) as cluster:
        root, admin, cg, mask, url, unit = cluster
        prefs = url + "settings/system"
        own = url + "settings/me"
        storage = url + "storage"
        alice = login(url, "alice")
        bob = login(url, "bob")

        def get(c, endpoint):
            ans = c.get(endpoint, timeout=6)
            ans.raise_for_status()
            return ans.json()

        def configure(body, ok=True):
            resp = admin.post(prefs, json=body, timeout=5)
            assert resp.status_code == 202, (resp.status_code, resp.text)

            def back():
                try:
                    info = get(admin, prefs)
                    return info if not info["pending"] and info["last"] else None
                except (ValueError, requests.RequestException):
                    return None

            result = until("managed restart", back, 50)
            assert result["last"]["ok"] == ok, result
            print("applied", result["last"], result["effective"], flush=True)
            return result

        def upload(client, size):
            from photo_set import photo
            image = photo(0,size+1,size)
            payload = cv2.imencode(".png", image)[1].tobytes()
            r = client.post(
                url + "jobs",
                files={"image": ("proof.png", payload)},
                data={"operation": "invert"},
                timeout=20,
            )
            r.raise_for_status()
            return url + "jobs/" + r.json()["key"]

        def complete(client, path):
            until("completion", lambda: get(client, path)["complete"], 40)
            r = client.post(path + "/verify", timeout=15)
            assert r.ok and r.json()["verified"], r.text
            return hashlib.sha256(client.get(path + "/download", timeout=15).content).hexdigest()

        assert get(admin, prefs)["managed"]
        assert alice.get(prefs, timeout=5).status_code == 403
        assert alice.post(prefs, json={"mode": "auto"}, timeout=5).status_code == 403
        assert alice.post(own, json=dict(mode="manual", manual=dict(cpu=1)), timeout=5).status_code == 403
        assert (
            admin.post(
                prefs, json=dict(mode="manual", goal="eco", manual=dict(workers=1)), timeout=5
            ).status_code
            == 400
        )
        assert (
            admin.post(prefs, json=dict(mode="auto", manual=dict(memory=500)), timeout=5).status_code
            == 400
        )
        assert alice.post(own, json=dict(mode="manual", manual=dict(layout="grid", cols=3, rows=2, workers=1)), timeout=5).status_code == 403
        assert alice.post(own, json={"display_name":"Alice"}, timeout=5).json()["display_name"] == "Alice"
        assert "workers" not in get(alice, own)
        a = upload(alice, 800)
        assert admin.post(prefs, json=dict(mode="auto"), timeout=5).status_code == 409
        digest = complete(alice, a)
        assert 1 <= get(alice, a)["route"]["planned_slots"] <= args.workers
        b = upload(bob, 400)
        complete(bob, b)
        assert get(bob, b)["committed"] == [0]
        inventory = get(admin, storage)
        assert {o["owner"] for o in inventory["owners"]} == {"alice", "bob"}
        tenant = get(alice, storage)
        assert not tenant["disk"] and len(tenant["jobs"]) == 1 and "bob" not in json.dumps(tenant)
        assert tenant["jobs"][0]["committed"] == len(get(alice,a)["committed"])
        assert "inode" not in tenant["jobs"][0]["files"][0]
        manual = dict(
            mode="manual",
            manual=dict(
                cpu=2,
                workers=3,
                memory=512,
                virtual=512,
                layout="grid",
                cols=2,
                rows=2,
                disk=96,
                pool=16,
                poolUser=8,
                cache="clock",
                compute="resident",
                backend="cpu",
                maxActive=12,
            ),
        )
        new = configure(manual)
        assert new["effective"]["disk"] == 96 and new["effective"]["logical_cpus"] == 2
        assert int((cg / "memory.max").read_text()) == 512 * 1024**2
        assert new["effective"]["workers"] == 3
        until(
            "new worker set",
            lambda: sum(w["state"] != "offline" for w in get(admin, url + "workers")) == 3,
            25,
        )
        assert len(get(admin, url + "workers")) == 3
        assert get(admin, url + "memory")["automatic"]
        assert admin.post(url + "route-goal", json={"goal": "eco"}, timeout=5).status_code == 409
        assert admin.post(url + "slots", json={"count": 3}, timeout=5).status_code == 409
        assert complete(alice, a) == digest
        c = upload(alice, 300)
        complete(alice, c)
        task = get(alice, c)
        assert task["grid_x"] == 2 and task["grid_y"] == 2 and 1 <= task["route"]["planned_slots"] <= 3
        events = get(alice, c + "/events")["events"]
        pid = next(e["pid"] for e in events if e["state"] == "started")
        assert str(pid) in (cg / "cgroup.procs").read_text().split()
        assert len(os.sched_getaffinity(pid)) == 2
        line = next(
            l for l in Path(f"/proc/{pid}/limits").read_text().splitlines() if "Max address space" in l
        )
        assert str(512 * 1024**2) in line, line
        failed = configure(dict(mode="manual", manual=dict(disk=4)), False)
        assert failed["effective"]["disk"] == 96 and complete(alice, a) == digest
        auto = configure(dict(mode="auto", goal="performance"))
        assert int((cg / "memory.max").read_text()) == 768 * 1024**2
        assert auto["goal"] == "performance" and auto["mode"] == "auto"
        assert auto["effective"]["scheduler"] == "adaptive"
        assert auto["effective"]["logical_cpus"] == auto_cores and complete(alice, a) == digest
        assert len(list(root.glob("disk-before-*.img"))) == 1
        fs("verify", root=root)
        return dict(
            auto=auto["effective"],
            manual=new["effective"],
            verified_migration=True,
            shrink_rollback=True,
            owner_scope=True,
            stale_mode_rejected=True,
            worker_limit_verified=True,
            active_change_refused=True,
            old_result_preserved=True,
        )


if __name__ == "__main__":
    Path(sys.argv[1]).write_text(json.dumps(exercise(), indent=2))
