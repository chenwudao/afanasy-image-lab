"""Testing Center contracts. No live server or administrator credentials required."""
import copy
from collections import Counter
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from test_analysis import analyse
from test_plan import expand, presets, schedule
from test_runner import new_run, record, run
from test_workload import arrivals, assigned_jobs, verify_events

HOST = dict(cpu=8, logical=16, available=4096, ceiling=0, cuda=False)


class Plans(unittest.TestCase):
    def setUp(self):
        self.plan = presets()[0]["plan"]

    def test_monitor_fields_for_replay(self):
        from test_workload import panel_sample
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertIsNone(panel_sample(root))
            (root / "memory.json").write_text(json.dumps(dict(time_ms=1234, cpu_pct=25, pss=128,
                process_rows=[dict(pid=42, name="web", pss=64, cpu_pct=12, started=77)], samples=[1, 2, 3])))
            panel = panel_sample(root)
            self.assertEqual(panel["processes"], [dict(pid=42, name="web", pss=64, cpu_pct=12)])
            self.assertEqual(panel["cpu_pct"], 25)
            self.assertNotIn("samples", panel)

    @patch("test_runner.metadata", return_value={"hardware": HOST})
    @patch("test_runner.signal.signal")
    def test_cancel_preserves_the_last_observed_frame(self, *_):
        from test_workload import Cancelled
        def stop(row, options, folder, progress):
            live = dict(jobs=[dict(index=0, state="running", events=[])], elapsed=1.5,
                        effective={}, epochMs=1234, trace=[dict(ms=800, mib=64)], faults=[])
            (folder / "live.json").write_text(json.dumps(live))
            raise Cancelled()
        with tempfile.TemporaryDirectory() as tmp, patch("test_workload.trial", side_effect=stop):
            folder = new_run(Path(tmp), self.plan)
            self.assertFalse(run(folder))
            self.assertEqual(record(folder)["status"], "cancelled")
            report = json.loads((folder / "report.json").read_text())
            partial = report["trials"][0]
            self.assertTrue(partial["partial"])
            self.assertEqual(partial["rows"][0]["state"], "running")
            self.assertEqual(partial["trace"][0]["mib"], 64)
            self.assertIsNone(report["analysis"]["recommendation"])

    def test_check_selection(self):
        plan = dict(self.plan, category="T06")
        self.assertEqual([c["id"] for c in expand(plan, HOST)["checks"]], ["sessions","storage"])
        self.assertEqual(expand(dict(plan, checks=[]), HOST)["checks"], [])
        for invalid in (["images"], ["storage","storage"], [{}], "storage"):
            with self.assertRaises(ValueError):
                expand(dict(plan, checks=invalid), HOST)

    def test_verification_records_progress_and_respects_stop(self):
        from verification import execute
        from unittest.mock import Mock
        def worker(cmd, **kwargs):
            target = Path(cmd[-1])
            (target / "steps.jsonl").write_text('"started"\n')
            (target / "evidence.json").write_text('{"columns":["sample"], "rows":[{"cells":["1"]}]}')
            return Mock(poll=lambda: 1)
        with tempfile.TemporaryDirectory() as tmp, patch("verification.subprocess.Popen", worker), patch("verification.subprocess.run"):
            folder = Path(tmp)
            checks = expand(dict(self.plan, category="T06"), HOST)["checks"]
            snapshots = []
            failed = execute(folder, checks, lambda events: snapshots.append(list(events)), True)
            saved = json.loads((folder / "verification.json").read_text())
            self.assertEqual([e["state"] for e in saved["events"]], ["running", "step", "evidence", "failed"])
            self.assertEqual(saved["events"], snapshots[-1])
            self.assertEqual(failed[0]["id"], "sessions")
            self.assertFalse((folder / "checks" / "storage").exists())

    def test_verification_cancellation(self):
        from verification import execute
        from test_workload import Cancelled
        from unittest.mock import Mock
        with tempfile.TemporaryDirectory() as tmp, patch("verification.subprocess.Popen") as spawn, patch("verification.subprocess.run"):
            folder = Path(tmp)
            spawn.return_value = Mock(poll=lambda: None)
            with self.assertRaises(Cancelled):
                execute(folder, [{"id":"images"}], lambda _: (folder/"cancel").touch())
            spawn.return_value.terminate.assert_called_once()
            events = json.loads((folder / "verification.json").read_text())["events"]
            self.assertEqual(events[-1]["state"], "cancelled")

    def test_experiment_scope_and_bounds(self):
        for index, key, value, bad in [(10,"frames",4,0),(11,"blocks",1,5),
                                       (12,"sizeMiB",64,512),(13,"point","before-confirm","unknown"),(14,"pairs",12,11)]:
            plan = presets()[index-1]["plan"]
            plan["experiment"] = {key:value}
            checks = expand(plan, HOST)["checks"]
            self.assertEqual(len(checks),3)
            check = checks[0]
            self.assertEqual(check["options"], plan["experiment"])
            with self.assertRaises(ValueError):
                expand(dict(plan, checks=[]), HOST)
            for change in (dict(category="T04"),dict(checks=["recovery"]),dict(experiment={key:bad})):
                with self.assertRaises(ValueError):
                    expand(dict(plan, **change), HOST)

    def test_pager(self):
        from experiments import page_run
        trace = [0,1,2,0,1,3,0,1,2,3,4,3,2,1,0,4,5,6,7,5,6,7]
        for policy, expected in zip(("FIFO","LRU","Clock","OPT"), (14,13,14,11)):
            disk = {p:bytes([p])*64 for p in set(trace)}
            steps, faults, writes, flush = page_run(policy,3,trace,disk.get,disk.__setitem__)
            self.assertEqual(faults, expected)
            self.assertEqual(writes+flush, faults)
            self.assertTrue(all(s["page"] in s["frames"] and len(s["frames"])==3 for s in steps))
            self.assertTrue(all(data==bytes([255-p])*64 for p,data in disk.items()))

    def test_optional_checks_only_run_when_selected(self):
        for item in presets():
            if item.get("core"):
                continue
            plan = dict(item["plan"], category=item["code"])
            keys = [c["id"] for c in item["checks"]]
            with self.subTest(template=item["code"]):
                before = expand(dict(plan, checks=[]), HOST)
                after = expand(dict(plan, checks=keys), HOST)
                self.assertEqual([c["id"] for c in after["checks"]], keys)
                self.assertEqual(after["rows"], before["rows"])
                self.assertEqual(after["trials"], before["trials"])

    def test_all_templates(self):
        self.assertEqual([t["code"] for t in presets()], [f"T{i:02}" for i in range(1, 15)])
        for item in presets():
            before = copy.deepcopy(item["plan"])
            matrix = expand(item["plan"], HOST)
            self.assertEqual(item["plan"], before)
            if item.get("core"):
                self.assertEqual((matrix["jobs"],list(schedule(matrix))), (0,[]))
                self.assertEqual(matrix["trials"],len(matrix["checks"]))
                self.assertEqual(len(set(c["id"] for c in matrix["checks"])),matrix["trials"])
                if item["code"]=="T12":
                    self.assertEqual([c["options"]["sizeMiB"] for c in matrix["checks"]], [16,32,64,32,64,16,64,16,32])
                continue
            self.assertEqual(len(list(schedule(matrix))), matrix["trials"])
            self.assertNotIn("users", matrix["rows"][0]["settings"]["manual"])

    def test_mixed_templates_and_baselines(self):
        for n, item in enumerate(presets(), 1):
            with self.subTest(code=item["code"]):
                self.assertEqual("baseline" in item, n in (3,4,8,9))
                if "baseline" not in item:
                    continue
                rows = expand(item["plan"], HOST)["rows"]
                baseline = expand(item["baseline"], HOST)["rows"]
                self.assertEqual(len(rows), len(baseline))
                for row, original in zip(rows, baseline):
                    w = row["workload"]
                    self.assertEqual(list(arrivals(w)), list(arrivals(original["workload"])))
                    self.assertEqual(original["workload"]["operation"],"gaussian")
                    counts = Counter(op for _,op,_ in assigned_jobs(w))
                    self.assertEqual(row["operationCounts"], counts)
                    self.assertEqual(len(counts), 5)
                    self.assertLessEqual(max(counts.values())-min(counts.values()), 1)
                    self.assertEqual(sum(counts.values()), row["jobs"])
                    if n != 9:
                        self.assertEqual(assigned_jobs(w),assigned_jobs(rows[0]["workload"]))

    def test_weighted_workload(self):
        w = self.plan["workload"]
        w.pop("operation")
        w["operationWeights"] = dict(sobel=2, median=1, invert=0)
        self.plan.update(sweep=dict(users=[2,4,8]))
        for row in expand(self.plan,HOST)["rows"]:
            work = row["workload"]
            self.assertEqual(row["operationCounts"],dict(sobel=work["users"]*2,median=work["users"]))
            reordered = dict(work,operationWeights=dict(median=1,invert=0,sobel=2))
            self.assertEqual(assigned_jobs(work),assigned_jobs(reordered))
        self.assertNotEqual(assigned_jobs(w),assigned_jobs(dict(w,seed=104)))
        w["operationWeights"] = dict(sobel=9999,gray=1)
        self.assertTrue(any("未分到" in msg for msg in expand(self.plan,HOST)["warnings"]))

    def test_invalid_mix(self):
        w = self.plan["workload"]
        for value in (None, [], {}, {"gray":1}, {"gray":1,"sobel":0}, {"gray":1,"other":1},
                      *[dict(gray=1,sobel=1,median=v) for v in (-1,10001,True,.5,"1")]):
            w["operationWeights"] = value
            with self.assertRaises(ValueError):
                expand(self.plan, HOST)
        w["operationWeights"] = dict(gray=1,sobel=1)
        self.plan["base"]["backend"]="cuda"
        with self.assertRaisesRegex(ValueError,"CUDA 仅"):
            expand(self.plan, dict(HOST,cuda=True))
        self.plan["base"]["backend"]="cpu"
        self.plan["sweep"]={"operation":["gray","median"]}
        with self.assertRaisesRegex(ValueError,"混合负载"):
            expand(self.plan,HOST)
        self.plan["sweep"]={}
        w["assignments"]=[]
        with self.assertRaisesRegex(ValueError,"逐用户"):
            expand(self.plan,HOST)

    def test_individual_jobs(self):
        self.plan["workload"].update(users=2, assignments=[
            [dict(operation="gray", priority="normal"), dict(operation="sobel", priority="high")],
            [dict(operation="median", priority="high")]])
        m = expand(self.plan, HOST)
        self.assertEqual(m["jobs"], 36)
        w = m["rows"][0]["workload"]
        self.assertEqual(assigned_jobs(w), [(0, "gray", False), (1, "median", True), (0, "sobel", True)])
        self.assertEqual([(j[1],j[3]) for j in arrivals(w)], [(0,False),(1,True),(0,True)])
        for key in ("operation","users","jobsPerUser","urgentRatio"):
            variant = dict(self.plan, sweep={key:[w[key]]})
            with self.assertRaises(ValueError):
                expand(variant, HOST)
        for bad in ([], [[]], [[dict(operation="bad",priority="normal")],[]],
                    [[dict(operation="gray",priority="bad")],[]]):
            self.plan["workload"]["assignments"] = bad
            with self.assertRaises(ValueError):
                expand(self.plan, HOST)

    def test_category_survives_changes(self):
        from replays import category
        self.plan.update(category="T07", sweep={})
        expand(self.plan, HOST)
        self.assertEqual(category(self.plan), "T07")
        with self.assertRaises(ValueError):
            expand(dict(self.plan, category="unlisted"), HOST)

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
