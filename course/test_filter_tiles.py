"""Exercise the native worker on both sides of tile boundaries and degenerate images."""

import os
from pathlib import Path
import subprocess
import tempfile
import unittest
import uuid

import cv2
import numpy as np

from image_acceptance import serial_reference


class FilterTest(unittest.TestCase):
    def test_native_tiles_match_whole_image(self):
        with tempfile.TemporaryDirectory() as root:
            env = dict(os.environ, IMAGE_LAB_ROOT=root, IMAGE_LAB_BACKEND="cpu", IMAGE_ATTEMPT="1")
            for height, width in ((1, 1), (1, 11), (11, 1), (13, 17)):
                rgb = np.random.default_rng(7).integers(0, 256, (height, width, 3), dtype=np.uint8)
                for op in ("gaussian", "sobel", "median"):
                    with self.subTest(shape=(height, width), op=op):
                        key = uuid.uuid4().hex
                        Path(root, key).mkdir()
                        env["IMAGE_JOB_KEY"] = key
                        manifest = f"{width} {height} 8 {op} normal\n"
                        subprocess.run(
                            ["af-image-fs", "prepare", "/" + key, manifest, str(rgb.size), "-"],
                            input=rgb.tobytes(),
                            env=env,
                            check=True,
                        )
                        canvas = np.empty_like(rgb)
                        tile = 0
                        for y in range(0, height, 8):
                            for x in range(0, width, 8):
                                subprocess.run(
                                    ["af-image-worker"], env=dict(env, AF_TASK_ID=str(tile)), check=True
                                )
                                path = f"/{key}/tile-{tile}.attempt-1"
                                data = subprocess.check_output(["af-image-fs", "read", path], env=env)
                                region = canvas[y : y + 8, x : x + 8]
                                region[:] = np.frombuffer(data, np.uint8).reshape(region.shape)
                                tile += 1
                        bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
                        np.testing.assert_array_equal(canvas[:, :, ::-1], serial_reference(bgr, op))
