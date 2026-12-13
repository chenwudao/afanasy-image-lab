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

    def test_personal(self):
        for m in (
            {"memory": 256},
            {"scheduler": "fifo"},
            {"ownerActive": 1},
            {"workers": 5},
            {"cpu": 1},
            {"disk": 128},
            {"layout": "grid", "rows": 16, "cols": 9},
        ):
            with self.assertRaises(ValueError):
                validate(dict(mode="manual", manual=m), self.limits, True)
        self.assertEqual(
            validate(dict(mode="manual", manual={"workers": 2}), self.limits, True)["manual"],
            {"workers": 2},
        )

    def test_dynamic_upper_bound(self):
        img = cv2.imencode(".png", np.zeros((128, 256, 3), np.uint8))[1].tobytes()
        state = dict(automatic=True, maximum=8, headroom=512 * MIB, cpu_budget=1)
        system = dict(mode="manual", manual=dict(layout="grid", cols=3, rows=2))
        with TemporaryDirectory() as folder, patch.dict(
            os.environ, {"TILEFLOW_ROUTE": "auto", "TILEFLOW_COMPUTE": "resident"}, clear=True
        ):
            for requested, expected in [(8, 2), (1, 1)]:
                plan = decide(
                    img,
                    "invert",
                    state,
                    768 * MIB,
                    Path(folder),
                    [],
                    None,
                    {"manual": {"workers": requested, "layout": "side", "side": 512}},
                    system,
                    64,
                )
                self.assertEqual(plan["tiles"], 6)
                self.assertEqual(plan["planned_slots"], expected)
                self.assertEqual(plan["mode"], "manual")
