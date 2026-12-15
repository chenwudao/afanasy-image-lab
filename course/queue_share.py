"""Work-conserving class reservations. Call admit inside the submission transaction."""

import time

RETRY_WINDOW = 10


def schema(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS queue_demand(
            owner TEXT NOT NULL, high INTEGER NOT NULL, since REAL NOT NULL, expires REAL NOT NULL,
            ceiling INTEGER NOT NULL,
            PRIMARY KEY(owner,high));
    """)


def active_keys(db, native):
    active = {j["name"][6:] for j in native if j.get("name","").startswith("Image ")
              and not {"DON","ERR","OFF"}.intersection(j.get("state","").split())}
    active.update(r[0] for r in db.execute(
        "SELECT job_key FROM submissions WHERE native_id IS NULL "
        "AND job_key NOT IN (SELECT job_key FROM removed_jobs)"))
    return active


def snapshot(db, native, active, limit, now=None):
    now = time.time() if now is None else now
    urgent = {j["name"][6:] for j in native if j.get("name","").startswith("Image ")
              and j.get("priority")==100}
    urgent.update(k for k, in db.execute("SELECT job_key FROM urgent_jobs") if k in active)
    high = len(urgent & active)
    normal = len(active)-high
    waiting = [v for v, in db.execute(
        "SELECT high FROM queue_demand WHERE expires>? ORDER BY since,owner", (now,))]
    counts = [waiting.count(0),waiting.count(1)]
    return dict(limit=limit,used=[normal,high],waiting=counts,window=RETRY_WINDOW)


def admit(db, native, active, limit, owner, high, now=None):
    if not limit:
        return None
    now = time.time() if now is None else now
    db.execute("DELETE FROM queue_demand WHERE expires<=?",(now,))
    other = int(not high)
    # A waiting large upload might not qualify for the elastic small-image cap.
    # Do not keep refilling borrowed slots above its ceiling while it retries.
    cap = db.execute("SELECT min(ceiling) FROM queue_demand WHERE high=?", (other,)).fetchone()[0]
    effective = min(limit,cap) if cap else limit
    state = snapshot(db,native,active,effective,now)
    # Hold one returning admission for the other class, never split the queue by percentage.
    protected = int(state["waiting"][other]>0 and not state["used"][other])
    if protected and effective==1 and not active:
        # With one admission, two blocked classes must not reserve it against each other.
        oldest=db.execute("SELECT high FROM queue_demand ORDER BY since, rowid LIMIT 1").fetchone()
        protected=int(oldest[0]==other)
    if len(active)>=limit or (protected and effective-len(active)<=protected):
        db.execute("""INSERT INTO queue_demand VALUES(?,?,?,?,?)
                      ON CONFLICT(owner,high) DO UPDATE SET expires=excluded.expires,ceiling=excluded.ceiling""",
                   (owner,int(high),now,now+RETRY_WINDOW,limit))
        return "queue_full" if len(active)>=limit else "class_reserved"
    db.execute("DELETE FROM queue_demand WHERE owner=? AND high=?",(owner,int(high)))
    return None
