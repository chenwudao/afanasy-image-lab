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
            {"disk": 2048},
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
