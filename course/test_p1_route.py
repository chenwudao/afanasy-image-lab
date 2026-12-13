import unittest
from unittest.mock import patch

from profile_route import select
from resource_router import MIB, GOALS, choose_route
from tile_layout import tile_count


class DecisionTests(unittest.TestCase):
    def route(self, op="median", goal="balanced", mode="auto", control="full", **updates):
        snapshot = dict(automatic=True, maximum=8, cpu_budget=2, headroom=480 * MIB)
        snapshot.update(updates)
        base = choose_route(1856, 1200, op, snapshot, 768 * MIB, "cpu", goal)
        return select(base, 1856, 1200, op, 921000, snapshot, mode, control)

    def test_explicit_choices_and_cap(self):
        for goal, cap in zip(GOALS, (2, 4, 8)):
            for mode in ("resident", "isolated"):
                row = self.route(goal=goal, mode=mode)
                self.assertEqual(row["policy"], "profile")
                self.assertEqual(row["compute"], mode)
                self.assertEqual(tile_count(1856, 1200, row["side"]), row["tiles"])
                self.assertTrue(1 <= row["planned_slots"] <= min(row["tiles"], cap))
        self.assertEqual(self.route(goal="eco")["compute"], "isolated")
        self.assertEqual(self.route(automatic=False, active_limit=1)["planned_slots"], 1)
        self.assertLessEqual(self.route(ready=30)["side"], 1024)

    def test_fallback_and_controls(self):
        self.assertEqual(self.route(op="gray")["policy"], "heuristic")
        self.assertEqual(self.route(degraded=True)["compute"], "isolated")
        self.assertEqual(self.route(headroom=45 * MIB)["policy"], "heuristic")
        self.assertEqual(self.route(control="no-reuse")["compute"], "isolated")
        with patch("profile_route.profile", return_value=[]):
            self.assertEqual(self.route()["policy"], "heuristic")

    def test_gpu_keeps_device_path(self):
        base = dict(backend="auto", goal="performance", side=1024, tiles=4, planned_slots=2)
        decision = select(base, 2048, 2048, "gaussian", 10000, {}, "auto")
        self.assertEqual(decision["backend"], "auto")
        self.assertEqual(decision["compute"], "isolated")
