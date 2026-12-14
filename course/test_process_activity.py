import os
import threading
import time
import unittest

from memory_manager import memory_sample
from process_activity import Activity, apportion, classify


class ActivityTests(unittest.TestCase):
    def test_live_membership(self):
        monitor = Activity(None)
        stop = threading.Event()
        thread = threading.Thread(name="source-budget", target=stop.wait)
        thread.start()
        try:
            memory = memory_sample([os.getpid()])
            memory["time_ms"] = int(time.time()*1000)
            memory["process_rows"] *= 2
            rows = monitor.sample(memory)
            self.assertIs(rows, monitor.sample(memory))
            row, = rows
            self.assertEqual(row["pss"], memory["pss"])
            tasks = {t["tid"]: t for t in row["threads"]}
            self.assertEqual(tasks[thread.native_id]["category"], "memory")
            self.assertTrue(all("pss" not in t for t in tasks.values()))
        finally:
            stop.set()
            thread.join()
        memory["time_ms"] += 1000
        row, = monitor.sample(memory)
        self.assertNotIn(thread.native_id, [t["tid"] for t in row["threads"]])
        memory["time_ms"] += 1000
        memory["process_rows"][0]["started"] += 1
        self.assertEqual(monitor.sample(memory), [])

    def test_split_bounds_and_reuse(self):
        def sample(ticks, delta, started=3):
            row = dict(pid=1, started=2, ticks=ticks, cpu_pct=12.34,
                       threads=[dict(tid=2, started=started, role="copy",
                                     category="backup", ticks=delta)])
            current = {}
            apportion(row, previous, current)
            previous.update(current)
            share = row["threads"][0]["cpu_pct"]
            self.assertGreaterEqual(row["cpu_pct"], 0)
            self.assertAlmostEqual(row["cpu_pct"] + (share or 0), 12.34)
            return share
        previous = {}
        self.assertIsNone(sample(10, 2))
        self.assertEqual(sample(20, 7), 6.17)
        self.assertEqual(sample(30, 18), 12.34)
        self.assertIsNone(sample(40, 19, started=4))

    def test_native_roles(self):
        self.assertEqual(classify("af-image-fs", b"backup")[0], "backup")
        self.assertEqual(classify("af-image-fs", b"read")[0], "io")
        self.assertEqual(classify("afrender")[0], "renders")
        self.assertEqual(classify("afserver")[0], "scheduler")
