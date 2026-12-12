"""Afanasy submission adapter for local RGB8 images. Import submit() from the UI."""
import argparse
import math
import json
import os
from pathlib import Path
import uuid
from image_store import fs
from web_native import native_request
from preset_archive import register_job

class RegistrationUnconfirmed(RuntimeError):
    pass


OPERATIONS = ("gray", "invert", "gaussian", "sobel", "median")


def submit(pixels, width, height, operation, priority="normal", side=64, delay_ms=0, *, original=None, owner=None, filename=None, max_retries=3, session_token=None, job_key=None):
    import af
    if not (0 < width <= 65535 and 0 < height <= 65535 and 0 < side <= 1024):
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
            admission = json.loads(native_request("admit-replayable" if job_key else "admit", session_token, key=key, width=width,
                height=height, side=side, operation=operation, priority=priority, suffix=suffix,
                filename=filename or "", rgb_size=len(pixels), encoded_size=len(encoded), payload=pixels + encoded))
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
    job = af.Job("Image " + key)
    job.setPriority(level)
    block = af.Block("tiles", "image_tile")
    block.setNumeric(0, num_tiles - 1, 1)
    block.setEnv("IMAGE_LAB_BACKEND", os.getenv("IMAGE_LAB_BACKEND", "cpu"), False)
    if job_key:
        block.setEnv("IMAGE_REPLAYABLE", "1", False)
    block.setEnv("IMAGE_JOB_KEY", key, False)
    block.setEnv("IMAGE_DEMO_DELAY_MS", str(delay_ms), False)
    block.setCapacity(1)
    block.setMaxRunTasksPerHost(1)
    block.setErrorsRetries(max_retries)
    block.setCommand("exec af-image-worker", False, False)
    job.blocks.append(block)
    try:
        ok, reply = job.send()
    except (OSError, RuntimeError, ValueError, TypeError) as exc:
        raise RegistrationUnconfirmed(key) from exc
    if not ok or not isinstance(reply, dict) or reply.get("id", 0) <= 0:
        raise RegistrationUnconfirmed(key)
    register_job(directory, reply["id"], width=width, height=height, side=side, operation=operation,
                 priority=priority, owner=owner, filename=filename)
    return reply["id"], directory


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("rgb", type=Path)
    parser.add_argument("width", type=int)
    parser.add_argument("height", type=int)
    parser.add_argument("--operation", choices=OPERATIONS, default="gray")
    parser.add_argument("--priority", choices=["normal", "high"], default="normal")
    args = parser.parse_args()
    print(submit(args.rgb.read_bytes(), args.width, args.height, args.operation, args.priority))
