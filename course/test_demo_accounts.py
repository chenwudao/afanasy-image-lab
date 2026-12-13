"""Demo credentials belong only to a new demo database."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from contextlib import closing

from werkzeug.security import check_password_hash
from web import account, connect, create_app, initialize_demo


class DemoAccountsTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        env = patch.dict(os.environ, IMAGE_LAB_ROOT=temp.name,
                         IMAGE_LAB_AUTH_DB=str(Path(temp.name) / "web.sqlite"))
        env.start()
        self.addCleanup(env.stop)

    def test_seed_and_restart(self):
        initialize_demo(1, 2)
        with closing(connect()) as db:
            rows = db.execute("SELECT * FROM users ORDER BY name").fetchall()
        self.assertEqual([(r["name"], r["role"]) for r in rows],
                         [("manager1", "admin"), ("user1", "user"), ("user2", "user")])
        self.assertTrue(all(check_password_hash(row["password"], "123456") for row in rows))
        account("manager1", "changed", "admin")
        initialize_demo(1, 2)
        with closing(connect()) as db:
            saved = db.execute("SELECT password FROM users WHERE name='manager1'").fetchone()[0]
        self.assertTrue(check_password_hash(saved, "changed"))
        self.assertEqual(create_app().test_client().get("/api/setup").json,
                         {"pending": False, "demo": {"managers": 1, "users": 2}})

    def test_normal_first_use_stays_private(self):
        app = create_app()
        with self.assertRaises(ValueError):
            initialize_demo(2, 4)
        self.assertEqual(app.test_client().get("/api/setup").json, {"pending": True})
