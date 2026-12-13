import unittest

from resource_router import MIB, choose_route
from pareto_report import dominates


class PlacementTest(unittest.TestCase):
    def route(self, w, h, op="gaussian", **changes):
        status = dict(
            headroom=2048 * MIB,
            maximum=8,
            automatic=True,
            pss=120 * MIB,
            cpu_pct=15,
            gpu=dict(free_mib=1500, busy_pct=5),
        )
        status.update(changes)
        return choose_route(w, h, op, status, 768 * MIB, "auto")

    def test_single_and_tiled(self):
        self.assertEqual(self.route(257, 193, "invert")["tiles"], 1)
        self.assertEqual(self.route(769, 641)["tiles"], 1)
        self.assertEqual(self.route(2048, 2048, "invert")["tiles"], 1)
        self.assertGreater(self.route(2048, 2048, "invert", ready=2)["tiles"], 1)
        self.assertGreater(self.route(2048, 2048, "invert", headroom=80 * MIB)["tiles"], 1)
        self.assertEqual(self.route(2048, 2048)["backend"], "auto")
        self.assertEqual(self.route(2048, 2048, "median")["backend"], "cpu")

    def test_pressure(self):
        for status in (
            dict(gpu=None),
            dict(gpu=dict(free_mib=400, busy_pct=0)),
            dict(gpu=dict(free_mib=1500, busy_pct=96)),
            dict(degraded=True),
            dict(headroom=90 * MIB),
        ):
            self.assertEqual(self.route(2048, 2048, **status)["backend"], "cpu")
        self.assertLessEqual(self.route(4096, 4096, cpu_pct=95)["planned_slots"], 4)
        self.assertLessEqual(self.route(4096, 4096, service_cpu_pct=91)["planned_slots"], 4)
        self.assertEqual(self.route(4096, 4096, headroom=47 * MIB)["planned_slots"], 1)
        self.assertLessEqual(self.route(4096, 4096, automatic=False, active_limit=2)["planned_slots"], 2)

    def test_goal_budgets(self):
        snapshot = dict(headroom=500 * MIB, automatic=True, maximum=8, cpu_budget=2)
        rows = [
            choose_route(4096, 4096, "median", snapshot, 0, "cpu", g)
            for g in ("eco", "balanced", "performance")
        ]
        self.assertEqual([r["planned_slots"] for r in rows], [2, 4, 8])
        rows = [
            choose_route(1536, 768, "median", snapshot, 0, "cpu", g) for g in ("balanced", "performance")
        ]
        self.assertEqual([r["tiles"] for r in rows], [2, 6])
        snapshot.update(gpu={"free_mib": 4096, "busy_pct": 0})
        self.assertEqual(
            choose_route(2048, 2048, "gaussian", snapshot, 0, "auto", "eco")["backend"], "cpu"
        )

    def test_dominance(self):
        metrics = ("wall_s", "peak_mib")
        a = dict(wall_s=3, peak_mib=100)
        b = dict(wall_s=3, peak_mib=101)
        c = dict(wall_s=2, peak_mib=102)
        self.assertTrue(dominates(a, b, metrics))
        self.assertFalse(dominates(a, a, metrics))
        self.assertFalse(dominates(a, c, metrics))
        self.assertFalse(dominates(c, a, metrics))
