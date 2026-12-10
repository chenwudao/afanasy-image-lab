import unittest

from attempt_timing import attempt_timings


def event(state, time_ms, attempt=1, *, pid=7, worker=None):
    return dict(state=state, time_ms=time_ms, attempt=attempt, tile=0, pid=pid, worker=worker)


class AttemptTimingTest(unittest.TestCase):
    def test_pair_by_physical_job_attempt_and_union_each_render(self):
        # Identical tile numbers and attempts in separate jobs. Their reported
        # lifetimes overlap on one render; they must not fill the other slot.
        a = [event("queued", 0, 0), event("dispatched", 10, worker="image-render-0"),
             event("started", 20), event("exit-0", 70), event("committed", 80)]
        b = [event("queued", 0, 0), event("dispatched", 45, worker="image-render-0"),
             event("started", 50, pid=9), event("exit-0", 90, pid=9), event("committed", 100)]
        result = attempt_timings([a, b], 2, True)
        self.assertEqual(result["attempts"], 2)
        self.assertEqual(result["dispatch_to_start_ms"]["median"], 7.5)
        self.assertEqual(result["start_to_observed_exit_ms"]["median"], 45)
        self.assertEqual(result["successful_exit_to_durable_commit_ms"]["median"], 10)
        busy = result["worker_busy"]
        self.assertEqual(busy["per_render_observed_union_ms"], {"image-render-0": 70, "image-render-1": 0})
        self.assertEqual(busy["overlap_removed_ms"], 20)
        self.assertEqual(busy["fraction"], 0.35)

    def test_retry_not_matched_to_prior_signal_and_incomplete_window_has_no_rate(self):
        single = [event("queued", 0, 0), event("dispatched", 1, worker="image-render-0"),
                  event("started", 2), event("signal-9", 9), event("dispatched", 12, 2, worker="image-render-0"),
                  event("started", 13, 2, pid=8), event("exit-0", 16, 2, pid=8), event("committed", 23, 2)]
        result = attempt_timings([single], 1, False)
        self.assertEqual(result["attempts"], 2)
        self.assertEqual(result["failed_exits"], 1)
        self.assertEqual(result["successful_exit_to_durable_commit_ms"]["median"], 7)
        self.assertEqual(result["successful_exit_to_durable_commit_ms"]["n"], 1)
        self.assertEqual(result["start_to_observed_exit_ms"]["n"], 2)
        self.assertIsNone(result["worker_busy"]["fraction"])

    def test_sparse_ambiguous_or_mismatched_events_do_not_invent_busy_time(self):
        complete = [event("queued", 0, 0), event("dispatched", 1), event("started", 3),
                    event("exit-0", 7), event("committed", 9)]
        for records in (complete, complete + [event("started", 5)],
                        [*complete[:3], event("exit-0", 7, pid=1234), complete[-1]],
                        [*complete[:3], event("exit-0", 2), complete[-1]]):
            result = attempt_timings([records], 1, True)
            self.assertIsNone(result["worker_busy"]["fraction"])
        self.assertIsNone(attempt_timings([], 4, True)["worker_busy"]["fraction"])


if __name__ == "__main__":
    unittest.main()
