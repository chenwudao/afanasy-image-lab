"""Testing Center contracts. No live server or administrator credentials required."""
import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from test_analysis import analyse
from test_plan import expand, presets, schedule
from test_runner import new_run, record, run
from test_workload import arrivals, verify_events

HOST = dict(cpu=8, logical=16, available=4096, ceiling=0, cuda=False)


class Plans(unittest.TestCase):
    def setUp(self):
        self.plan = presets()[0]["plan"]

    def test_all_templates(self):
        self.assertEqual([t["code"] for t in presets()], [f"T{i:02}" for i in range(1, 10)])
        for item in presets():
            before = copy.deepcopy(item["plan"])
            matrix = expand(item["plan"], HOST)
            self.assertEqual(item["plan"], before)
            self.assertEqual(len(list(schedule(matrix))), matrix["trials"])
            self.assertNotIn("users", matrix["rows"][0]["settings"]["manual"])

    def test_example_and_order(self):
        self.plan["base"].update(cpuMode="logical", memory=768)
        self.plan["workload"]["jobsPerUser"] = 30
        matrix = expand(self.plan, HOST)
        self.assertEqual(matrix["jobs"], 1440)
        self.assertEqual([r["id"] for _, r in schedule(matrix)][:8], [1, 2, 3, 4, 2, 3, 4, 1])

    def test_factorial(self):
        self.plan["sweep"]["cpu"] = [1, 2, 4]
        with self.assertRaisesRegex(ValueError, "单因素"):
            expand(self.plan, HOST)
        self.plan["design"] = "full"
        matrix = expand(self.plan, HOST)
        self.assertEqual(len(matrix["rows"]), 12)
        self.assertEqual(matrix["interactions"], [("cpu", "workers")])
        self.assertEqual(matrix["jobs"], 432)
        self.plan["sweep"]["side"] = list(range(64))
        with self.assertRaisesRegex(ValueError, "64"):
            expand(self.plan, HOST)

    def test_scenarios(self):
        self.plan.update(design="scenarios", sweep={}, scenarios=[dict(workers=1, side=64), dict(workers=2, side=128)])
        matrix = expand(self.plan, HOST)
        self.assertTrue(any("完整方案" in w for w in matrix["warnings"]))
        self.assertEqual(matrix["variables"], ["side", "workers"])
        self.plan["scenarios"][1]["workers"] = -1
        with self.assertRaises(ValueError):
            expand(self.plan, HOST)

    def test_strict_types_and_limits(self):
        for changes in (dict(version=True), dict(command="echo"), dict(sweep={"workers": [True]}),
                        dict(base={"backend": "cuda"}), dict(sweep={"workers": [1, 1000]}),
                        dict(base={"cpu": 99}), dict(base={"memory": 8192}), dict(base={"layout": "grid"}),
                        dict(base={"pool": 1, "poolUser": 10}), dict(workload={"users": 0}),
                        dict(workload={"resolution": [-5, 4]}), dict(sweep={"rate": [1, 2]}),
                        dict(sweep={"workers": [2, 2]}), dict(fault={"count": 1}),
                        dict(execution={"verifyPixels": 1}), dict(objective={"constraints": {"p95": float("nan")}})):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                expand(dict(self.plan, **changes), HOST)

    def test_backend_needs_actual_computation(self):
        route = dict(tiles=1, backend="cuda")
        commit = dict(state="committed", tile=0, attempt=2)
        verify_events(route, [commit, dict(commit, state="cuda-computed")], "cuda")
        with self.assertRaises(ValueError):
            verify_events(route, [commit, commit], "cpu")
        for event in [dict(commit, state="cuda-computed", attempt=1), dict(commit, state="cuda-fallback")]:
            with self.assertRaises(RuntimeError):
                verify_events(route, [commit, event], "cuda")

    def test_deterministic_arrivals(self):
        w = dict(self.plan["workload"], arrival="random", selection="shuffle")
        a = list(arrivals(w))
        self.assertEqual(a, list(arrivals(w)))
        self.assertNotEqual(a, list(arrivals(dict(w, seed=101))))
        self.assertEqual(sum(job[3] for job in a), 3)
        self.assertEqual([r[-1] for r in arrivals(dict(w, arrival="periodic"))][:6], [0, 0, 0, 0, 1, 1])
        self.assertEqual([r[-1] for r in arrivals(dict(w, arrival="fixed-rate"))][:3], [0, .5, 1])

    def test_recommendations_and_bounds(self):
        self.plan["sweep"]["workers"] = [4, 8]
        matrix = expand(self.plan, HOST)
        trials = [dict(status="passed", id=i, throughput=rate, p95=p95, memory=memory, cpu=5, wait=20,
                       pixelErrors=0, urgentWait=10, completion=1)
                  for i, rate, p95, memory in ((1, 13.576, 474, 220), (2, 13.739, 405, 258)) for _ in range(3)]
        self.assertEqual(analyse(matrix, trials)["recommendation"], 1)
        matrix["objective"]["primary"] = "performance"
        self.assertEqual(analyse(matrix, trials)["recommendation"], 2)
        matrix["objective"]["constraints"] = {"p95": 450}
        self.assertIsNone(analyse(matrix, trials[:-1])["recommendation"])
        trials[4]["p95"] = 451
        self.assertIsNone(analyse(matrix, trials)["recommendation"])
        matrix["objective"]["constraints"] = {}
        matrix["execution"]["verifyPixels"] = False
        self.assertIsNone(analyse(matrix, trials)["recommendation"])

    def test_incomparable_workloads(self):
        matrix = expand(presets()[2]["plan"], HOST)
        trials = [dict(status="passed", id=1, throughput=10, p95=100, memory=200, cpu=5, wait=20,
                       pixelErrors=0, urgentWait=10, completion=1)]*3
        self.assertIsNone(analyse(matrix, trials)["recommendation"])

    @patch("test_runner.metadata", return_value={"hardware": HOST})
    @patch("test_runner.signal.signal")
    @patch("test_workload.trial", side_effect=RuntimeError("test failure"))
    def test_failure_and_cancel_are_durable(self, trial, *_):
        with tempfile.TemporaryDirectory() as tmp, patch.dict("os.environ", {}):
            p = new_run(Path(tmp), self.plan)
            self.assertFalse(run(p))
            self.assertEqual(record(p)["status"], "failed")
            self.assertEqual(json.loads((p / "report.json").read_text())["trials"][0]["error"], "test failure")
            cancelled = new_run(Path(tmp), self.plan)
            (cancelled / "cancel").touch()
            self.assertFalse(run(cancelled))
            self.assertEqual(record(cancelled)["status"], "cancelled")
            self.assertEqual(trial.call_count, 1)


if __name__ == "__main__":
    unittest.main()
