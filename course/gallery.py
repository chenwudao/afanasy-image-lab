"""Image records live in the native inode volume, independent of job lifetimes."""
from contextlib import closing
from dataset_catalog import PARALLEL, PARALLEL_FILES, datasets, public_info, sources
from hashlib import sha256
from io import BytesIO
import re
import secrets
from unicodedata import normalize
from pathlib import Path
from subprocess import CalledProcessError

from flask import abort, g, jsonify, request, Response
from PIL import Image
from image_store import fs
from disk_budget import reserved_blocks
from storage_view import snapshot, private_folder
from memory_manager import workspace_bytes
from resource_router import charged_memory

PUBLIC = "gallery-public"


def personal(owner):
    return "gallery-" + sha256(owner.encode()).hexdigest()


def inventory(directories=None):
    rows = fs("inventory").decode("ascii").splitlines()
    free = int(rows[0].split()[4])
    folders = {}
    nested = {}
    files = []
    for line in rows[1:]:
        fields = line.split()
        ino, parent, kind, size, blocks = map(int, fields[:5])
        if parent == 0 and kind == 1:
            name = bytes.fromhex(fields[6]).decode("utf8", "replace")
            if name.startswith(("gallery-", "files-")):
                folders[ino] = name
        elif parent:
            if kind == 1:
                nested[ino] = (parent,fields[6])
            else:
                files.append((parent,fields[6],size,blocks))
    if directories is not None:
        for parent, raw in nested.values():
            name = bytes.fromhex(raw).decode()
            if parent in folders and re.fullmatch("[a-f0-9]{16}-.+", name):
                directories.setdefault(folders[parent], {})[name[:16]] = name
    result = {name:{} for name in folders.values()}
    for parent, raw, size, blocks in files:
        if parent in nested:
            parent, prefix = nested[parent]
            raw = prefix+"2f"+raw
        if parent in folders:
            result[folders[parent]][bytes.fromhex(raw).decode()] = (size,blocks)
    return free, result


def seed():
    """Called on demo startup before the farm accepts jobs. Preserve working space."""
    root = Path(__file__).parents[1]/"dataset"
    free, folders = inventory()
    # An existing directory (even an empty one) belongs to the administrator.
    if PUBLIC in folders:
        return
    paths = [root/p["name"] for p in sources().values()] + sorted(root.glob("sipi-*.png"))
    from photo_set import photo
    import cv2
    cases = [(0,384,256,"png"),(24,160,160,"png"),(4,65,63,"jpg"),(2,1,1,"png"),
             (1,513,385,"png"),(0,1920,1080,"jpg"),(1,2049,1537,"jpg"),
             (5,2560,1600,"jpg"),(8,3840,2160,"jpg")]
    def samples():
        for name in PARALLEL_FILES:
            yield name, (root/name).read_bytes()
        for p in paths[:120]:
            yield p.name,p.read_bytes()
        for i,w,h,ext in cases:
            name = f"case-{w}x{h}.{ext}"
            ok, data = cv2.imencode("."+ext,photo(i,w,h))
            if not ok:
                raise ValueError(name)
            yield name,data.tobytes()
        for p in paths[120:]:
            yield p.name,p.read_bytes()
    for name, data in samples():
        blocks = (len(data)+4091)//4092
        if free < blocks + 8192:
            print("Gallery import paused: preserving 32 MiB for jobs", flush=True)
            break
        if PUBLIC not in folders:
            fs("mkdir","/"+PUBLIC)
            folders[PUBLIC]={}
        fs("put","/"+PUBLIC+"/"+name,data=data)
        free -= blocks


def entries(owner, directories=None):
    _, folders = inventory(directories)
    for folder in (personal(owner),PUBLIC):
        private = folder != PUBLIC
        for raw, (size, blocks) in folders.get(folder,{}).items():
            path = "/"+folder+"/"+raw
            sub, _, raw = raw.rpartition("/")
            uploaded = bool(re.match(r"^[0-9a-f]{16}-", raw))
            name = raw[17:] if private or uploaded else raw
            meta = sources().get(name,{}) if not private and not uploaded else {}
            info = dict(group="我的图片", datasets={}) if private else public_info(raw)
            yield path, dict(id=sha256(path.encode()).hexdigest(), name=name, folder=sub[:16] or None, **info,
                             private=private, size=size, blocks=blocks,
                             **{k:meta[k] for k in ("url","credit","license") if k in meta})


def lookup(owner, key):
    for path, item in entries(owner):
        if item["id"] == key:
            return path, item
    abort(404)


def read(owner, key):
    path,item = lookup(owner,key)
    return item["name"], fs("read",path), PARALLEL in item["datasets"]


def usage(owner, folders=None):
    if folders is None:
        folders = inventory()[1]
    return sum(s for folder in (personal(owner), private_folder(owner))
               for s,_ in folders.get(folder,{}).values())


def target_owner():
    owner = request.args.get("owner", g.user["name"])
    if owner != g.user["name"] and g.user["role"] != "admin":
        abort(403)
    return owner


