"""Exercise the real Flask rules, native session gate and CLI contract."""
import os
import re
import tempfile
import unittest
from unittest.mock import patch

from command_access import ACCESS, ADMIN, PUBLIC, SESSION
from image_cli import arguments, build_parser
from web import account, create_app, initialize


class CommandAccess(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        env = patch.dict(os.environ, IMAGE_LAB_ROOT=root.name, IMAGE_LAB_AUTH_DB=root.name+"/web.sqlite")
        env.start()
        self.addCleanup(env.stop)
        initialize()
        self.app = create_app()

    def test_contract(self):
        rules = {method+" "+rule.rule[5:] for rule in self.app.url_map.iter_rules()
                 if rule.rule.startswith("/api/") for method in rule.methods - {"HEAD", "OPTIONS"}}
        self.assertEqual(rules, set(ACCESS))
        self.assertEqual(len(ACCESS), sum(map(len, (PUBLIC, SESSION, ADMIN))))
        _, parsers = build_parser()
        for group in (PUBLIC, SESSION, ADMIN):
            for command in group.values():
                self.assertIn(command.split()[0], parsers)
        self.assertEqual(arguments(["pcb", "42", "--started", "901"]).started, 901)
        self.assertEqual(arguments(["jcb", "a"*32]).key, "a"*32)
        self.assertEqual(arguments(["submit", "--library-id", "abc"]).library_id, "abc")
        self.assertEqual(arguments(["submit", "abc.png"]).image.name, "abc.png")
        self.assertTrue(arguments(["login", "test", "--password-stdin"]).password_stdin)

    def test_testing_commands(self):
        for action in ("preview", "run"):
            args = arguments(["test-" + action, "plan.json"])
            self.assertEqual(args.plan.name, "plan.json")
            self.assertEqual(ACCESS[args.method + " " + args.route], "admin")

        for action in ("add", "remove"):
            args = arguments(["test-case-" + action, "matrix-abc"])
            self.assertEqual(args.key, "matrix-abc")
            self.assertEqual(ACCESS[args.method + " " + args.route], "admin")

    def test_permissions(self):
        headers = {"X-Image-Lab": "1"}
        self.app.add_url_rule("/api/unlisted", "unlisted", lambda: "unexpected")
        client = self.app.test_client()
        self.assertEqual(client.get("/api/capabilities").status_code, 401)
        for role in ("user", "admin"):
            account(role, "test-only", role)
            client = self.app.test_client()
            response = client.post("/api/login", json=dict(name=role, password="test-only"), headers=headers)
            self.assertEqual(response.status_code, 200)
            manifest = client.get("/api/capabilities").json
            self.assertEqual(manifest["role"], role)
            allowed = {op["operation"] for op in manifest["operations"]}
            self.assertEqual(allowed, set(ACCESS) if role == "admin" else set(ACCESS)-set(ADMIN))
            self.assertEqual(client.get("/api/unlisted").status_code, 403)
            if role == "user":
                for op in ADMIN:
                    method, path = op.split()
                    with self.subTest(op=op):
                        url = "/api/" + re.sub("<[^>]+>", "1", path)
                        result = client.open(url, method=method, headers=headers)
                        self.assertEqual(result.status_code, 403)
                self.assertEqual(client.head("/api/workers").status_code, 403)
            self.assertEqual(client.post("/api/logout", headers=headers).status_code, 200)
            self.assertEqual(client.get("/api/me").status_code, 401)


if __name__ == "__main__":
    unittest.main()
