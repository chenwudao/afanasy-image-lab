"""Generate deterministic high-resolution input signals for single-job parallelism tests."""
from pathlib import Path

import cv2
import numpy as np


def pattern(height):
    # Work in scanline bands to avoid allocating full-size floating point planes.
    width = 4096
    pixels = np.empty((height, width, 3), dtype=np.uint8)
    x = (np.arange(width, dtype=np.float32) - width/2 + .5) / (width/2)
    for start in range(0, height, 64):
        y = (np.arange(start, start+64, dtype=np.float32)[:, None] - height/2 + .5) / (width/2)
        if height == 3072:
            # Several spatial frequencies and directions, including fine oblique edges.
            phase = (4*np.sin(9*x + 2*np.cos(5*y)) + 6*np.sin(7*y - 3*np.cos(4*x))
                     + 1.5*np.sin(41*x + 17*y) + .6*np.cos(103*y - 81*x))
            value = .5 + .35*np.cos(phase) + .15*np.sin(11*phase)
            palette = cv2.COLORMAP_VIRIDIS
        else:
            # Polar zone plate with spokes, curved edges and local high frequencies.
            r, theta = np.hypot(x, y), np.arctan2(y, x)
            phase = 95*r*r + 4*np.cos(12*theta + 6*r) + 3*np.sin(24*theta - 7*r)
            value = .5 + .27*np.cos(phase) + .14*np.cos(4*phase) + .09*np.sin(96*theta)
            palette = cv2.COLORMAP_INFERNO
        pixels[start:start+64] = cv2.applyColorMap(np.rint(value*255).astype(np.uint8), palette)
    return pixels


if __name__ == "__main__":
    folder = Path(__file__).resolve().parents[1] / "dataset"
    for height in (3072, 4096):
        path = folder / f"parallel-4096x{height}.jpg"
        if not cv2.imwrite(str(path), pattern(height), [cv2.IMWRITE_JPEG_QUALITY, 92]):
            raise OSError(path)
        print(path.name, path.stat().st_size)
