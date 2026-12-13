import unittest

import cv2
import numpy as np

from image_acceptance import serial_reference
from output_check import compare
from submit import OPERATIONS


def png(image):
    return cv2.imencode(".png", image)[1].tobytes()


class CheckPixels(unittest.TestCase):
    def test_edges_and_strip_boundaries(self):
        for h, w in [(1, 1), (1, 21), (42, 1), (259, 13)]:
            img = np.random.default_rng(27).integers(0, 256, (h, w, 3), np.uint8)
            for op in OPERATIONS:
                with self.subTest(height=h, width=w, op=op):
                    job = dict(height=h, width=w, operation=op)
                    ref = serial_reference(img, op)
                    self.assertTrue(compare(png(img), png(ref), job)["verified"])
                    ref[min(h - 1, 128), 0, :] ^= 1
                    self.assertEqual(compare(png(img), png(ref), job)["wrong_pixels"], 1)

    def test_invalid_result(self):
        original = png(np.zeros((1, 3, 3), np.uint8))
        for result in (b"bad", png(np.zeros((3, 1, 3), np.uint8)), png(np.zeros((1, 3), np.uint8))):
            with self.assertRaises(ValueError):
                compare(original, result, dict(height=1, width=3, operation="gray"))
