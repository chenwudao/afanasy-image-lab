"""Validate checkpoint fallback and payload checks on disposable images."""

import json
import os
from pathlib import Path
import struct
import subprocess
import tempfile
import zlib


def exercise(folder):
    def run(*args, data=None, ok=True):
        result = subprocess.run(
            ["af-image-fs", *args],
            env=dict(os.environ, IMAGE_LAB_ROOT=str(folder)),
            capture_output=True,
            input=data,
        )
        if ok != (result.returncode == 0):
            raise AssertionError((args, result.returncode, result.stderr))
        return result.stdout

    run("init", "64")
    image = folder / "disk.img"
    old = b"committed-before-interruption" * 400
    new = b"replacement-after-commit" * 510
    run("put", "/proof", data=old)
    before = image.read_bytes()
    run("put", "/proof", data=new)
    final = image.read_bytes()
    _, version, _, _, bank_blocks = struct.unpack_from("<5I", final)
    assert version == 2
    offsets = [4096, 4096 * (1 + bank_blocks)]
    header = max(offsets, key=lambda pos: struct.unpack_from("<Q", final, pos)[0])
    assert run("read", "/proof") == new
    snapshots = {}
    for label, published in (("before-header", 0), ("torn-header", 8), ("complete", 16)):
        interrupted = bytearray(final)
        interrupted[header + published : header + 16] = before[header + published : header + 16]
        image.write_bytes(interrupted)
        data = run("read", "/proof")
        assert data == (new if published == 16 else old)
        run("verify")
        snapshots[label] = "new" if data == new else "old"
    backup = folder / "backup.img"
    run("backup", str(backup))
    changed = bytearray(final)
    pos = final.index(new[:16])
    changed[pos] ^= 1
    image.write_bytes(changed)
    run("read", "/proof", ok=False)
    run("verify", ok=False)
    run("backup", str(folder / "invalid.img"), ok=False)
    restore = folder / "restored"
    restore.mkdir()
    run("restore", str(image), str(restore), ok=False)
    assert not (restore / "disk.img").exists()
    run("restore", str(backup), str(restore))
    assert (restore / "disk.img").read_bytes() == final
    corrupt = bytearray(final)
    for offset in offsets:
        corrupt[offset + 16] ^= 1
    image.write_bytes(corrupt)
    run("verify", ok=False)
    image.write_bytes(final[:-1])
    run("verify", ok=False)
    image.write_bytes(b"")
    run("init", "64", ok=False)
    assert image.stat().st_size == 0
    # A minimal original-format image remains readable and explicitly lacks payload CRCs.
    legacy = bytearray(64 * 4096)
    struct.pack_into("<5I", legacy, 0, 0x42465331, 1, 64, 32, 1)
    meta = bytearray(32 * 96 + 8)
    struct.pack_into("<I", meta, 16, 1)
    meta[32 * 96] = 7
    struct.pack_into("<QII", legacy, 4096, 1, zlib.crc32(meta), 0x42465331)
    legacy[4112 : 4112 + len(meta)] = meta
    image.write_bytes(legacy)
    assert b"unavailable" in run("verify")
    run("put", "/legacy", data=old)
    assert run("read", "/legacy") == old
    from console_cluster import verify_store

    assert "unavailable" in verify_store(folder)
    image.rename(folder / "offline.img")
    try:
        verify_store(folder)
    except RuntimeError as exc:
        assert "disk.img missing" in str(exc)
    else:
        raise AssertionError("missing image silently recreated")
    assert not image.exists()
    return dict(
        missing_image_rejected=True,
        checkpoints=snapshots,
        corrupt_read_rejected=True,
        corrupt_copy_rejected=True,
        backup_restored=True,
        broken_banks_rejected=True,
        truncation_rejected=True,
        legacy_read_write=True,
    )


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        print(json.dumps(exercise(Path(tmp)), indent=2))
