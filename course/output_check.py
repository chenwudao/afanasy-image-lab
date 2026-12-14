"""Independent, whole-image CPU check for ImageNexus's deterministic RGB8 operations."""

import cv2
import numpy as np


def decode(payload, flags):
    return cv2.imdecode(np.frombuffer(payload, dtype=np.uint8), flags)


def reference(bgr, operation):
    if operation == "invert":
        return cv2.bitwise_not(bgr)
    if operation == "gaussian":
        return cv2.GaussianBlur(bgr, (5, 5), 0, borderType=cv2.BORDER_REPLICATE)
    if operation == "median":
        return cv2.medianBlur(bgr, 3)
    if operation not in ("gray", "sobel"):
        raise ValueError("unknown operator")
    b, g, r = cv2.split(bgr.astype(np.uint16))
    gray = ((r * 77 + g * 150 + b * 29 + 128) // 256).astype(np.uint8)
    if operation == "sobel":
        gx = cv2.Sobel(gray, cv2.CV_16S, 1, 0, borderType=cv2.BORDER_REPLICATE)
        gy = cv2.Sobel(gray, cv2.CV_16S, 0, 1, borderType=cv2.BORDER_REPLICATE)
        gray = np.minimum(255, np.abs(gx) + np.abs(gy)).astype(np.uint8)
    return cv2.cvtColor(gray, cv2.COLOR_GRAY2BGR)


def compare(original, result, job):
    # Bound temporary arrays by processing horizontal strips with fresh halos.
    h, w = job["height"], job["width"]
    source = decode(original, cv2.IMREAD_COLOR | cv2.IMREAD_IGNORE_ORIENTATION)
    actual = decode(result, cv2.IMREAD_UNCHANGED)
    if source is None or source.shape != (h, w, 3):
        raise ValueError("invalid original")
    if actual is None or actual.shape != source.shape or actual.dtype != np.uint8:
        raise ValueError("invalid result")
    mismatches = 0
    rows = max(1, min(128, 262144 // w))
    for top in range(0, h, rows):
        bottom = min(h, top + rows)
        start = max(top - 2, 0)
        ref = reference(source[start : bottom + 2], job["operation"])[top - start : bottom - start]
        mismatches += int(np.count_nonzero(np.any(ref != actual[top:bottom], axis=2)))
    return dict(verified=mismatches == 0, wrong_pixels=mismatches, pixels=w * h, method="independent-cpu")