def install(app, connect, lock, lanes, budget, latest_memory, quota):
    @app.get("/api/gallery")
    def library():
        owner = g.user["name"]
        dirs = {}
        items = [item for _,item in entries(owner, dirs)]
        folders = [dict(id=key, name=raw[17:], private=root!=PUBLIC)
                   for root in (personal(owner), PUBLIC) for key,raw in dirs.get(root, {}).items()]
        return jsonify(items=items, folders=folders,
                       datasets={k:len(v) for k,v in datasets().items()})

    @app.post("/api/gallery/folders")
    @app.post("/api/gallery/folders/<key>/remove")
    def gallery_folder(key=None):
        owner = target_owner()
        public = request.args.get("public") == "1"
        if public and g.user["role"] != "admin":
            abort(403)
        root = PUBLIC if public else personal(owner)
        with lock, closing(connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if not db.execute("SELECT 1 FROM users WHERE name=?", (owner,)).fetchone():
                abort(404)
            directories = {}
            _, files = inventory(directories)
            dirs = directories.get(root, {})
            if key is not None:
                if key not in dirs:
                    abort(404)
                if any(n.startswith(dirs[key]+"/") for n in files[root]):
                    return jsonify(error="folder_not_empty"),409
                fs("rm", "/"+root+"/"+dirs[key])
                return jsonify(ok=True)
            name = normalize("NFC", request.form.get("name",""))
            if (not name or name != name.strip(" .") or len(name.encode()) > 58
                    or not name.isprintable() or re.search(r'[\\/:*?"<>|]',name)):
                return jsonify(error="file_name"),400
            if name in datasets() or any(raw[17:]==name for raw in dirs.values()):
                return jsonify(error="file_exists"),409
            disk = snapshot("",True)["disk"]
            if disk["inodes"] - disk["used_inodes"] < max(8,disk["inodes"]//4)+2:
                return jsonify(error="file_full"),507
            key = secrets.token_hex(8)
            if root not in files:
                fs("mkdir","/"+root)
            fs("mkdir","/"+root+"/"+key+"-"+name)
            return jsonify(id=key),201

    @app.get("/api/gallery/<key>")
    def library_image(key):
        name, data, _ = read(g.user["name"],key)
        mime = "image/png" if data.startswith(b"\x89PNG") else "image/jpeg"
        return Response(data,mimetype=mime,headers={"Cache-Control":"private, no-store",
                                                    "X-Content-Type-Options":"nosniff"})

    @app.post("/api/gallery/<key>/remove")
    def library_remove(key):
        with lock:
            path, item = lookup(target_owner(),key)
            if not item["private"] and g.user["role"] != "admin":
                abort(403)
            fs("rm",path)
        return jsonify(ok=True)

    @app.post("/api/gallery/public")
    def public_library_save():
        return save_image(g.user["name"], public=True)

    @app.post("/api/gallery")
    def library_save():
        return save_image(target_owner(), public=False)

    def save_image(owner, public):
        file = request.files.get("image")
        if not file or not file.filename:
            abort(400)
        with lanes:
            data = file.read()
            try:
                need = workspace_bytes(data)
                sample = latest_memory()
                if need > sample.get("headroom",need):
                    raise MemoryError
                with budget.reserve(owner,need,charged_memory(sample)):
                    with Image.open(BytesIO(data),formats=("PNG","JPEG")) as img:
                        img.load()
                        ext = ".png" if img.format=="PNG" else ".jpg"
            except MemoryError:
                return jsonify(error="memory_budget"),429
            except OverflowError:
                abort(413)
            except (ValueError,OSError,SyntaxError):
                abort(400)
            stem = re.sub(r"[^\w .-]", "_", Path(file.filename).stem).strip(". ") or "image"
            name = sha256(data).hexdigest()[:16]+"-"+stem.encode()[:52].decode("utf8","ignore")+ext
            folder = PUBLIC if public else personal(owner)
            with lock, closing(connect()) as db, db:
                db.execute("BEGIN IMMEDIATE")
                if not db.execute("SELECT 1 FROM users WHERE name=?", (owner,)).fetchone():
                    abort(404)
                directories = {}
                free, folders = inventory(directories)
                sub = request.args.get("folder")
                if sub is not None:
                    raw = directories.get(folder,{}).get(sub)
                    if raw is None:
                        abort(404)
                    name = raw+"/"+name
                path = "/"+folder+"/"+name
                files = folders.get(folder,{})
                if name in files:
                    return jsonify(id=sha256(path.encode()).hexdigest())
                used = db.execute("SELECT COALESCE(SUM(original_bytes),0) FROM upload_budget WHERE owner=?", (owner,)).fetchone()[0]
                if not public and quota and used+usage(owner,folders)+len(data)>quota:
                    return jsonify(error="upload_quota"),413
                volume = snapshot("", True)
                held = reserved_blocks(db, volume, ())
                free = min(free, volume["disk"]["free"])
                if free < held+(len(data)+4091)//4092+1:
                    return jsonify(error="library_full"),507
                try:
                    if folder not in folders:
                        fs("mkdir","/"+folder)
                    fs("put",path,data=data)
                except CalledProcessError:
                    return jsonify(error="library_write"),503
        return jsonify(id=sha256(path.encode()).hexdigest()),201
