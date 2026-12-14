"""Invariants for request reservations, shared buffer lifetime and slot bounds."""

import os
import sys
import unittest

from memory_manager import Admission, SourcePool, SwapMonitor, target_slots, process_usage, memory_sample, pool_limits, MIB


class MemoryTests(unittest.TestCase):
    def test_pcb_scope_and_start_tick(self):
        from memory_manager import process_detail
        from pathlib import Path
        pid = os.getpid()
        sample = memory_sample([pid])
        started = sample["process_rows"][0]["started"]
        for target, tick in [(pid, started + 1), (pid + 1, started)]:
            with self.assertRaises(ProcessLookupError):
                process_detail(sample, target, tick, Path.cwd())
        info = process_detail(sample, pid, started, Path.cwd())
        self.assertEqual(info["ppid"], os.getppid())
        self.assertGreater(info["regions"]["stack"]["size"], 0)
        self.assertGreaterEqual(info["rss"], info["pss"])

    def test_named_mappings(self):
        from memory_manager import mapped_memory
        lines = """a-b rw-p 0 00:00 0 [heap]
Size: 8 kB
Rss: 4 kB
b-c rw-p 0 00:00 0
Size: 64 kB
Rss: 32 kB
c-d rw-p 0 00:00 0 [stack]
Size: 16 kB
Rss: 8 kB"""
        self.assertEqual(mapped_memory(lines.splitlines()),
                         {"heap": {"size": 8192, "rss": 4096}, "stack": {"size": 16384, "rss": 8192}})

    def test_swap_pressure(self):
        monitor=SwapMonitor()
        memory=dict(headroom=192*MIB)
        info=dict(MemAvailable=200000,SwapTotal=2048,SwapFree=1024)
        def sample(t):
            return monitor.observe(t,info,dict(pswpin=0,pswpout=t*2*MIB//os.sysconf("SC_PAGE_SIZE")),memory)
        self.assertEqual(sample(1)["used"],MIB)
        self.assertFalse(sample(2)["pressure"])
        self.assertFalse(sample(3)["pressure"])
        self.assertTrue(sample(4)["pressure"])
        self.assertEqual(pool_limits(memory,0),(32*MIB,16*MIB))
        memory["swap_pressure"]=True
        self.assertEqual(pool_limits(memory,0),(16*MIB,8*MIB))
        self.assertEqual(pool_limits(memory,0,64*MIB,32*MIB),(64*MIB,32*MIB))
        memory["headroom"]=1024*MIB
        self.assertTrue(sample(5)["pressure"])
        self.assertFalse(sample(15)["pressure"])
        info.update(SwapTotal=0,SwapFree=0)
        self.assertFalse(sample(16)["pressure"])

    def test_live_cache_limits(self):
        sample = dict(headroom=2048*MIB, pss=192*MIB)
        self.assertEqual(pool_limits(sample,768*MIB),(128*MIB,64*MIB))
        self.assertEqual(pool_limits(sample,768*MIB,32*MIB),(32*MIB,16*MIB))
        self.assertEqual(pool_limits(sample,768*MIB,per_user=48*MIB),(128*MIB,48*MIB))
        sample["headroom"]=128*MIB
        self.assertEqual(pool_limits(sample,768*MIB),(16*MIB,8*MIB))
        self.assertEqual(pool_limits(sample,768*MIB,32*MIB,12*MIB),(32*MIB,12*MIB))
        sample.update(pss=710*MIB,swap=58*MIB,headroom=2048*MIB)
        self.assertEqual(pool_limits(sample,768*MIB),(0,0))
        sample.update(pss=760*MIB,swap=0)
        self.assertEqual(pool_limits(sample,768*MIB),(0,0))

    def test_live_shrink_preserves_reader(self):
        pool=SourcePool(100,80)
        self.addCleanup(pool.trim)
        pool.put("a","alice",b"a"*20)
        pool.put("b","bob",b"b"*20)
        pool.put("c","alice",b"c"*20)
        reader=os.dup(pool.entries["a"][0])
        self.addCleanup(os.close,reader)
        pool.resize(50,20)
        self.assertEqual(list(pool.entries),["b","c"])
        self.assertEqual(os.pread(reader,20,0),b"a"*20)
        pool.resize(0,0)
        self.assertEqual(pool.snapshot()["used"],0)
        pool.resize(100,60)
        pool.put("d","bob",b"d"*50)
        self.assertEqual(pool.snapshot()["used"],50)

    def test_process_intervals(self):
        ticks = os.sysconf("SC_CLK_TCK")
        row = dict(pid=5, started=10, ticks=ticks)
        previous = process_usage([row], {}, 1, 4)
        self.assertIsNone(row["cpu_pct"])
        row["ticks"] = 2*ticks
        previous = process_usage([row], previous, 3, 4)
        self.assertEqual(row["cpu_pct"], 12.5)
        row.update(started=11, ticks=3*ticks)
        self.assertEqual(len(process_usage([row], previous, 4, 4)), 1)
        self.assertIsNone(row["cpu_pct"])

    def test_process_accounting(self):
        sample = memory_sample([os.getpid(), os.getpid()])
        self.assertEqual(sample["processes"], len(sample["process_rows"]))
        self.assertEqual(sample["pss"], sum(r["pss"] for r in sample["process_rows"]))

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
