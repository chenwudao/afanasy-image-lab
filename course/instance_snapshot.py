"""Offline copy and restore of a trusted private instance. Never replace an existing directory."""

import argparse
import fcntl
import hashlib
import json
from pathlib import Path
import shutil
import sqlite3
import tempfile

from image_store import fs


def digest(path):
    result = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024**2), b""):
            result.update(block)
    return result.hexdigest()


def files(root):
    for path in sorted(root.rglob("*")):
        if path.relative_to(root).parts[0] in {"backup-area","volumes"}:
            continue
        if path.is_symlink():
            raise ValueError("symbolic link inside instance")
        if path.is_dir():
            continue
        if not path.is_file():
            raise ValueError("unsupported special file")
        name = path.relative_to(root).as_posix()
        if name in {
            "console.lock",
            "settings.lock",
            "launcher-active",
            "resources.pending",
            "workers.pending",
            "workers.result",
            "snapshot.json",
            "memory.json",
            "cpu-fallback.tmp",
            "console-config.json",
            "storage-metrics.tsv",
        }:
            continue
        if name.startswith("resident-") or name.startswith("disk-before-"):
            continue
        yield name, path


def verify(root):
    fs("verify", root=root)
    if (root / "web.sqlite").is_file():
        with sqlite3.connect((root / "web.sqlite").as_uri() + "?mode=ro", uri=True) as db:
            if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise ValueError("invalid account database")
    if not (root / "server").is_dir():
        raise ValueError("missing scheduler state")


def copy_instance(source, dest, restore=False):
    source = source.resolve(strict=True)
    dest = dest.resolve()
    if dest.exists() or source in dest.parents:
        raise ValueError("use a new directory outside the source")
    lock_path = source / ("snapshot.json" if restore else "console.lock")
    with lock_path.open("rb") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if (source / "resources.pending").exists() or (source / "workers.pending").exists():
            raise ValueError("unfinished settings change")
        verify(source)
        manifest = {name: digest(path) for name, path in files(source)}
        if restore and json.loads(lock.read()) != manifest:
            raise ValueError("snapshot checksum mismatch")
        with tempfile.TemporaryDirectory(dir=dest.parent, prefix=".tileflow-") as tmp:
            staging = Path(tmp) / "instance"
            staging.mkdir(mode=0o700)
            for directory in source.rglob("*"):
                if directory.is_dir() and directory.relative_to(source).parts[0] not in {"backup-area","volumes"}:
                    (staging / directory.relative_to(source)).mkdir(
                        mode=0o700, parents=True, exist_ok=True
                    )
            for name, path in files(source):
                target = staging / name
                shutil.copyfile(path, target)
                target.chmod(0o600)
                if digest(target) != manifest[name]:
                    raise ValueError("copy checksum mismatch")
            verify(staging)
            if restore:
                # The restored instance must issue fresh sessions.
                if (staging / "web.sqlite").exists():
                    with sqlite3.connect(staging / "web.sqlite") as db:
                        db.execute("DELETE FROM sessions")
                        db.execute("DELETE FROM invites")
                (staging / "console.lock").touch(mode=0o600)
            else:
                (staging / "snapshot.json").write_text(json.dumps(manifest, sort_keys=True))
            if dest.exists():
                raise FileExistsError(dest)
            staging.rename(dest)
    return len(manifest)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("save", "restore"))
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    print(copy_instance(args.source, args.destination, args.action == "restore"), "files verified")
