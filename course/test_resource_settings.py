"""Settings grammar, lock precedence and automatic resource limits."""

import unittest
from unittest.mock import patch
from tempfile import TemporaryDirectory
from pathlib import Path
import os

import cv2
import numpy as np

from resource_settings import validate
from placement import decide
from memory_manager import MIB


class Resources(unittest.TestCase):
    def test_rules(self):
        from policy_trap import select, job_owner
        from resource_settings import worker_limit
        rules = {"schedule":[{"minCPU":4,"use":"adaptive"},{"use":"priority"}],
                 "tiles":[{"minPeers":1,"use":"auto"},{"use":[2,2]}]}
        hw = dict(self.limits, logical=24)
        validate(dict(mode="manual",manual=dict(cpuMode="logical", cpu=17, workers=7, rules=rules)), hw)
        self.assertEqual(worker_limit(hw, 256), 8)
        self.assertEqual(select(rules,"schedule",minCPU=3),"priority")
        self.assertEqual(select(rules,"schedule",minCPU=5),"adaptive")
        for bad in ({"tiles":[{"use":[129,1]}]}, {"schedule":[{"use":"shell"}]},
                    {"tiles":[{"minPeers":False,"use":"auto"}]}, {"tiles":[]}, {"exec":"x"}):
            with self.assertRaises(ValueError):
                validate(dict(mode="manual",manual={"rules":bad}),hw)
        admin = dict(name="a",role="admin")
        self.assertEqual(job_owner(admin,"u","resume"),"u")
        self.assertEqual(job_owner(admin,"u","cancel"),"u")
        self.assertEqual(job_owner(admin,"u","delete"),"u")
        with self.assertRaises(PermissionError):
            job_owner(dict(name="v",role="user"),"u","delete")
        with self.assertRaises(PermissionError):
            job_owner(dict(name="v",role="user"),"u","pause")
        img = cv2.imencode(".png", np.zeros((128,256,3),np.uint8))[1].tobytes()
        with TemporaryDirectory() as folder, patch.dict(os.environ, {}, clear=True):
            for active, expected in [([],4),(["peer"],8)]:
                plan=decide(img,"invert",dict(maximum=2),768*MIB,Path(folder),active,None,
                            {"manual":{"rules":rules}},64)
                self.assertEqual(plan["tiles"], expected)
                self.assertEqual(plan["explanation"]["source"],"fallback" if active else "rule")
                self.assertEqual(plan["explanation"]["peers"],len(active))

    def test_parallel_gallery_honors_limits_and_explicit_layout(self):
        img = (Path(__file__).parents[1]/"dataset/parallel-4096x4096.jpg").read_bytes()
        state = dict(maximum=8, automatic=True, headroom=768*MIB, cpu_budget=4, active_limit=1)
        env = dict(TILEFLOW_ROUTE="auto", TILEFLOW_HARDWARE='{"visible_cores":4,"pipeline":"fast"}')
        with TemporaryDirectory() as folder, patch.dict(os.environ, env, clear=True):
            def plan(sample=True, manual=None):
                return decide(img, "median", state, 768*MIB, Path(folder), [], None,
                              {"manual":manual or {}}, 64, parallel_sample=sample)
            square = plan()
            self.assertEqual((square["cols"], square["rows"], square["tiles"]), (16, 16, 256))
            self.assertEqual(square["planned_slots"], 8)
            landscape = (Path(__file__).parents[1]/"dataset/parallel-4096x3072.jpg").read_bytes()
            wide = decide(landscape, "median", state, 768*MIB, Path(folder), [], None,
                          {}, 64, parallel_sample=True)
            self.assertEqual((wide["cols"], wide["rows"], wide["tiles"]), (12, 9, 108))
            self.assertEqual(plan(False)["tiles"], 4)
            self.assertEqual(plan(manual=dict(layout="grid", cols=2, rows=2))["tiles"], 4)
            state.update(maximum=4)
            self.assertEqual(plan()["planned_slots"], 4)
            state.update(degraded=True)
            self.assertNotEqual(plan()["explanation"]["source"], "parallel_sample")

    def test_logical_cpu_sizing(self):
        from hardware_plan import setup
        from types import SimpleNamespace
        args=SimpleNamespace(goal="balanced",logical=True,cpu_cores="3",memory_mib=768,workers="5",route="auto",
            pipeline=None,grid=None,tile_side=None,scheduler="priority",
            rules={"schedule":[{"minCPU":3,"minWorkers":5,"use":"fair"}]})
        with patch("hardware_plan.cpu_groups", return_value=[[0,2],[1,3]]), \
             patch("os.sched_setaffinity") as bind, patch("resource_router.Resources.sample",
             return_value=({"headroom":1024*MIB,"cpu_budget":3},None)):
            setup(args,None)
        bind.assert_called_once_with(0,{0,1,2})
        self.assertEqual(args.scheduler,"fair")

    def test_small_job_admission(self):
        from disk_budget import queue_limit
        state={"headroom":512*MIB,"pss":128*MIB}
        self.assertEqual(queue_limit(32,True,MIB,state,768*MIB),64)
        self.assertEqual(queue_limit(32,False,MIB,state,768*MIB),32)
        self.assertEqual(queue_limit(16,True,MIB,state,768*MIB),16)
        self.assertEqual(queue_limit(32,True,3*MIB,state,768*MIB),32)
        self.assertEqual(queue_limit(32,True,MIB,dict(state,ready=400),768*MIB),32)
        self.assertEqual(queue_limit(32,True,MIB,dict(state,degraded=True),768*MIB),32)

    limits = dict(cpu=12, available=2048, ceiling=1024, workers=4, cuda=False)

    def test_exclusive_modes(self):
        for body in (
            {"mode": "auto", "manual": {"cpu": 4}},
            {"mode": "manual", "goal": "eco", "manual": {"cpu": 4}},
            {"mode": "manual", "manual": {}},
            {"mode": "auto", "goal": "bogus"},
        ):
            with self.assertRaises(ValueError):
                validate(body, self.limits)
        self.assertEqual(validate({"mode": "auto"}, self.limits)["goal"], "balanced")
        self.assertNotIn("goal", validate({"mode": "manual", "manual": {"workers": 6}}, self.limits))
        config = {"mode":"manual", "manual":{"ownerActive":2, "maxActive":8}}
        self.assertEqual(validate(config, self.limits)["manual"],config["manual"])

    def test_auto_worker_ceiling(self):
        auto = dict(mode="auto", goal="eco", manual={"workers": 3})
        self.assertEqual(validate(auto, self.limits), auto)
        for n in (0, False, 500):
            with self.assertRaises(ValueError):
                validate(dict(auto, manual={"workers": n}), self.limits)

    def test_drain_worker_before_resize(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        from supervisor import Supervisor
        import json
        with TemporaryDirectory() as folder:
            root = Path(folder)
            supervisor = Supervisor.__new__(Supervisor)
            supervisor.root = root
            supervisor.retire_render = Mock()
            monitor = SimpleNamespace(cap=2, slots=root/"active-slots")
            monitor.slots.write_text("2")
            pending = root/"workers.pending"
            pending.write_text(json.dumps(dict(token="abc",workers=1)))
            (root/"route-goal").write_text("eco")
            (root/"resources.json").write_text(json.dumps(dict(mode="auto",manual={})))
            renders = [dict(name="image-render-"+str(i),state="ONL") for i in range(2)]
            renders[1]["tasks"] = [{}]
            def tick():
                supervisor.resize_workers(monitor, lambda q: dict(renders=renders))
            tick()
            self.assertEqual((root/"worker-holds").read_text(),"1")
            tick()
            supervisor.retire_render.assert_not_called()
            renders[1]["tasks"] = []
            tick()
            supervisor.retire_render.assert_called_once_with(1)
            self.assertEqual(monitor.cap,1)
            self.assertEqual(monitor.slots.read_text(),"1")
            self.assertEqual(validate(json.loads((root/"resources.json").read_text()),self.limits),
                             dict(mode="auto",goal="eco",manual={"workers":1}))
            self.assertFalse(pending.exists())

    def test_disk_capacity(self):
        import disk_budget
        for size in (1024, 2048, 4096):
            body = dict(mode="manual", manual={"disk": size})
            self.assertEqual(validate(body, self.limits), body)
        with patch("disk_budget.shutil.disk_usage") as usage:
            for free, expected in [(8192, 1024), (4096, 512), (2048, 256), (2047, 64)]:
                usage.return_value.free = free * MIB
                self.assertEqual(disk_budget.initial(Path.cwd()), expected)

    def test_bounds(self):
        for m in (
            {"cpu": 13},
            {"cpu": True},
            {"workers": 0},
            {"workers": 512},
            {"ownerActive": -1},
            {"ownerActive": 4097},
            {"memory": 2048},
            {"virtual": 1},
            {"side": 10},
            {"layout": "grid", "rows": 3},
            {"pool": 2, "poolUser": 5},
            {"disk": 4097},
            {"backend": "cuda"},
            {"command": "ignored"},
        ):
            with self.assertRaises(ValueError):
                validate(dict(mode="manual", manual=m), self.limits)

    def test_dynamic_upper_bound(self):
        img = cv2.imencode(".png", np.zeros((128, 256, 3), np.uint8))[1].tobytes()
        state = dict(automatic=True, maximum=8, headroom=512 * MIB, cpu_budget=1)
        system = dict(mode="manual", manual=dict(layout="grid", cols=3, rows=2))
        with TemporaryDirectory() as folder, patch.dict(
            os.environ, {"TILEFLOW_ROUTE": "auto", "TILEFLOW_COMPUTE": "resident"}, clear=True
        ):
            plan = decide(img, "invert", state, 768*MIB, Path(folder), [], None, system, 64)
            self.assertEqual(plan["tiles"], 6)
            self.assertEqual(plan["planned_slots"], 2)
            self.assertEqual(plan["mode"], "manual")
