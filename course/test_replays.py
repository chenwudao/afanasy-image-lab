"""Contract of the offline experiments and four-user latency metrics."""
import json
import unittest

from competition import summarize
from replays import BY_ID, CATALOG, GROUPS, ROOT, detailed, series
from preset_checks import CHECKS, PRESETS


class Replays(unittest.TestCase):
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
