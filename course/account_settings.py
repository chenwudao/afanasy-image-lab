"""Self-service account settings. Job ownership always uses the immutable login name."""
from contextlib import closing
import secrets
import os
from pathlib import Path
import gallery
import time

from flask import abort, g, jsonify, request
from werkzeug.security import check_password_hash, generate_password_hash


def schema(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS profiles(
            name TEXT PRIMARY KEY, display_name TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS recovery_codes(
            name TEXT PRIMARY KEY, digest TEXT NOT NULL, expires INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS retired_names(name TEXT PRIMARY KEY);
    """)


def install(app, connect, cookie, digest):
    def body():
        data = request.get_json()
        if not isinstance(data, dict):
            abort(400)
        return data

    def password_hash(data):
        value = data.get("new_password")
        if not isinstance(value, str) or not 6 <= len(value) <= 256 or not value.strip():
            abort(400)
        return generate_password_hash(value, method="pbkdf2:sha256:600000")

    def verify(db, data):
        name = g.user["name"]
        password = data.get("current_password")
        row = db.execute("SELECT password FROM users WHERE name=?", (name,)).fetchone()
        if not row or not isinstance(password, str) or not check_password_hash(row[0], password):
            abort(403)
        db.execute("BEGIN IMMEDIATE")
        # A simultaneous password change, reset or logout invalidates this request.
        session = db.execute("""SELECT 1 FROM users JOIN sessions USING(name)
            WHERE name=? AND password=? AND token=? AND expires>?""",
            (name, row[0], digest(request.cookies[cookie()]), int(time.time()))).fetchone()
        if not session:
            abort(401)
        return name

    def sign_out(db, name):
        db.execute("DELETE FROM sessions WHERE name=?", (name,))
        db.execute("DELETE FROM recovery_codes WHERE name=?", (name,))
        response = jsonify(ok=True)
        response.delete_cookie(cookie())
        return response

    @app.route("/api/settings/me", methods=["GET", "POST"])
    def profile():
        name = g.user["name"]
        with closing(connect()) as db, db:
            if request.method == "POST":
                data = body()
                if set(data) != {"display_name"}:
                    abort(403)
                value = data["display_name"]
                if not isinstance(value, str) or not value.isprintable() or not 1 <= len(value.strip()) <= 32:
                    abort(400)
                db.execute("BEGIN IMMEDIATE")
                if not db.execute("SELECT 1 FROM users WHERE name=?", (name,)).fetchone():
                    abort(401)
                db.execute("INSERT OR REPLACE INTO profiles VALUES(?,?)", (name, value.strip()))
            row = db.execute("SELECT display_name FROM profiles WHERE name=?", (name,)).fetchone()
            return jsonify(name=name, display_name=row[0] if row else name, role=g.user["role"])

    @app.post("/api/settings/password")
    def change_password():
        data = body()
        with closing(connect()) as db, db:
            hashed = password_hash(data)
            name = verify(db, data)
            db.execute("UPDATE users SET password=? WHERE name=?", (hashed, name))
            return sign_out(db, name)

    @app.post("/api/settings/recovery")
    def recovery_code():
        with closing(connect()) as db, db:
            name = verify(db, body())
            code = secrets.token_urlsafe(24)
            db.execute("INSERT OR REPLACE INTO recovery_codes VALUES(?,?,?)",
                       (name, digest(code), int(time.time())+30*86400))
            return jsonify(code=code)

    @app.post("/api/reset-password")
    def reset_password():
        data = body()
        name, code = data.get("name"), data.get("code")
        if not isinstance(name, str) or not isinstance(code, str):
            abort(400)
        with closing(connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if not db.execute("DELETE FROM recovery_codes WHERE name=? AND digest=? AND expires>?",
                              (name, digest(code), int(time.time()))).rowcount:
                abort(403)
            db.execute("UPDATE users SET password=? WHERE name=?", (password_hash(data), name))
            return sign_out(db, name)

    @app.post("/api/settings/close")
    def close_account():
        data = body()
        if data.get("confirm") != g.user["name"]:
            abort(400)
        with closing(connect()) as db, db:
            name = verify(db, data)
            if g.user["role"]=="admin" and db.execute(
                    "SELECT count(*) FROM users WHERE role='admin'").fetchone()[0] <= 1:
                return jsonify(error="last_admin"), 409
            if db.execute("SELECT 1 FROM upload_budget WHERE owner=? LIMIT 1", (name,)).fetchone():
                return jsonify(error="account_has_jobs"), 409
            if (Path(os.environ["IMAGE_LAB_ROOT"])/"disk.img").exists() and gallery.usage(name):
                return jsonify(error="account_has_photos"),409
            # Never let a new principal inherit a legacy image or audit record.
            db.execute("INSERT INTO retired_names VALUES(?)", (name,))
            db.execute("DELETE FROM profiles WHERE name=?", (name,))
            db.execute("DELETE FROM urgent_limits WHERE owner=?", (name,))
            db.execute("DELETE FROM queue_demand WHERE owner=?", (name,))
            db.execute("DELETE FROM urgent_applications WHERE owner=?", (name,))
            db.execute("DELETE FROM workbench_jobs WHERE viewer=?", (name,))
            db.execute("DELETE FROM users WHERE name=?", (name,))
            return sign_out(db, name)
