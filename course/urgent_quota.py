"""Outstanding urgent jobs, per-account overrides and administrator decisions."""
from collections import Counter
from contextlib import closing
import time

from flask import abort, g, jsonify, request

import cluster_driver as driver
import queue_share


def schema(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS urgent_limits(owner TEXT PRIMARY KEY, slots INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS urgent_jobs(job_key TEXT PRIMARY KEY);
        CREATE TABLE IF NOT EXISTS urgent_applications(
            id INTEGER PRIMARY KEY, owner TEXT NOT NULL, requested INTEGER NOT NULL,
            reason TEXT NOT NULL, created INTEGER NOT NULL, state TEXT NOT NULL,
            reviewer TEXT, reviewed INTEGER);
        CREATE UNIQUE INDEX IF NOT EXISTS urgent_pending
            ON urgent_applications(owner) WHERE state='pending';
        CREATE INDEX IF NOT EXISTS urgent_history ON urgent_applications(owner,id);
        CREATE TRIGGER IF NOT EXISTS release_urgent AFTER DELETE ON upload_budget
            BEGIN DELETE FROM urgent_jobs WHERE job_key=old.job_key; END;
    """)


def usage(db, native):
    if native is None:
        abort(503)
    paused = {r[0] for r in db.execute("SELECT job_key FROM paused_jobs")}
    pending = {r[0] for r in db.execute("SELECT job_key FROM submissions WHERE native_id IS NULL")}
    urgent = {r[0] for r in db.execute("SELECT job_key FROM urgent_jobs")}
    occupied = set(pending)
    for job in native:
        name = job.get("name", "")
        if not name.startswith("Image "):
            continue
        key = name[6:]
        state = set(job.get("state", "").split())
        if not state.intersection({"DON","ERR"}) and ("OFF" not in state or key in paused):
            occupied.add(key)
            # Include high priority jobs created before this schema was installed.
            if job.get("priority") == 100:
                urgent.add(key)
    counted = occupied & urgent
    return Counter(owner for key,owner in db.execute(
        "SELECT job_key,owner FROM upload_budget WHERE job_key NOT IN (SELECT job_key FROM removed_jobs)"
    ) if key in counted)


def limits(db, default):
    values = dict(db.execute("SELECT owner,slots FROM urgent_limits"))
    return values.pop("",default), values


def reserve(db, native, owner, key, default):
    # The upload transaction inserts the budget and pending submission before commit.
    base, overrides = limits(db,default)
    if usage(db,native)[owner] >= overrides.get(owner,base):
        return False
    db.execute("INSERT INTO urgent_jobs VALUES(?)",(key,))
    return True


def install(app, connect, default, max_active):
    def slots(value):
        if type(value) is not int or not 0 <= value <= 4096:
            abort(400)
        return value

    def payload():
        data=request.get_json()
        if not isinstance(data,dict):
            abort(400)
        return data

    @app.get("/api/urgent")
    def urgent_status():
        owner=g.user["name"]
        with closing(connect()) as db:
            base, overrides=limits(db,default)
            limit=overrides.get(owner,base)
            used=usage(db,driver.jobs())[owner]
            row=db.execute("SELECT * FROM urgent_applications WHERE owner=? ORDER BY id DESC LIMIT 1",
                           (owner,)).fetchone()
            pending = (db.execute("SELECT count(*) FROM urgent_applications WHERE state='pending'").fetchone()[0]
                       if g.user["role"]=="admin" else None)
            return jsonify(limit=limit,used=used,pending=pending,available=max(0,limit-used) if limit is not None else None,
                           application=dict(row) if row else None)

    @app.post("/api/urgent/apply")
    def urgent_apply():
        owner=g.user["name"]
        data=payload()
        target=slots(data.get("requested"))
        reason=data.get("reason","")
        if not isinstance(reason,str) or len(reason)>200:
            abort(400)
        with closing(connect()) as db,db:
            db.execute("BEGIN IMMEDIATE")
            base, overrides=limits(db,default)
            current=overrides.get(owner,base)
            if current is None or target<=current:
                return jsonify(error="increase_required"),400
            if db.execute("SELECT 1 FROM urgent_applications WHERE owner=? AND state='pending'",(owner,)).fetchone():
                return jsonify(error="already_pending"),409
            cursor=db.execute("""INSERT INTO urgent_applications(owner,requested,reason,created,state)
                                 VALUES(?,?,?,?,'pending')""",(owner,target,reason.strip(),int(time.time())))
            return jsonify(id=cursor.lastrowid),201

    @app.route("/api/urgent/manage",methods=["GET","POST"])
    def urgent_manage():
        if g.user["role"]!="admin":
            abort(403)
        with closing(connect()) as db,db:
            if request.method=="GET":
                base, overrides=limits(db,default)
                native=driver.jobs()
                used=usage(db,native)
                share=queue_share.snapshot(db,native,queue_share.active_keys(db,native),max_active)
                users=[dict(name=name,used=used[name],limit=overrides.get(name,base),custom=name in overrides)
                       for name, in db.execute("SELECT name FROM users ORDER BY name")]
                records=[dict(row) for row in db.execute(
                    "SELECT * FROM urgent_applications ORDER BY state='pending' DESC,id DESC")]
                return jsonify(default=base,users=users,records=records,share=share)
            data=payload()
            action=data.get("action")
            db.execute("BEGIN IMMEDIATE")
            if action=="share":
                if "percent" not in data:
                    abort(400)
                value=data["percent"]
                if value is not None and (type(value) is not int or not 1<=value<=99):
                    abort(400)
                db.execute("INSERT OR REPLACE INTO queue_share VALUES(1,?)",(value,))
            elif action in ("approve","reject"):
                if type(data.get("id")) is not int:
                    abort(400)
                row=db.execute("SELECT * FROM urgent_applications WHERE id=? AND state='pending'",
                               (data["id"],)).fetchone()
                if not row:
                    abort(409)
                owner=row["owner"]
                if action=="approve":
                    base, overrides=limits(db,default)
                    if row["requested"]>overrides.get(owner,base):
                        db.execute("INSERT OR REPLACE INTO urgent_limits VALUES(?,?)",(owner,row["requested"]))
                db.execute("UPDATE urgent_applications SET state=?, reviewer=?, reviewed=? WHERE id=?",
                           ("approved" if action=="approve" else "rejected",g.user["name"],int(time.time()),row["id"]))
            elif action in ("default","set","inherit"):
                owner="" if action=="default" else data.get("owner")
                if action!="default" and (not isinstance(owner,str) or not owner or not db.execute(
                        "SELECT 1 FROM users WHERE name=?",(owner,)).fetchone()):
                    abort(400)
                if action=="inherit":
                    db.execute("DELETE FROM urgent_limits WHERE owner=?",(owner,))
                else:
                    db.execute("INSERT OR REPLACE INTO urgent_limits VALUES(?,?)",(owner,slots(data.get("limit"))))
            else:
                abort(400)
            return jsonify(ok=True)
