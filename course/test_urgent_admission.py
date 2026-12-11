import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from web import initialize, reserve_urgent


class UrgentAdmissionTest(unittest.TestCase):
    def test_concurrency_isolation_and_window_expiry(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, IMAGE_LAB_ROOT=folder, IMAGE_LAB_AUTH_DB=folder + "/web.sqlite"):
            initialize()
            with ThreadPoolExecutor(max_workers=8) as pool:
                accepted = list(pool.map(lambda _: reserve_urgent("alice", 4, 100), range(16)))
            self.assertEqual(sum(accepted), 4)
            self.assertTrue(reserve_urgent("bob", 4, 100))
            self.assertFalse(reserve_urgent("alice", 4, 159))
            self.assertTrue(reserve_urgent("alice", 4, 160))
