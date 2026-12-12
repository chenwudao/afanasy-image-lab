"""Incremental reads of another image console's isolated event directory."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from control import read_events


class EventReaderTest(unittest.TestCase):
    def test_explicit_root_and_partial_record(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, clear=True):
            key = "a"*32
            folder = Path(tmp)/key
            folder.mkdir()
            log = folder/"events.tsv"
            first = b"1000\t0\t1\tstarted\t12\t1\n"
            second = b"1001\t0\t1\tcommitted\t0\t2\n"
            log.write_bytes(first + second[:-1])
            cursor, rows = read_events(key, root=tmp)
            self.assertEqual(cursor, len(first))
            self.assertEqual([r["state"] for r in rows], ["started"])
            with log.open("ab") as handle:
                handle.write(b"\n")
            end, rows = read_events(key, cursor, root=tmp)
            self.assertEqual(end, len(first+second))
            self.assertEqual([r["state"] for r in rows], ["committed"])
            with self.assertRaises(ValueError):
                read_events("../other", root=tmp)
