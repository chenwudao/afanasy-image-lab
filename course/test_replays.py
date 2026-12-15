"""Regression tests for current-generation playback eligibility and isolation."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from competition import summarize
from preset_archive import write_record
from preset_checks import CHECKS, PRESETS
from replays import category, catalog, lookup, publication, select_case, selected, package, preview, preview_keys
from test_plan import expand, presets, schedule
from test_runner import new_run
from test_workload import fixture


class DeveloperCases(unittest.TestCase):
    def test_verified_examples(self):
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp)
            cases = catalog(archive)["cases"]
            templates = {t["code"]: t for t in presets()}
            singles = {"check-images", "check-shares", "check-memory", "check-ownership"}
            self.assertCountEqual([c["group"] for c in cases], set(templates) | singles)
            groups = {g["code"]: g for g in catalog(archive)["groups"]}
            self.assertEqual(len({groups[c["group"]]["topic"] for c in cases}), 10)
            self.assertEqual(len({groups[c["group"]]["purpose"] for c in cases}), 3)
            for case in cases:
                with self.subTest(code=case["group"]):
                    self.assertEqual(case["source"], "developer")

                    report = lookup(archive, case["id"])
                    self.assertNotIn("_previews", report)
                    keys = set(preview_keys(report))
                    self.assertTrue(keys)
                    for digest in keys:
                        self.assertTrue(preview(archive, case["id"], digest).startswith(b"\xff\xd8"))
                    self.assertEqual(report["environment"]["dispatchVersion"], 2)
                    if case["group"] in singles:
                        self.assertEqual("check-"+report["plan"]["special"], case["group"])
                        self.assertTrue(any(e.get("updates") for e in report["verification"]))
                        continue
                    template = templates[case["group"]]
                    if template.get("core"):
                        self.assertEqual(template["plan"], report["plan"])
                        self.assertEqual(report["matrix"], expand(report["plan"], {}))
                        self.assertTrue(report["analysis"]["measurements"])
                        self.assertFalse(report["trials"])
                        self.assertCountEqual({e["id"] for e in report["verification"] if e.get("updates")},
                                              [c["id"] for c in report["matrix"]["checks"]])
                        continue
                    self.assertTrue(case["variants"])
                    expected = dict(template["plan"], category=case["group"], checks=[])
                    self.assertEqual(expected, report["plan"])
                    matrix = expand(report["plan"], report["environment"]["hardware"])
                    self.assertEqual(report["matrix"]["rows"], matrix["rows"])
                    self.assertEqual([(t["rep"], t["id"]) for t in report["trials"]],
                                     [(rep, row["id"]) for rep, row in schedule(matrix)])
                    self.assertEqual(sum(t["verified"] for t in report["trials"]), matrix["jobs"])
                    for trial in report["trials"]:
                        row = matrix["rows"][trial["id"] - 1]
                        self.assertEqual(len(trial["injections"]), row["fault"]["count"])
                        self.assertTrue(all(job["pixelErrors"] == 0 for job in trial["rows"]))


class Replays(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        bundled = patch("replays.BUNDLED", self.root / "examples")
        bundled.start()
        self.addCleanup(bundled.stop)
        self.plan = presets()[0]["plan"]
        self.folder = new_run(self.root, self.plan)
        self.matrix = dict(execution=self.plan["execution"], variables=["workers"],
                           rows=[dict(id=i, jobs=1, values={"workers":i}, workload=dict(dataset=d))
                                 for i,d in enumerate(("SIPI70-v1","Kodak24-v1"),1)])
        self.report = dict(id=self.folder.name, plan=self.plan, matrix=self.matrix, trials=[
            dict(id=i, rep=r, status="passed", pixelErrors=0, verified=1, rows=[{}])
            for i in (1,2) for r in (1,2,3)])
        write_record(self.folder / "report.json", self.report)

    def test_all_groups(self):
        for template in presets():
            self.assertEqual(category(template["plan"]), template["code"])
        self.assertEqual(category({"sweep":{"users":[1,2], "side":[64,128]}}), "custom")

    def test_complete(self):
        item = publication(self.report, self.folder)
        self.assertEqual(item["datasets"], ["Kodak24-v1", "SIPI70-v1"])
        self.assertEqual(item["group"], "T01")
        write_record(self.folder / "status.json", dict(name="run", status="passed", completed=6,
                                                      total=6, replay=item))
        self.assertEqual(catalog(self.root)["cases"], [])
        self.assertIsNone(lookup(self.root, self.folder.name))
        for _ in range(2):
            select_case(self.folder, True)
        self.assertEqual(len(catalog(self.root)["cases"]), 1)
        self.assertEqual(catalog(self.root)["cases"][0]["source"], "local")
        select_case(self.folder, False)
        self.assertFalse(selected(self.folder))
        self.assertIsNone(lookup(self.root, self.folder.name))
        self.assertTrue((self.folder / "report.json").exists())
        select_case(self.folder, True)
        self.assertEqual(lookup(self.root, self.folder.name), self.report)
        write_record(self.folder / "report.json", {})
        self.assertIsNone(lookup(self.root, self.folder.name))

    def test_case_needs_selected_checks_to_pass(self):
        self.matrix["checks"] = [{"id":"baseline"}]
        write_record(self.folder / "report.json", self.report)
        self.assertIsNone(publication(self.report, self.folder))
        self.report["verification"] = [dict(id="baseline", state="failed")]
        self.assertIsNone(publication(self.report, self.folder))
        self.report["verification"] = [dict(id="baseline", state="passed")]
        write_record(self.folder / "report.json", self.report)
        self.assertIsNotNone(publication(self.report, self.folder))

    def test_legacy_and_unpublished_are_inaccessible(self):
        self.assertEqual(catalog(self.root)["cases"], [])
        for key in ("core-baseline", "photo-joint", "joint", "../matrix-x", self.folder.name):
            self.assertIsNone(lookup(self.root, key))
        self.assertEqual(set(CHECKS), set(PRESETS))
        ids = [c["id"] for p in presets() for c in p["checks"]]
        self.assertCountEqual(ids, CHECKS.keys())
        from check_catalog import directory, TOPICS, PURPOSES
        groups = directory(presets())
        self.assertEqual(len(groups), 49)
        self.assertEqual(len({g["code"] for g in groups}), 49)
        self.assertCountEqual([g["check"] for g in groups if "check" in g], CHECKS)
        self.assertCountEqual({g["topic"] for g in groups}, TOPICS)
        self.assertCountEqual({g["purpose"] for g in groups}, PURPOSES)

    def test_bundled_examples_are_distinct(self):
        self.report["environment"] = {"time": "2026-12-14T12:00:00+00:00"}
        write_record(self.folder / "report.json", self.report)
        item = publication(self.report, self.folder)
        write_record(self.folder / "status.json", dict(name="run", status="passed", completed=6,
                                                      total=6, replay=item))
        path = package(self.folder, self.root / "examples")
        with self.assertRaises(FileExistsError):
            package(self.folder, self.root / "examples")
        select_case(self.folder, True)
        self.assertEqual([c["source"] for c in catalog(self.root)["cases"]], ["developer", "local"])
        select_case(self.folder, False)
        self.assertEqual(lookup(self.root, "example-T01"), self.report)
        self.assertIsNone(lookup(self.root, self.folder.name))
        path.write_bytes(b"broken")
        self.assertEqual(catalog(self.root)["cases"], [])

    def test_standalone_case_needs_evidence_and_manual_selection(self):
        plan = dict(category="special",special="banker",name="银行家")
        folder = new_run(self.root,plan)
        report = dict(id=folder.name,plan=plan,trials=[],matrix=dict(rows=[],checks=[dict(id="banker")],
            execution=dict(repetitions=0)),verification=[dict(id="banker",state="passed")])
        self.assertIsNone(publication(report,folder))
        report["verification"].insert(0,dict(id="banker",state="evidence",evidence=dict(rows=[["ok"]])))
        write_record(folder/"report.json",report)
        write_record(folder/"status.json",dict(name=plan["name"],status="passed",completed=1,total=1,
                                                replay=publication(report,folder)))
        self.assertFalse(selected(folder))
        select_case(folder,True)
        self.assertEqual(lookup(self.root,folder.name),report)
        self.assertIn("check-banker", [c["group"] for c in catalog(self.root)["cases"]])
        select_case(folder,False)
        self.assertFalse(selected(folder))

    def test_unfinished_cannot_be_selected(self):
        with self.assertRaises(ValueError):
            select_case(self.folder, True)
        self.assertFalse(selected(self.folder))

    def test_missing_or_duplicate_round(self):
        last = self.report["trials"].pop()
        self.assertIsNone(publication(self.report, self.folder))
        last["rep"] = 1
        self.report["trials"].append(last)
        self.assertIsNone(publication(self.report, self.folder))

    def test_trial_not_public(self):
        for field,value in (("repetitions",1),("verifyPixels",False)):
            self.matrix["execution"] = dict(self.plan["execution"], **{field:value})
            self.assertIsNone(publication(self.report, self.folder))

    def test_failed_or_unverified(self):
        for field,value in (("status","failed"),("verified",0),("pixelErrors",1)):
            self.report["trials"][0][field] = value
            self.assertIsNone(publication(self.report, self.folder))
            self.report["trials"][0][field] = self.report["trials"][1][field]

    def test_sipi_inputs(self):
        work = dict(self.plan["workload"], dataset="SIPI70-v1")
        self.assertEqual(len({fixture(work,i,False)[0] for i in range(70)}), 70)

    def test_fair_can_still_be_late(self):
        rows = [dict(user=i, urgent=i>1, wait_ms=w, turn_ms=w+1)
                for i, w in enumerate((3000, 3000, 8, 12))]
        report = summarize(rows, 3000)
        self.assertEqual(report["late_fraction"], 1)
        self.assertAlmostEqual(report["normal_jain"], 1)
        self.assertEqual(report["urgent_median_ms"], 10)
        self.assertEqual(report["turnaround_p99_ms"], 3001)
