"""Contract of the offline experiments and four-user latency metrics."""
import json
import unittest

from competition import summarize
from replays import BY_ID, CATALOG, GROUPS, ROOT, detailed, series
from preset_checks import CHECKS, PRESETS


class Replays(unittest.TestCase):
    def test_fixed_suite(self):
        from photo_set import expanded_manifest
        data=json.loads((ROOT/"results/core120.json").read_bytes())
        self.assertEqual(data["dataset"],expanded_manifest())
        photos=data["dataset"]["photos"]
        self.assertEqual(len({p["pixel_sha256"] for p in photos}),120)
        self.assertEqual(len({p["url"] for p in photos if p["collection"]=="Flowers"}),96)
        core=[case for case in CATALOG if case.get("core") and case.get("preset")]
        self.assertEqual(len(core),4)
        self.assertEqual({case["preset"] for case in core},set(data["cases"]))
        summary=series(BY_ID["core-baseline"])["三轮中位数"]
        self.assertEqual([(r["执行端"],r["校验通过"]) for r in summary],[(n,360) for n in (1,2,4,8)])
        tracks=series(BY_ID["core-baseline"])
        self.assertEqual(len(tracks["逐轮结果"]),12)
        for n in (1,2,4,8):
            for rep in (1,2,3):
                key=f"{n} 端 · 第 {rep} 轮 · "
                self.assertCountEqual([r["filename"] for r in tracks[key+"逐张计时"]],[p["name"] for p in photos])
                self.assertGreater(len(tracks[key+"内存时序"]),1)

    def test_coverage(self):
        self.assertEqual(len({dim for dim, _, _ in GROUPS}), 6)
        self.assertEqual({e["group"] for e in CATALOG}, set(range(1, 9)))
        self.assertEqual(len(BY_ID), len(CATALOG))
        self.assertEqual(set(CHECKS), set(PRESETS))
        self.assertEqual({e["preset"] for e in CATALOG if e["preset"]}, set(CHECKS))
        sources = {e["path"] for e in CATALOG}
        sources.update("results/" + e["raw"] + ".json.gz" for e in CATALOG if e["raw"])
        for path in (ROOT / "results").glob("*.json*"):
            self.assertIn(path.relative_to(ROOT).as_posix(), sources)
        for source in sources:
            self.assertTrue((ROOT / source).is_file(), source)

    def test_every_series_can_play(self):
        for entry in CATALOG:
            with self.subTest(case=entry["id"]):
                tracks = series(entry)
                self.assertTrue(tracks)
                json.dumps(tracks, allow_nan=False)
                for rows in tracks.values():
                    self.assertTrue(rows)
                    self.assertTrue(all(isinstance(r, dict) and r for r in rows))

    def test_recovery(self):
        for rows in series(BY_ID["recovery"]).values():
            self.assertEqual(sum(r["事件"]=="committed" for r in rows), 1)
            self.assertEqual(len({r["PID"] for r in rows if r["事件"]=="started"}), 2)
            self.assertEqual([r["相对毫秒"] for r in rows], sorted(r["相对毫秒"] for r in rows))

    def test_endurance(self):
        from endurance import metrics
        rows = [{"sent_ms":0,"done_ms":250,"wall_ms":250,"pixels":100,"target_ms":0,
                 "urgent":urgent, "queued":10, "dispatch":20, "last_dispatch":30,
                 "wait_ms":10, "mixed":sequence}
                for urgent,sequence in ((True,[1,2,4,5]),(False,[6]))]
        self.assertEqual(metrics(rows,1000)["longest_mixed_streak"],2)
        for n in (1,2,4,8):
            group=series(BY_ID["stream"])[f"{n} 执行端"]
            final=next(row for row in group if row["policy"]=="final")
            self.assertLessEqual(final["longest_mixed_streak"],3)
            self.assertEqual(final["verified"],50)
        self.assertEqual(len(series(BY_ID["matrix"])["所有轮次"]),84)
        summary=series(BY_ID["soak"])["排空后采样"]
        self.assertEqual(len(summary),4)
        self.assertTrue(all(r["elapsed_s"]>=900 for r in summary))

    def test_scale(self):
        trials=series(BY_ID["scale"])["所有轮次"]
        self.assertEqual(len(trials),384)
        self.assertEqual(sum(t["offer"] for t in trials),12240)
        for trial in trials:
            self.assertEqual(trial["offer"], trial["verified"]+trial["rejected_count"]+trial["failures"])

    def test_tail_excludes_refusals(self):
        entry = BY_ID["continuous-summary"]
        summary = series(entry)["pressure"]
        self.assertEqual(sum(s["rejected_count"] for s in summary), 34)
        self.assertTrue(all(s["jobs"] + s["rejected_count"] == s["offer"] for s in summary))
        for rows in detailed(entry).values():
            self.assertTrue(all((r["wall_ms"] is None) == (r["status"]!=201) for r in rows))

    def test_fair_can_still_be_late(self):
        rows = [dict(user=i, urgent=i>1, wait_ms=w, turn_ms=w+1)
                for i, w in enumerate((3000, 3000, 8, 12))]
        report = summarize(rows, 3000)
        self.assertEqual(report["late_fraction"], 1)
        self.assertAlmostEqual(report["normal_jain"], 1)
        self.assertEqual(report["urgent_median_ms"], 10)
        self.assertEqual(report["turnaround_p99_ms"], 3001)
