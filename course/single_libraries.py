"""Fresh processes and warm OpenCV on the same PNG bytes as single_profile."""

import argparse
import json
import os
from pathlib import Path
import subprocess
import inspect
import tempfile
import time

import cv2
import numpy as np
from single_profile import CASES, sample


def process(src, dst, op):
    cv2.setNumThreads(2)
    img = cv2.imread(str(src))
    out = (
        cv2.bitwise_not(img)
        if op == "invert"
        else cv2.GaussianBlur(img, (5, 5), 0, borderType=cv2.BORDER_REPLICATE)
    )
    assert cv2.imwrite(str(dst), out, [cv2.IMWRITE_PNG_COMPRESSION, 6])


def run(path):
    rows = []
    assert len(os.sched_getaffinity(0)) == 2
    with tempfile.TemporaryDirectory() as temp:
        src = Path(temp) / "input.png"
        dst = Path(temp) / "result.png"
        matrix = Path(temp) / "gauss.mat"
        k = np.array([1, 4, 6, 4, 1])
        np.savetxt(matrix, np.outer(k, k), fmt="%d", header="5 5 256 0", comments="")
        for case in CASES:
            payload, expected, info = sample(*case)
            src.write_bytes(payload)
            operation = info["op"]
            commands = {
                "opencv": [
                    "/usr/bin/python3",
                    "-c",
                    "import cv2,sys\n"
                    + inspect.getsource(process)
                    + "\nprocess(*sys.argv[1:])",
                    str(src),
                    str(dst),
                    operation,
                ],
                "libvips": [
                    "vips",
                    "invert" if operation == "invert" else "conv",
                    str(src),
                    str(dst) + "[compression=6]",
                    *([str(matrix), "--precision=integer"] if operation == "gaussian" else []),
                    "--vips-concurrency=2",
                ],
                "opencv-warm": None,
            }
            process(src, dst, operation)
            for rep in range(3):
                names = list(commands)
                for name in names[rep:] + names[:rep]:
                    dst.unlink()
                    start = time.perf_counter_ns()
                    if commands[name]:
                        subprocess.run(commands[name], check=True)
                    else:
                        process(src, dst, operation)
                    wall = (time.perf_counter_ns() - start) / 1e6
                    result = cv2.imread(str(dst))
                    np.testing.assert_array_equal(result, expected)
                    rows.append(
                        dict(
                            info,
                            mode=name,
                            rep=rep,
                            wall_ms=wall,
                            wrong_pixels=0,
                            mask=sorted(os.sched_getaffinity(0)),
                        )
                    )
                    print(case, name, round(wall, 2), flush=True)
                    path.write_text(json.dumps(rows, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    run(parser.parse_args().output)
