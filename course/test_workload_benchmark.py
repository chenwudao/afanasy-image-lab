import math
from pathlib import Path
import tempfile
import unittest

from workload_benchmark import (Job, capacity_estimate, evidence, latency_summary,
                                paired_comparison, planned_side, round_order, scenarios,
                                storage_metrics, study_variants, tiles)


def event(offset, state, tile=0, sequence=0, attempt=1):
    return dict(time_ms=1000 + offset, state=state, tile=tile,
                dispatch_sequence=sequence, attempt=attempt)


class WorkloadEvidenceTest(unittest.TestCase):
    def test_full_profile_separates_job_count_from_equal_work(self):
        cases = scenarios("full")
        self.assertEqual(len(cases["burst-medium"]), 8)
        self.assertEqual(len(cases["burst-high"]), 32)
        for name in ("granularity-one", "granularity-four", "granularity-sixteen"):
            jobs = cases[name]
            self.assertEqual(sum(job.width * job.height for job in jobs), 512 ** 2)
            self.assertEqual(sum(tiles(job, 64) for job in jobs), 64)
        self.assertEqual(tiles(Job(130, 150), 64), 9)
        self.assertEqual(len([job for job in cases["sustained"] if job.priority == "high"]), 12)

    def test_timing_first_dispatch_matches_its_own_attempt_and_png_commit(self):
        normal = [event(0, "queued"), event(0, "queued", tile=1),
                  event(10, "dispatched", sequence=1),
                  event(10, "dispatched", tile=1, sequence=2),
                  event(12, "started", tile=1), event(14, "started"),
                  event(34, "committed", tile=1), event(50, "committed")]
        high = [event(10, "queued"), event(11, "dispatched", sequence=3),
                event(13, "started"), event(20, "committed")]
        rows, queue, order, violations, summary = evidence(
            [Job(128, 64), Job(64, 64, "high")], [normal, high], ["done", "done"],
            ["normalhash", "highhash"], 1000, 30, 64)
        self.assertEqual(rows[0]["first_dispatch_wait_ms"], 10)
        self.assertEqual(rows[0]["first_launch_gap_ms"], 4)
        self.assertEqual(rows[0]["completion_ms"], 50)
        self.assertEqual(summary["by_priority"]["normal"]["unfinished_at_cutoff"], 1)
        self.assertEqual(summary["by_priority"]["high"]["unfinished_at_cutoff"], 0)
        self.assertEqual(summary["batch_makespan_ms"], 50)
        self.assertTrue(math.isclose(summary["jobs_per_second"], 40))
        self.assertTrue(math.isclose(summary["megapixels_per_second"], 0.24576))
        self.assertEqual(summary["peak_ready_tiles_upper_bound"], 3)
        self.assertEqual(queue[-1]["ready_tiles"], 0)
        self.assertEqual([e["job_index"] for e in order], [0, 0, 1])
        self.assertEqual(violations, 0)

    def test_failed_and_not_admitted_jobs_are_not_successful_samples(self):
        double = [event(0, "queued"), event(1, "dispatched", sequence=1),
                  event(20, "committed"), event(21, "committed")]
        rows, _, _, _, summary = evidence(
            [Job(64, 64), Job(64, 64)], [double, []], ["done", "not_submitted"],
            ["hash", None], 1000, 30, 64)
        self.assertEqual([row["status"] for row in rows], ["invalid", "not_submitted"])
        self.assertIsNone(summary["jobs_per_second"])
        self.assertEqual(summary["by_priority"]["normal"]["completion_ms"]["n"], 0)
        self.assertEqual(summary["by_priority"]["normal"]["unfinished_at_cutoff"], 2)

    def test_out_of_order_tile_is_detected_using_dispatch_sequence(self):
        records = [event(0, "queued"), event(0, "queued", tile=1),
                   event(1, "dispatched", tile=1, sequence=1), event(1, "dispatched", sequence=2)]
        _, _, _, violations, _ = evidence(
            [Job(128, 64)], [records], ["timeout"], [None], 1000, 30, 64)
        self.assertEqual(violations, 2)

    def test_unserved_waits_are_visible_at_the_cutoff(self):
        _, _, _, _, summary = evidence(
            [Job(64, 64), Job(64, 64)], [[event(5, "queued")], []],
            ["timeout", "not_submitted"], [None, None], 1000, 30, 64)
        normal = summary["by_priority"]["normal"]
        self.assertEqual(normal["planned"], 2)
        self.assertEqual(normal["admitted"], 1)
        self.assertEqual(normal["undispatched_at_cutoff"], 1)
        self.assertEqual(normal["max_elapsed_without_first_dispatch_ms"], 25)

    def test_tiles_still_wait_after_the_job_starts(self):
        records = [event(2, "queued", tile=t, attempt=0) for t in range(3)]
        records.extend([event(3, "dispatched", sequence=1),
                        event(35, "dispatched", tile=1, sequence=2)])
        _, _, _, _, summary = evidence([Job(192, 64)], [records], ["timeout"],
                                       [None], 1000, 30, 64)
        group = summary["by_priority"]["normal"]
        self.assertEqual(group["undispatched_at_cutoff"], 0)
        self.assertEqual(group["tiles_still_waiting_at_cutoff"], 2)
        self.assertEqual(group["oldest_waiting_tile_ms_at_cutoff"], 28)
        self.assertEqual(group["tile_first_dispatch_wait_ms"]["max"], 33)
        self.assertEqual(group["tile_first_dispatch_wait_ms"]["n"], 2)

    def test_capacity_and_percentile(self):
        with tempfile.TemporaryDirectory() as temp:
            png = Path(temp) / "input.png"
            png.write_bytes(b"sample")
            blocks, inodes = capacity_estimate([Job(130, 150)], {(130, 150): (png, None)}, 64)
            self.assertGreater(blocks * 4092, 130 * 150 * 6)
            self.assertEqual(inodes, 17)
        self.assertIsNone(latency_summary(range(19))["p95"])
        self.assertEqual(latency_summary(range(20))["p95"], 18)

    def test_studies_change_one_factor_and_rotate_every_position(self):
        for study, varying in (("scheduling", "policy"), ("tiling", "tile_mode"),
                               ("workers", "workers"), ("cache", "cache_blocks")):
            options = study_variants(study, 4, 64, [2, 4], [4, 64])
            for other in set(options[0]._fields) - {varying, "label"}:
                self.assertEqual(len({getattr(option, other) for option in options}), 1)
            self.assertEqual(len({o.label for o in options}), len(options))
            orders = [round_order(options, i) for i in range(1, len(options) + 1)]
            for i in range(len(options)):
                self.assertEqual(set(order[i] for order in orders), set(options))
        self.assertEqual(study_variants("workers", 4, 64, [2], [64])[0].workers, 1)
        self.assertEqual(study_variants("cache", 4, 64, [2], [64])[0].cache_blocks, 0)

    def test_threshold_and_manifest_geometry_drive_each_jobs_tile_counts(self):
        threshold = scenarios("quick")["tile-threshold"][0]
        self.assertEqual([tiles(threshold, planned_side(threshold, 64, mode))
                          for mode in ("whole-image", "fixed", "adaptive")], [1, 143, 42])
        with self.assertRaisesRegex(ValueError, "1024"):
            planned_side(Job(1025, 20), 64, "whole-image")
        jobs = [Job(1, 80), Job(65, 65)]
        committed = [[event(3, "committed")]] * 2
        rows, _, _, _, summary = evidence(jobs, committed, ["done"] * 2, ["verified"] * 2, 1000, 10,
                                          64, mode="whole-image", manifest_sides=[80, 64])
        self.assertEqual([r["tiles"] for r in rows], [1, 4])
        self.assertEqual([r["status"] for r in rows], ["done", "invalid"])
        self.assertEqual(summary["planned_pixels"], 80 + 65**2)

    def test_cache_and_ablation_statistics_exclude_verification_and_failed_pairs(self):
        with tempfile.TemporaryDirectory() as d:
            log = Path(d) / "storage-metrics.tsv"
            log.write_text("9\t3\twrite\t0\t204\t-\t0\t0\n"
                           "10\t3\tread\t1\t20\t-\t0\t0\n"
                           "11\t4\twrite\t5\t30\tjob\t8\t9\n"
                           "19\t3\tread\t0\t100\t-\t0\t0\n")
            result = storage_metrics(log, 10, 11)
        self.assertEqual(result["transactions"], 2)
        self.assertEqual(result["by_mode"]["read"]["total_hold_ns"], 20)
        self.assertEqual(result["finalizations"][0]["persist_ns"], 9)
        group = {"first_dispatch_wait_ms": {"median": 10}, "completion_ms": {"median": 20}}
        before = dict(study="workers", case="size", round=2, label="workers-1", workers=1, ok=True,
                      summary=dict(batch_makespan_ms=200, jobs_per_second=5, megapixels_per_second=0.1,
                                   by_priority={"normal": group, "high": group}))
        after = dict(before, label="workers-4", workers=4,
                     summary=dict(before["summary"], batch_makespan_ms=100, jobs_per_second=10))
        comparison = paired_comparison(before, after)
        self.assertEqual(comparison["makespan_speedup"], 2)
        self.assertEqual(comparison["worker_efficiency"], 0.5)
        self.assertEqual(comparison["delta_makespan_ms"], -100)
        self.assertIsNone(paired_comparison(before, dict(after, ok=False))["makespan_speedup"])
        with self.assertRaisesRegex(ValueError, "same study"):
            paired_comparison(before, dict(after, round=3))


if __name__ == "__main__":
    unittest.main()
