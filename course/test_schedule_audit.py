import unittest

from schedule_audit import audit_schedule


def tile(admitted, queued_ms, dispatched, sent_ms):
    return [
        dict(state="queued", attempt=0, tile=0, dispatch_sequence=admitted, time_ms=queued_ms),
        dict(state="dispatched", attempt=1, tile=0, dispatch_sequence=dispatched, time_ms=sent_ms),
    ]


class ScheduleAuditTest(unittest.TestCase):
    def test_cross_job_same_class_uses_sequences_even_on_same_millisecond(self):
        records = [("normal", 1, tile(30, 5, 2, 10)), ("normal", 1, tile(31, 5, 1, 10))]
        for policy in ("fifo", "priority"):
            a = audit_schedule(policy, records)
            self.assertEqual(a["fifo_out_of_order_dispatches"], 1)
            self.assertEqual(a["cross_job_boundaries"], 1)
            self.assertFalse(a["ok"])

    def test_separate_priority_classes_and_strict_ready_decision(self):
        earlier_normal = ("normal", 1, tile(10, 0, 1, 10))
        late_high = ("high", 1, tile(11, 9, 2, 10))
        a = audit_schedule("priority", [earlier_normal, late_high])
        self.assertFalse(a["ok"])
        self.assertEqual(a["normal_dispatches_skipping_ready_high"], 1)
        # Same tick across the independent streams cannot prove that high was waiting.
        a = audit_schedule("priority", [earlier_normal, ("high", 1, tile(11, 10, 2, 10))])
        self.assertTrue(a["ok"])
        self.assertEqual(a["normal_dispatches_with_only_same_ms_high"], 1)
        self.assertFalse(audit_schedule("fifo", [earlier_normal, late_high])["ok"])
        earlier_normal[2][-1]["decision"]=dict(quota_limited=True,slots=4,urgent_running=3,both_ready=True)
        self.assertTrue(audit_schedule("priority", [earlier_normal, late_high])["ok"])
        # A high tile dispatched before normal, even in the same ms, is no longer ready.
        a = audit_schedule("priority", [("normal", 1, tile(10, 0, 2, 10)), ("high", 1, tile(11, 9, 1, 10))])
        self.assertTrue(a["ok"])
        self.assertEqual(a["normal_dispatches_skipping_ready_high"], 0)
        self.assertEqual(a["high_dispatches_ahead_of_already_ready_normal"], 1)

    def test_experimental_modes_only_relax_order_between_jobs_in_one_class(self):
        for policy in ("weighted", "sjf", "fair", "aging", "adaptive"):
            first = ("normal", 1, tile(1, 0, 2, 15))
            second = ("normal", 1, tile(2, 5, 1, 10))
            self.assertTrue(audit_schedule(policy, [first, second])["ok"])
            self.assertFalse(audit_schedule(policy, [("high", 1, first[2]), second])["ok"])

    def test_missing_and_duplicate_records_fail_without_fabricated_inversion(self):
        r = tile(1, 6, 1, 12)
        a = audit_schedule("fifo", [("normal", 2, r + [r[-1]])])
        self.assertFalse(a["ok"])
        self.assertEqual(a["record_errors"]["missing_queued"], 1)
        self.assertEqual(a["record_errors"]["duplicate_or_invalid_dispatched"], 1)
        self.assertEqual(a["fifo_out_of_order_dispatches"], 0)
        self.assertIsNone(audit_schedule("priority", [("normal", None, [])])["ok"])


if __name__ == "__main__":
    unittest.main()
