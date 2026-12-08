"""Check time boundaries and saturation reporting without a running farm."""
import unittest

from http_benchmark import pressure, rate_stages, saturation


class HttpMetricsTest(unittest.TestCase):
    def test_drain_and_boundary_are_excluded(self):
        rows = [
            dict(planned_ms=0, http_send_ms=0, http_ack_ms=20, upload_http=201,
                 validated_ms=5000, width=10, height=20),
            dict(planned_ms=1000, http_send_ms=1000, http_ack_ms=1010, upload_http=201,
                 validated_ms=12000, width=15, height=10),
        ]
        events = {"job": [
            dict(state="queued", time_ms=1100), dict(state="dispatched", time_ms=6200)
        ]}
        stage, = rate_stages([.2], 10, rows, events, 1000)
        first, second = stage["windows"]
        self.assertEqual([first["verified"], second["verified"]], [0, 1])
        self.assertEqual([first["pending_http_end"], second["pending_http_end"]], [2, 1])
        self.assertEqual([first["ready_tiles_end"], second["ready_tiles_end"]], [1, 0])
        self.assertEqual(stage["total"]["verified_jobs_s"], .1)
        self.assertEqual(stage["classification"], "inconclusive")

    def test_interval_needs_successful_agreeing_repeats(self):
        trial = dict(policy="fifo", ok=True, rate_stages=[
            dict(target_jobs_s=.5, classification="kept_up"),
            dict(target_jobs_s=1, classification="growing"),
        ])
        self.assertEqual(saturation([trial], 1)["fifo"]["status"], "inconclusive")
        self.assertEqual(saturation([trial, trial], 2)["fifo"]["jobs_per_second_interval"], (.5, 1))
        self.assertEqual(saturation([trial, dict(trial, ok=False)], 2)["fifo"]["status"], "inconclusive")

    def test_tied_timestamps_cannot_prove_backlog(self):
        rows = [dict(key="n", index=0, priority="normal"), dict(key="h", index=1, priority="high")]
        events = {"n": [dict(state="queued", time_ms=10, tile=0),
                        dict(state="dispatched", time_ms=15, tile=0, worker="w")],
                  "h": [dict(state="queued", time_ms=15, tile=0)]}
        result = pressure(rows, events, 1)
        self.assertEqual(result["older_normal_tiles_still_ready"], 0)
        self.assertFalse(result["queue_pressure_witness"])


if __name__ == "__main__":
    unittest.main()
