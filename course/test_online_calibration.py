import tempfile
from pathlib import Path
import unittest

from online_calibration import Calibration, bucket, feedback, geometry, timing
from profile_route import select
from resource_router import MIB, choose_route


class FeedbackTests(unittest.TestCase):
    def test_replay_and_partial_results(self):
        start = "1000000\t0\t1\tdispatched\t1\n"
        end = "21000000\t0\t1\tcommitted\t1\n"
        self.assertEqual(timing(start + end, 1), 20)
        self.assertIsNone(timing(start, 1))
        self.assertFalse(timing(start + end + end, 1))
        self.assertFalse(timing(start + end.replace("\t1\tcommitted", "\t2\tcommitted"), 1))
        self.assertFalse(timing(start + "2000\t0\t1\trequeued\t1\n" + end, 1))

    def test_once_and_clip(self):
        with tempfile.TemporaryDirectory() as folder:
            model = Calibration(Path(folder))
            case = bucket(1120, 768, "gaussian")
            first = geometry(1120, 768, 2048, 1, "isolated")
            second = geometry(1120, 768, 1024, 2, "resident")
            for _ in range(3):
                model.learn(case, first, 100)
            self.assertEqual(feedback(model.table[case], first), 1)
            for _ in range(3):
                model.learn(case, second, 500)
            self.assertEqual(feedback(model.table[case], second), 1.15)
            self.assertEqual(feedback(model.table[case], first), 0.85)
            model.learn(case, first, 20000)
            self.assertAlmostEqual(model.table[case][first][1], 120)
            model.learn(case, first, float("inf"))
            self.assertEqual(model.skipped, 1)
            self.assertEqual(model.samples, 7)

    def test_active_peers_do_not_lift_limits(self):
        status = dict(
            maximum=8, cpu_budget=2, headroom=200 * MIB, automatic=True, ready=6, competing=8, history={}
        )
        for goal in ("eco", "balanced", "performance"):
            base = choose_route(1120, 768, "gaussian", status, 768 * MIB, "cpu", goal)
            decision = select(base, 1120, 768, "gaussian", 100000, status, "auto")
            self.assertEqual(decision["planned_slots"], 1)
            self.assertEqual(decision["online"]["peers"], 8)
            self.assertEqual(decision["backend"], "cpu")
            limited = dict(base, headroom_mib=40)
            self.assertLessEqual(
                select(limited, 1120, 768, "gaussian", 100000, status, "auto")["side"], 1024
            )
