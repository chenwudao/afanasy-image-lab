"""Invariants for request reservations, shared buffer lifetime and slot bounds."""

import os
import sys
import unittest

from memory_manager import Admission, SourcePool, target_slots


class MemoryTests(unittest.TestCase):
    def test_limit_and_release_on_exception(self):
        pool = SourcePool(0, 0)
        budget = Admission(100, 50, pool)
        with self.assertRaisesRegex(ValueError, "injected"):
            with budget.reserve("a", 40, 10):
                with self.assertRaises(MemoryError):
                    with budget.reserve("a", 11, 10):
                        self.fail()
                with budget.reserve("b", 50, 10):
                    with self.assertRaises(MemoryError):
                        with budget.reserve("c", 1, 10):
                            self.fail()
                raise ValueError("injected")
        self.assertEqual(budget.snapshot()["reserved"], 0)
        self.assertEqual(budget.snapshot()["peak_reserved"], 90)
        self.assertEqual(budget.snapshot()["refused"], 2)

    @unittest.skipUnless(sys.platform == "linux", "Linux memfd")
    def test_pool_lifetime_per_user_and_seals(self):
        pool = SourcePool(9, 6)
        self.addCleanup(pool.trim)
        pool.put("a1", "a", b"111")
        pool.put("b1", "b", b"222")
        pool.put("a2", "a", b"333")
        retained = os.dup(pool.entries["a1"][0])
        try:
            pool.put("a3", "a", b"444")
            self.assertEqual(set(pool.entries), {"a2", "a3", "b1"})
            self.assertEqual(os.pread(retained, 3, 0), b"111")
            with self.assertRaises(OSError):
                os.pwrite(retained, b"x", 0)
        finally:
            os.close(retained)
        pool.put("c", "c", b"555")
        self.assertNotIn("b1", pool.entries)
        pool.put("huge", "c", b"x" * 7)
        self.assertEqual(pool.snapshot()["bypassed"], 1)
        self.assertEqual(pool.snapshot()["used"], 9)
        with Admission(20, 0, pool).reserve("owner", 15, 0):
            self.assertEqual(pool.snapshot()["used"], 0)

    def test_capacity(self):
        self.assertEqual(target_slots(8, 0, 0, 128, 16), 1)
        self.assertEqual(target_slots(8, 15, 2, 32, 16), 4)
        self.assertEqual(target_slots(4, 15, 2, 300, 16), 4)
        self.assertEqual(target_slots(8, 15, 4, -500, 16), 1)
