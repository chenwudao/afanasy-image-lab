"""Versioned, verified disk images. Scheduler and account state stay live."""
from contextlib import closing
import fcntl
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import threading
import time

from flask import abort, jsonify, request
import cluster_driver
from functools import partial
from image_store import fs as native_fs
from instance_snapshot import digest
from memory_manager import atomic_text, MIB
from resource_settings import read_json

# The native metrics writer otherwise creates files inside mounted images' directories.
fs = partial(native_fs, metrics=False)
VERSION = re.compile(r"[0-9]{16,20}")
VOLUME = re.compile(r"[A-Za-z0-9_-]{1,48}")
DAY = 86400


class Unavailable(Exception):
    pass


def sync_dir(folder):
    fd = os.open(folder,os.O_DIRECTORY|os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def signature(root):
    # A live rollback must never add, remove or modify a scheduler-owned job.
    lines = fs("inventory",root=root).splitlines()
    jobs = set()
    for row in lines[1:]:
        fields = row.split()
        if fields[1]==b"0" and re.fullmatch(rb"[0-9a-f]{32}",bytes.fromhex(fields[6].decode())):
            jobs.add(fields[0])
    return sorted(row for row in lines[1:] if row.split()[0] in jobs or row.split()[1] in jobs)


class Vault:
    def __init__(self, store):
        self.store = store
        self.area = store/"backup-area"
        self.live = store/"disk.img"
        self.lock = threading.Lock()
        self.busy = ""
        self.problem = ""
        self.mounted = None

    def rows(self):
        if not self.area.exists():
            return []
        rows = []
        for path in sorted(self.area.iterdir(), reverse=True):
            if not VERSION.fullmatch(path.name) or path.is_symlink():
                continue
            try:
                meta = read_json(path/"version.json",{})
            except (OSError,ValueError):
                meta = {}
            if not isinstance(meta,dict):
                meta = {}
            image = path/"disk.img"
            try:
                size = image.stat().st_size if not image.is_symlink() else 0
            except FileNotFoundError:
                size = 0
            rows.append(dict(id=path.name, time=int(path.name)//1000000, size=size,
                             kind=meta.get("kind","unknown"), generation=meta.get("generation"),
                             checked=meta.get("checked"), valid=bool(size and meta.get("sha256") and not meta.get("failed"))))
        return rows

    def status(self):
        rows = self.rows()
        mounts = self.store/"volumes"
        available = [p.name for p in mounts.iterdir() if VOLUME.fullmatch(p.name)
                     and not p.is_symlink() and (p/"disk.img").is_file()] if mounts.is_dir() else []
        return dict(rows=rows, used=sum(r["size"] for r in rows), free=shutil.disk_usage(
                    self.area if self.area.exists() else self.store).free, busy=self.busy,
                    problem=self.problem, mounted=self.mounted, volumes=sorted(available),
                    auto=self.enabled(),managed=bool(os.getenv("TILEFLOW_MANAGED")))

    def enabled(self):
        return bool(os.getenv("TILEFLOW_MANAGED")) and not (self.store/"backup-disabled").exists()

    def due(self):
        if not self.enabled() or not self.live.exists():
            return False
        rows = [r for r in self.rows() if r["valid"]]
        if not rows:
            return True
        last = rows[0]
        if time.time()-last["time"]/1000 < DAY:
            return False
        generation = int(fs("inventory",root=self.store).splitlines()[0].split()[1])
        return generation != last["generation"] or self.live.stat().st_mtime_ns > int(last["id"])

    def require_space(self, folder, copies=1):
        size = self.live.stat().st_size
        if shutil.disk_usage(folder).free < size*copies + max(256*MIB,size):
            raise Unavailable("backup_space")

    def save(self, kind):
        self.area.mkdir(mode=0o700, exist_ok=True)
        self.require_space(self.area)
        with tempfile.TemporaryDirectory(dir=self.area,prefix=".writing-") as tmp:
            stage = Path(tmp)/"image"
            stage.mkdir(mode=0o700)
            image = stage/"disk.img"
            fs("backup",image,root=self.store)
            fs("verify",root=stage)
            generation = int(fs("inventory",root=stage).splitlines()[0].split()[1])
            meta = dict(kind=kind, generation=generation, sha256=digest(image), checked=int(time.time()*1000))
            with (stage/"version.json").open("x") as output:
                json.dump(meta,output)
                output.flush()
                os.fsync(output.fileno())
            sync_dir(stage)
            key = str(time.time_ns())
            stage.rename(self.area/key)
            sync_dir(self.area)
        # Only expire versions created by this policy, after a verified replacement.
        if kind in ("auto","safety"):
            for old in [r for r in self.rows() if r["kind"]==kind and r["valid"]][3:]:
                self.remove(old["id"])
        return key

    def version(self,key):
        if not VERSION.fullmatch(key):
            abort(404)
        path = self.area/key
        if path.is_symlink() or not path.is_dir():
            abort(404)
        return path

    def remove(self,key):
        folder = self.version(key)
        files = {"disk.img","version.json","storage-metrics.tsv"}
        if any(p.name not in files or p.is_dir() for p in folder.iterdir()):
            raise Unavailable("backup_failed")
        for name in files:
            (folder/name).unlink(missing_ok=True)
        folder.rmdir()
        sync_dir(self.area)

    def verify(self,key):
        folder = self.version(key)
        meta = read_json(folder/"version.json",{})
        image = folder/"disk.img"
        if not isinstance(meta,dict):
            raise Unavailable("backup_corrupt")
        try:
            if image.is_symlink() or not image.is_file() or digest(image)!=meta.get("sha256"):
                raise Unavailable("backup_corrupt")
            fs("verify",root=folder)
        except (Unavailable,subprocess.CalledProcessError):
            meta["failed"] = True
            atomic_text(folder/"version.json",json.dumps(meta))
            raise Unavailable("backup_corrupt")
        meta.pop("failed",None)
        meta["checked"] = int(time.time()*1000)
        atomic_text(folder/"version.json",json.dumps(meta))
        return folder

    def restore(self,key):
        source = self.verify(key)
        before = self.live.stat()
        if (source/"disk.img").stat().st_size != before.st_size or signature(source)!=signature(self.store):
            raise Unavailable("backup_mismatch")
        self.require_space(self.store,2)
        with tempfile.TemporaryDirectory(dir=self.store,prefix=".restore-") as tmp:
            stage = Path(tmp)
            fs("restore",source/"disk.img",stage,root=self.store)
            fs("verify",root=stage)
            if digest(stage/"disk.img")!=read_json(source/"version.json",{})["sha256"]:
                raise Unavailable("backup_corrupt")
            safety = self.save("safety")
            with self.live.open("rb") as live:
                fcntl.flock(live,fcntl.LOCK_EX|fcntl.LOCK_NB)
                current = self.live.stat()
                if not os.path.samestat(before,current) or current.st_mtime_ns!=before.st_mtime_ns:
                    raise Unavailable("settings_busy")
                os.replace(stage/"disk.img",self.live)
                sync_dir(self.store)
        return safety

    def mount(self,name):
        if not VOLUME.fullmatch(name):
            abort(404)
        root = self.store/"volumes"/name
        image = root/"disk.img"
        if root.is_symlink() or image.is_symlink() or not image.is_file() or image.samefile(self.live):
            abort(404)
        fs("verify",root=root)
        self.browse(root,name)

    def browse(self,root,name):
        rows = fs("inventory",root=root).splitlines()
        from storage_view import inventory_view
        view = inventory_view(rows, "", True)
        disk = view["disk"]
        bs = view["block_size"]
        nodes = []
        for row in rows[1:]:
            fields = row.split()
            inode,parent,kind,size = map(int, fields[:4])
            label = bytes.fromhex(fields[6].decode()).decode("utf8","replace")
            if re.fullmatch(r"[0-9a-f]{32}",label):
                label = "作业目录"
            elif re.fullmatch(r"(files|gallery)-[0-9a-f]{64}",label):
                label = "个人文件" if label.startswith("files-") else "个人图片"
            label = re.sub(r"^[0-9a-f]{16}-","",label)
            nodes.append(dict(id=inode,parent=parent,folder=kind==1,name=label,size=size))
        self.mounted = dict(name=name, generation=disk["generation"], capacity=disk["blocks"]*bs,
                            free=disk["free"]*bs, nodes=nodes, disk=disk, owners=view["owners"],
                            job_count=len(view["jobs"]), block_size=bs)


def install(app, store, connect, active_test, pool):
    vault = Vault(store)
    app.extensions["disk_vault"] = vault

    def idle():
        if active_test() or (store/"resources.pending").exists():
            return False
        with closing(connect()) as db:
            if db.execute("SELECT 1 FROM submissions WHERE native_id IS NULL UNION ALL SELECT 1 FROM paused_jobs LIMIT 1").fetchone():
                return False
        jobs = cluster_driver.jobs()
        return jobs is not None and all(
            "RUN" not in j.get("state","").split() and {"DON","ERR","OFF"}.intersection(j.get("state","").split())
            for j in jobs if j.get("name","").startswith("Image "))

    def perform(action,key=""):
        if not vault.lock.acquire(False):
            raise Unavailable("settings_busy")
        vault.busy = action
        thread = threading.current_thread()
        original_name = thread.name
        thread.name = {"restore":"vault-restore","verify":"vault-verify","browse":"vault-verify",
                       "auto":"vault-copy","save":"vault-copy","mount":"vault-mount"}.get(action,original_name)
        try:
            if action in ("save","restore","auto") and not idle():
                raise Unavailable("settings_busy")
            if action in ("save","auto"):
                vault.save("manual" if action=="save" else "auto")
            elif action=="restore":
                vault.restore(key)
                if pool:
                    pool.trim()
            elif action=="verify":
                vault.verify(key)
            elif action=="remove":
                vault.remove(key)
            elif action=="browse":
                vault.browse(vault.verify(key),"备份 · "+time.strftime("%Y-%m-%d %H:%M",time.localtime(int(key)/1e9)))
            elif action=="mount":
                vault.mount(key)
            elif action=="unmount":
                vault.mounted = None
            elif action=="disable":
                atomic_text(store/"backup-disabled","1")
            elif action=="enable":
                (store/"backup-disabled").unlink(missing_ok=True)
            else:
                abort(404)
            vault.problem = ""
        finally:
            thread.name = original_name
            vault.busy = ""
            vault.lock.release()

    @app.get("/api/vault")
    def vault_status():
        return jsonify(vault.status())

    @app.post("/api/vault/<action>/<key>")
    def vault_action(action,key):
        if action not in ("save","enable","disable","verify","remove","restore","browse","mount","unmount"):
            abort(404)
        try:
            perform(action,key)
        except Unavailable as error:
            return jsonify(error=str(error)),409
        except (OSError,subprocess.CalledProcessError,ValueError):
            return jsonify(error="backup_failed"),503
        return jsonify(ok=True)

    def automatic():
        delay = 30
        while True:
            time.sleep(delay)
            delay = 300
            try:
                if vault.due():
                    with (store/"settings.lock").open("a") as lock:
                        fcntl.flock(lock,fcntl.LOCK_SH|fcntl.LOCK_NB)
                        if vault.enabled():
                            perform("auto")
            except (BlockingIOError,Unavailable) as error:
                if str(error)=="backup_space":
                    vault.problem = "backup_space"
            except Exception:
                vault.problem = "backup_failed"
                app.logger.exception("Automatic disk backup failed")

    if os.getenv("TILEFLOW_MANAGED") and not app.testing:
        threading.Thread(target=automatic,daemon=True,name="disk-backup").start()
