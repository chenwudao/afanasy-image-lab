"""Afanasy submission adapter for local RGB8 images. Import submit() from the UI."""

import argparse
import math
import time
import json
import os
from pathlib import Path
import uuid
from image_store import fs
from web_native import native_request
from preset_archive import register_job

from cluster_driver import dispatch_prepared, RegistrationUnconfirmed


OPERATIONS = ("gray", "invert", "gaussian", "sobel", "median")


def submit(
    pixels,
    width,
    height,
    operation,
    priority="normal",
    side=64,
    delay_ms=0,
    *,
    original=None,
    owner=None,
    filename=None,
    max_retries=3,
    session_token=None,
    job_key=None,
    pool=None,
    backend=None,
    profile=None,
    placement=None,
):
    begin = time.perf_counter()
    if not (0 < width <= 65535 and 0 < height <= 65535 and 0 < side <= 4096):
        raise ValueError("invalid RGB8 dimensions")
    if len(pixels) != width * height * 3 or operation not in OPERATIONS:
        raise ValueError("invalid input or operation")
    priorities = {"normal": 50, "high": 100}
    level = priorities[priority]
    if not 0 <= delay_ms <= 60000:
        raise ValueError("demo delay must be 0..60000 ms")
    if not isinstance(max_retries, int) or not 0 <= max_retries <= 127:
        raise ValueError("native retry count must be 0..127")
    key = job_key or uuid.uuid4().hex
    directory = Path(os.environ["IMAGE_LAB_ROOT"]) / key
    if original is not None and original[0] not in {"jpg", "png"}:
        raise ValueError("unsupported original format")
    directory.mkdir(mode=0o700, exist_ok=job_key is not None)
    suffix, encoded = original or ("-", b"")
    try:
        if session_token is not None:
            grid = (
                {k: placement[k] for k in ("cols", "rows")} if placement and "cols" in placement else {}
            )
            admission = json.loads(
                native_request(
                    "admit-replayable" if job_key else "admit",
                    session_token,
                    key=key,
                    width=width,
                    height=height,
                    side=side,
                    operation=operation,
                    priority=priority,
                    suffix=suffix,
                    filename=filename or "",
                    rgb_size=len(pixels),
                    encoded_size=len(encoded),
                    payload=(pixels, encoded) if isinstance(pixels, memoryview) else pixels + encoded,
                    **grid,
                )
            )
            num_tiles, level, owner = admission["tiles"], admission["priority"], admission["owner"]
        else:
            # Trusted local submissions can be ownerless, as with older image manifests.
            manifest = f"{width} {height} {side} {operation} {priority}\n"
            if owner is not None:
                manifest += json.dumps({"owner": owner, "filename": filename}, ensure_ascii=True)
            fs("prepare", "/" + key, manifest, len(pixels), suffix, data=pixels + encoded)
            num_tiles = math.ceil(width / side) * math.ceil(height / side)
    except Exception:
        if job_key is None:
            directory.rmdir()
        raise
    if pool is not None:
        pool.put(key, owner, pixels)
    registered = time.perf_counter()
    native_id = dispatch_prepared(
        key,
        num_tiles,
        level,
        owner,
        delay_ms,
        max_retries,
        backend,
        replayable=job_key is not None,
        placement=placement,
    )
    if profile is not None:
        profile.update(
            admit_ms=(registered - begin) * 1000, register_ms=(time.perf_counter() - registered) * 1000
        )
    register_job(
        directory,
        native_id,
        cols=placement.get("cols") if placement else None,
        rows=placement.get("rows") if placement else None,
        suffix=suffix,
        width=width,
        height=height,
        side=side,
        operation=operation,
        priority=priority,
        owner=owner,
        filename=filename,
    )
    return native_id, directory


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("rgb", type=Path)
    parser.add_argument("width", type=int)
    parser.add_argument("height", type=int)
    parser.add_argument("--operation", choices=OPERATIONS, default="gray")
    parser.add_argument("--priority", choices=["normal", "high"], default="normal")
    args = parser.parse_args()
    print(submit(args.rgb.read_bytes(), args.width, args.height, args.operation, args.priority))
