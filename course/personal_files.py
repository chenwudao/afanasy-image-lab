"""Session-scoped opaque files on disk.img. No client-supplied filesystem paths."""
from contextlib import closing
from hashlib import sha256
from io import BytesIO
import re
import secrets
import subprocess
from threading import Lock
from unicodedata import normalize

from flask import abort, g, jsonify, request, send_file

import gallery
from disk_budget import reserved_blocks
from image_store import fs
from storage_view import private_folder, snapshot

LIMIT = 8 * 1024 * 1024


def install(app, connect, lock, quota):
    # Serialize file buffers independently so downloads never hold the job admission lock.
    file_lock = Lock()

    @app.post("/api/files")
    def create_personal_file():
        return create(False)

    @app.post("/api/folders")
    def create_personal_folder():
        return create(True)

    def create(directory):
        owner = gallery.target_owner()
        upload = request.files.get("file")
        name = request.form.get("name","") if directory else (upload.filename if upload else "")
        name = normalize("NFC", name or "")
        if (not name or name != name.strip(" .") or len(name.encode()) > 58
                or not name.isprintable() or re.search(r'[\\/:*?"<>|]', name)):
            return jsonify(error="file_name"), 400
        with file_lock:
            if directory:
                return save(owner, name, None)
            data = upload.stream.read(LIMIT + 1)
            if not data or len(data) > LIMIT:
                return jsonify(error="file_size"), 413
            return save(owner, name, data)

    def save(owner, name, data):
        with lock, closing(connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if not db.execute("SELECT 1 FROM users WHERE name=?", (owner,)).fetchone():
                abort(404)
            volume = snapshot(owner, True)
            parent = request.args.get("folder")
            folder = "/"+private_folder(owner)
            if parent is not None:
                if data is None:
                    abort(400)
                folder += "/" + raw_folder(volume, parent)
            if any(f["name"] == name and f.get("folder")==parent for f in volume["personal"]+volume["directories"]):
                return jsonify(error="file_exists"), 409
            disk = volume["disk"]
            inodes = max(8, disk["inodes"] // 4)
            key = secrets.token_hex(8)
            if data is None:
                try:
                    fs("folder-create",folder,key+"-"+name,inodes)
                except subprocess.CalledProcessError as exc:
                    if exc.returncode == 47:
                        return jsonify(error="file_full"),507
                    if exc.returncode == 46:
                        return jsonify(error="file_exists"),409
                    raise
                return jsonify(id=key),201
            digest = sha256(data).digest()
            if quota:
                used = db.execute("SELECT COALESCE(SUM(original_bytes),0) FROM upload_budget WHERE owner=?",
                                  (owner,)).fetchone()[0]
                if used + gallery.usage(owner) + len(data) + len(digest) > quota:
                    return jsonify(error="upload_quota"), 413
            # Keep active job reservations plus working space for small jobs and metadata.
            blocks = reserved_blocks(db, volume, ()) + max(16, disk["blocks"] // 20)
            try:
                fs("file-create", folder, key+"-"+name,
                   len(data)+len(digest), blocks, inodes, data=digest+data)
            except subprocess.CalledProcessError as exc:
                if exc.returncode == 46:
                    return jsonify(error="file_exists"), 409
                if exc.returncode == 47:
                    return jsonify(error="file_full"), 507
                raise
        return jsonify(id=key, sha256=digest.hex()), 201

    def raw_folder(volume, key):
        for item in volume["directories"]:
            if item["id"] == key:
                return key+"-"+item["name"]
        abort(404)

    @app.post("/api/folders/<key>/remove")
    def remove_personal_folder(key):
        owner = gallery.target_owner()
        with file_lock:
            volume = snapshot(owner,False)
            raw = raw_folder(volume,key)
            if any(f.get("folder")==key for f in volume["personal"]):
                return jsonify(error="folder_not_empty"),409
            fs("folder-remove","/"+private_folder(owner),raw)
        return jsonify(ok=True)

    def access(key, action):
        owner = gallery.target_owner()
        if action=="download" and owner!=g.user["name"]:
            abort(403)
        with file_lock:
            volume = snapshot(owner, False)
            item = next((f for f in volume["personal"] if f["id"] == key), None)
            if item is None:
                abort(404)
            folder = "/" + private_folder(owner)
            if "folder" in item:
                folder += "/" + raw_folder(volume, item["folder"])
            raw = key + "-" + item["name"]
            if not 0 < item["size"] <= LIMIT:
                return jsonify(error="file_integrity"), 409
            try:
                record = fs("read", folder+"/"+raw)
            except subprocess.CalledProcessError:
                return jsonify(error="file_unreadable"), 503
            data = record[32:]
            digest = sha256(data).digest()
            if len(data) != item["size"] or digest != record[:32]:
                return jsonify(error="file_integrity"), 409
            if action == "remove":
                fs("file-remove", folder, raw)
                return jsonify(ok=True)
        if action == "verify":
            return jsonify(sha256=digest.hex(), size=len(data))
        return send_file(BytesIO(data), mimetype="application/octet-stream", as_attachment=True,
                         download_name=item["name"])

    @app.get("/api/files/<key>/download")
    def download_personal_file(key):
        return access(key, "download")

    @app.post("/api/files/<key>/verify")
    def verify_personal_file(key):
        return access(key, "verify")

    @app.post("/api/files/<key>/remove")
    def remove_personal_file(key):
        return access(key, "remove")
