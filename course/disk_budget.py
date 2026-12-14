"""Disk admission is serialized with submission registration."""
import math
import shutil
from io import BytesIO
from PIL import Image
from storage_view import snapshot
from resource_router import charged_memory

MIB = 1024**2
DEFAULT_MIB = 1024
LIMIT = 4096

def queue_limit(base, elastic, estimate, sample, memory_limit):
    """Expand only for small uploads under low memory pressure, never bypass an explicit limit."""
    if (not elastic or base!=32 or not 0<estimate<=2*MIB or sample.get("degraded")
            or sample.get("headroom",0)<256*MIB or "pss" not in sample
            or sample.get("ready",0)>256):
        return base
    if memory_limit and charged_memory(sample)+128*MIB>memory_limit:
        return base
    return 64


def initial(store):
    # Keep space for migration and backups. Existing volumes never grow on boot.
    free = shutil.disk_usage(store.parent if store.parent.exists() else "/").free // MIB
    for threshold, capacity in ((8192, DEFAULT_MIB), (4096, 512), (2048, 256)):
        if free >= threshold:
            return capacity
    return 64


def schema(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS disk_promises(job_key TEXT PRIMARY KEY, blocks INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS disk_request(id INTEGER PRIMARY KEY, target INTEGER, shortage INTEGER);
        CREATE TABLE IF NOT EXISTS request_origin(id INTEGER PRIMARY KEY, blocks INTEGER);
    """)


def reserve(db, store, key, encoded, active):
    with Image.open(BytesIO(encoded),formats=("PNG","JPEG")) as image:
        pixels = image.width*image.height
    # Input, formal tiles, PNG, transient staging, block rounding and manifests.
    need = math.ceil((len(encoded)+pixels*12+1024*1024)/4096)
    volume = snapshot("",True)
    disk = volume["disk"]
    held = reserved_blocks(db, volume, active)
    free = min(disk["free"],shutil.disk_usage(store).free//4096)
    if free >= held+need:
        db.execute("INSERT INTO disk_promises VALUES(?,?)",(key,need))
        return True
    target = min(LIMIT, max(64,2**math.ceil(math.log2((disk["blocks"]-disk["free"]+held+need)*1.15/256))))
    db.execute("INSERT OR REPLACE INTO request_origin VALUES(1,?)",(disk["blocks"],))
    db.execute("""INSERT INTO disk_request VALUES(1,?,?) ON CONFLICT(id)
        DO UPDATE SET target=max(target,excluded.target),shortage=max(shortage,excluded.shortage)""",
        (target,math.ceil((held+need-free)/256)))
    return False


def reserved_blocks(db, volume, active):
    jobs = {j["key"]:j for j in volume["jobs"]}
    held = 0
    for name, blocks in db.execute("SELECT job_key,blocks FROM disk_promises").fetchall():
        job = jobs.get(name)
        if job and job["finished"]:
            db.execute("DELETE FROM disk_promises WHERE job_key=?", (name,))
        elif name in active or job or db.execute("SELECT 1 FROM submissions WHERE job_key=? AND native_id IS NULL",(name,)).fetchone():
            held += max(0,blocks-(job or {}).get("blocks",0))
        else:
            db.execute("DELETE FROM disk_promises WHERE job_key=?", (name,))
    return held


def pending(db, store):
    request = db.execute("SELECT target,shortage FROM disk_request WHERE id=1").fetchone()
    if not request:
        return None
    size=(store/"disk.img").stat().st_size//MIB
    target,shortage=request
    original = db.execute("SELECT blocks FROM request_origin").fetchone()
    if size>=target and (not original or original[0]<size*256):
        db.execute("DELETE FROM disk_request")
        return None
    host=shutil.disk_usage(store).free//MIB
    return dict(current=size,target=target,shortage=shortage,
                allowed=size<target and host>=target+64 and size+shortage<=target)
