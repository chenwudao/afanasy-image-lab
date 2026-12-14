"""Read a consistent inode snapshot, then reduce it to the session's scope."""

import json
from hashlib import sha256
import re
from collections import Counter
from image_store import fs
from dataset_catalog import public_info, datasets

CATEGORIES = ("original", "source", "tiles", "result", "temporary", "metadata")


def private_folder(owner):
    return "files-" + sha256(owner.encode()).hexdigest()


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


def snapshot(user, admin, accounts=None):
    return inventory_view(fs("inventory").splitlines(), user, admin, accounts)


def inventory_view(rows, user, admin, accounts=None):
    """Use the same checkpoint for the tree, allocation totals and per-owner usage."""
    lines = [row.decode("ascii") for row in rows]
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
    personal = []
    personal_blocks = 0
    folder = private_folder(user)
    file_dirs = {i: n["name"] for i, n in nodes.items() if not n["parent"] and n["kind"] == 1
                 and re.fullmatch(r"files-[a-f0-9]{64}", n["name"])}
    subdirs = {i:n for i,n in nodes.items() if n["parent"] in file_dirs and n["kind"] == 1}
    directories = []
    for node in nodes.values():
        sub = subdirs.get(node["parent"])
        parent = file_dirs.get(sub["parent"] if sub else node["parent"])
        if parent is None:
            continue
        personal_blocks += node["blocks"]
        if parent == folder and re.fullmatch(r"[a-f0-9]{16}-.+", node["name"]):
            if node["kind"] == 1:
                directories.append(dict(id=node["name"][:16], name=node["name"][17:]))
                continue
            # The first 32 bytes hold the SHA-256 digest, never part of the download.
            personal.append(dict(id=node["name"][:16], name=node["name"][17:],
                                 size=max(0, node["size"]-32), blocks=node["blocks"]))
            if sub:
                personal[-1]["folder"] = sub["name"][:16]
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
        gallery_dirs = {i for i, node in nodes.items() if node["parent"] == 0 and
                        node["kind"] == 1 and node["name"].startswith("gallery-")}
        gallery_dirs |= {n["inode"] for n in nodes.values() if n["kind"]==1 and n["parent"] in gallery_dirs}
        library = sum(node["blocks"] for node in nodes.values() if node["parent"] in gallery_dirs)
        disk = dict(
            library=library,
            personal=personal_blocks,
            version=version,
            generation=generation,
            blocks=blocks,
            system=system,
            free=free,
            other=blocks - system - free - sum(j["blocks"] for j in visible),
            inodes=inodes,
            used_inodes=1 + len(nodes),
        )
    roots = []
    if admin and accounts is not None:
        # Keep non-job entries from the same checkpoint, including unrecognized directories.
        owners_by_root = {prefix+sha256(a.encode()).hexdigest(): a
                          for a in accounts for prefix in ("gallery-", "files-")}
        for n in nodes.values():
            if n["parent"]:
                nodes[n["parent"]].setdefault("children", []).append(n)
            elif n["inode"] not in jobs:
                n["owner"] = owners_by_root.get(n["name"])
                roots.append(n)
        for root in roots:
            if root["owner"]:
                group = owners.setdefault(root["owner"],dict(owner=root["owner"],count=0,blocks=0,size=0))
                pending = [root]
                allocated = 0
                while pending:
                    entry = pending.pop()
                    allocated += entry["blocks"]
                    pending.extend(entry.get("children",[]))
                group["file_blocks"] = group.get("file_blocks",0) + allocated
            if root["name"] == "gallery-public" or (root["name"].startswith("gallery-") and root["owner"]):
                if root["name"] == "gallery-public":
                    root["datasets"] = {k:len(v) for k,v in datasets().items()}
                for child in root.get("children", []):
                    path = "/"+root["name"]+"/"+child["name"]
                    if child["kind"] == 1:
                        for photo in child.get("children", []):
                            photo["gallery_id"] = sha256((path+"/"+photo["name"]).encode()).hexdigest()
                    else:
                        if root["name"] == "gallery-public":
                            child.update(public_info(child["name"]))
                        child["gallery_id"] = sha256(path.encode()).hexdigest()
    return dict(
        roots=roots, directories=directories,
        disk=disk,
        personal=sorted(personal, key=lambda f: f["name"]),
        jobs=sorted(visible, key=lambda j: -j["blocks"]),
        owners=sorted(owners.values(), key=lambda o: -o["blocks"]),
        block_size=4096,
    )
