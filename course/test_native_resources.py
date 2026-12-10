import subprocess
import sys
import time
import unittest

from native_resources import ResourceSampler, process_snapshot


@unittest.skipUnless(sys.platform == "linux", "Linux /proc required")
class ResourceSamplerTest(unittest.TestCase):
    def test_isolated_tree_includes_child_and_omits_unrelated_process(self):
        leaf = ("import os, sys; files=[open(os.devnull) for _ in range(24)]; "
                "print('ready',flush=True); sys.stdin.read(1)")
        parent = """
import subprocess, sys
with subprocess.Popen([sys.executable, "-c", sys.argv[1]], stdin=subprocess.PIPE, stdout=subprocess.PIPE) as child:
    assert child.stdout.readline().strip() == b"ready"
    print(child.pid, flush=True)
    sys.stdin.read(1)
    child.stdin.close()
"""
        with subprocess.Popen([sys.executable, "-c", leaf], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              start_new_session=True) as unrelated:
            try:
                self.assertEqual(unrelated.stdout.readline().strip(), b"ready")
                with subprocess.Popen([sys.executable, "-c", parent, leaf], stdin=subprocess.PIPE,
                                      stdout=subprocess.PIPE, start_new_session=True) as selected:
                    try:
                        child = int(selected.stdout.readline())
                        snapshot = process_snapshot({selected.pid})
                        self.assertEqual([p["pid"] for p in snapshot["descendants"]], [child])
                        self.assertEqual([p["pid"] for p in snapshot["daemons"]], [selected.pid])
                        self.assertGreaterEqual(snapshot["fds"], 24)
                        sampler = ResourceSampler([selected.pid], interval_s=0.01)
                        sampler.start()
                        try:
                            time.sleep(0.04)
                        finally:
                            summary = sampler.stop()
                        self.assertGreaterEqual(summary["sample_count"], 1)
                        self.assertEqual(summary["peak_processes"], 2)
                        self.assertGreaterEqual(summary["peak_fds"], 24)
                        self.assertGreater(summary["peak_rss_kib"], 0)
                    finally:
                        selected.stdin.close()
            finally:
                unrelated.stdin.close()
