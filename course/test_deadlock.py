from collections import Counter
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from deadlock import ResourceManager, finish_order, upload_gates, wait_cycle
from special_checks import EXTRA


class DeadlockTests(unittest.TestCase):
    def test_banker_multiple_units(self):
        held = {"A": Counter(x=2), "B": Counter(x=1, y=1)}
        need = {"A": Counter(y=1), "B": Counter(x=1)}
        self.assertEqual(finish_order(Counter(x=1), held, need), (["B", "A"], {}))
        self.assertEqual(finish_order(Counter(), held, need), ([], need))

    def test_cycle_excludes_dependent(self):
        held = {name: Counter({name: 1}) for name in "DABC"}
        requests = dict(D="A", A="B", B="C", C="A")
        self.assertEqual(wait_cycle(Counter(), held, requests), list("ABCA"))

    def test_invalid_claim_and_exception_cleanup(self):
        manager = ResourceManager({"x": 2})
        with self.assertRaises(ValueError):
            manager.gate("x", {"x": 3})
        x = manager.gate("x", {"x": 2})
        with self.assertRaises(ValueError):
            with x, x, x:
                self.fail("overclaim granted")
        self.assertEqual(manager.available, manager.capacity)
        self.assertFalse(manager.held)

    def test_repeated_registration(self):
        lane, registration = upload_gates()
        with lane:
            for _ in range(2):
                with registration:
                    self.assertEqual(lane.manager.snapshot()["available"], {"upload": 5, "registration": 0})
        with registration:
            with self.assertRaises(ValueError):
                with lane:
                    self.fail("standalone edit acquired upload")
        self.assertEqual(lane.manager.available, lane.manager.capacity)

    def test_contention(self):
        from experiments import contention_trial
        for percent in (0, 50, 100):
            count = percent//10
            for avoid in (True,False):
                row = contention_trial(avoid,10,percent)
                self.assertEqual(row[2],20)
                self.assertEqual(row[5:],[count,0,0] if avoid else [0,count,count])
                self.assertGreater(row[3],0)

    def test_specials(self):
        for key in ("banker", "waitgraph", "deadlock"):
            with self.subTest(key=key), TemporaryDirectory() as root:
                EXTRA[key](None, Path(root))
                data = json.loads((Path(root) / "evidence.json").read_text(encoding="utf-8"))
                if key == "waitgraph":
                    self.assertEqual(data["rows"][1][-1], "甲 → 乙 → 甲")
                    continue
                frames = data["allocations"]
                self.assertEqual(len(frames), len(data["rows"]) - 2)
                self.assertEqual(frames[0], {"upload": "甲"})
                self.assertEqual(frames[1], {"upload": "甲"} if key == "banker"
                                 else {"upload": "甲", "registration": "乙"})
                self.assertEqual(frames[-1], {"upload": "乙", "registration": "乙"})
