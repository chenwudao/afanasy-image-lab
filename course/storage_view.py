"""Read a consistent inode snapshot, then reduce it to the session's scope."""

import json
import re
from collections import Counter
from image_store import fs

CATEGORIES = ("original", "source", "tiles", "result", "temporary", "metadata")


def category(name):
    if name in ("original.png", "original.jpg"):
        return "original"
    if name == "source.rgb":
        return "source"
    if name == "result.png":
        return "result"
    if re.fullmatch(r"tile-\d+\.rgb", name):
        return "tiles"
    if ".attempt-" in name:
        return "temporary"
    return "metadata"


def snapshot(user, admin):
    lines = fs("inventory").decode("ascii").splitlines()
    version, generation, blocks, system, free, inodes = map(int, lines[0].split())
    nodes = {}
    for line in lines[1:]:
        parts = line.split()
        ino, parent, kind, size, count, first = map(int, parts[:6])
        name = bytes.fromhex(parts[6]).decode("utf8", errors="replace")
        node = dict(
            inode=ino,
            parent=parent,
            name=name,
            kind=kind,
            size=size,
            blocks=count,
            first=first if count else None,
        )
        if len(parts) == 8:
            try:
                header, identity = bytes.fromhex(parts[7]).decode().split("\n", 1)
                fields = header.split()
                ident = json.loads(identity)
                node["job"] = dict(
                    owner=ident["owner"], filename=ident.get("filename"), operation=fields[3]
                )
            except (ValueError, KeyError, IndexError, TypeError):
                pass
        nodes[ino] = node
    jobs = {}
    for item in nodes.values():
        if item["kind"] == 1 and item["parent"] == 0 and re.fullmatch("[0-9a-f]{32}", item["name"]):
            jobs[item["inode"]] = dict(
                key=item["name"], owner=None, filename=None, files=[], sizes=Counter(), blocks=0, size=0
            )
    for item in nodes.values():
        job = jobs.get(item["parent"])
        if not job:
            continue
        if "job" in item:
            job.update(item.pop("job"))
        job["sizes"][category(item["name"])] += item["blocks"] * 4096
        job["blocks"] += item["blocks"]
        job["size"] += item["size"]
        if not admin:
            item = {k: item[k] for k in ("name", "size", "blocks")}
        job["files"].append(item)
    visible = []
    owners = {}
    for ino, job in jobs.items():
        if not admin and job["owner"] != user:
            continue
        if admin:
            job["inode"] = ino
        job["committed"] = sum(category(f["name"]) == "tiles" for f in job["files"])
        job["finished"] = any(category(f["name"]) == "result" for f in job["files"])
        owner = job["owner"] or "未归属"
        group = owners.setdefault(owner, dict(owner=owner, count=0, blocks=0, size=0))
        group["count"] += 1
        group["blocks"] += job["blocks"]
        group["size"] += job["size"]
        visible.append(job)
    disk = None
    if admin:
        disk = dict(
            version=version,
            generation=generation,
            blocks=blocks,
            system=system,
            free=free,
            other=blocks - system - free - sum(j["blocks"] for j in visible),
            inodes=inodes,
            used_inodes=1 + len(nodes),
        )
    return dict(
        disk=disk,
        jobs=sorted(visible, key=lambda j: -j["blocks"]),
        owners=sorted(owners.values(), key=lambda o: -o["blocks"]),
        block_size=4096,
    )
