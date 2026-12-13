"""Same PNG workload, in-process libvips 42, no operation-result cache."""

import ctypes as c
from ctypes.util import find_library
import json
import os
from pathlib import Path
import sys
import tempfile
import time

import cv2
import numpy as np
from single_profile import CASES, sample


def benchmark(cases=None, cores=2, rounds=3):
    lib = c.CDLL(find_library("vips") or "libvips.so.42")
    ptr = c.c_void_p
    string = c.c_char_p

    def symbol(name, restype, *args):
        function = getattr(lib, name)
        function.argtypes = args
        function.restype = restype
        return function

    if symbol("vips_init", c.c_int, string)(b"tileflow-compare"):
        raise RuntimeError("libvips initialization failed")
    symbol("vips_cache_set_max", None, c.c_int)(0)
    symbol("vips_concurrency_set", None, c.c_int)(cores)
    load = symbol("vips_image_new_from_file", ptr, string)
    invert = symbol("vips_invert", c.c_int, ptr, c.POINTER(ptr))
    conv = symbol("vips_conv", c.c_int, ptr, c.POINTER(ptr), ptr)
    rank = symbol("vips_rank", c.c_int, ptr, c.POINTER(ptr), c.c_int, c.c_int, c.c_int)
    save = symbol("vips_image_write_to_file", c.c_int, ptr, string)
    release = symbol("g_object_unref", None, ptr)
    rows = []
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "in.png"
        dst = Path(tmp) / "out.png"
        k = np.array([1, 4, 6, 4, 1])
        matrix = Path(tmp) / "kernel.mat"
        np.savetxt(matrix, np.outer(k, k), fmt="%d", header="5 5 256 0", comments="")
        kernel = load(bytes(matrix), None)
        assert kernel
        for payload, reference, info in (
            cases if cases is not None else map(lambda args: sample(*args), CASES)
        ):
            src.write_bytes(payload)
            for rep in range(-1, rounds):
                dst.unlink(missing_ok=True)
                result = ptr()
                start = time.perf_counter_ns()
                image = load(bytes(src), None)
                if not image:
                    raise RuntimeError("PNG read")
                try:
                    status = (
                        invert(image, c.byref(result), None)
                        if info["op"] == "invert"
                        else (
                            rank(image, c.byref(result), 3, 3, 4, None)
                            if info["op"] == "median"
                            else conv(image, c.byref(result), kernel, b"precision", c.c_int(0), None)
                        )
                    )
                    if status or save(result, bytes(dst) + b"[compression=6]", None):
                        raise RuntimeError("libvips operator or PNG output")
                finally:
                    if result:
                        release(result)
                    release(image)
                elapsed = (time.perf_counter_ns() - start) / 1e6
                np.testing.assert_array_equal(cv2.imread(str(dst)), reference)
                if rep >= 0:
                    rows.append(
                        dict(
                            info,
                            mode="libvips-warm",
                            rep=rep,
                            wall_ms=elapsed,
                            wrong_pixels=0,
                            mask=sorted(os.sched_getaffinity(0)),
                        )
                    )
        release(kernel)
    return rows


if __name__ == "__main__":
    if len(os.sched_getaffinity(0)) != 2:
        raise RuntimeError("run on two logical CPUs")
    Path(sys.argv[1]).write_text(json.dumps(benchmark(), indent=2))
