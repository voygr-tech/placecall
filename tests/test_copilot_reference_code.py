"""Runs and checks the reference code that ships in copilot/skills/*/assets."""

import ast
import base64
import hashlib
import hmac
import json
import importlib.util
import os
import re
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKILLS = ROOT / "copilot" / "skills"
STDLIB_ONLY = {"__future__", "copy", "json", "os", "threading", "time", "unittest", "urllib",
               "uuid", "datetime", "http", "typing", "placecall_client", "hmac", "hashlib", "base64",
               "collections", "unittest", "placecall_webhook", "socket", "logging"}

SECRET = "q3Jv8kX0bF5yW2mN7tL1cR9eHs4dZa6pU0iOgVnYxEw"
HEADERS = {"Webhook-Id": "msg_2b8f1c", "Webhook-Timestamp": "1766390400",
           "Webhook-Signature": "v1,1LMRNMt0O/UOsxRX3MnyzVAvBvWpsu5Bvthol7kNQpg="}
BODY = b'{"event":"call_completed","call_id":"c_abc123","result":"goal_met","charge_cents":10}'


def decoded_secret_signature():
    """The vector's message signed with the base64-decoded secret: the mistake a receiver must refuse."""
    key = base64.b64decode(SECRET + "=" * (-len(SECRET) % 4))
    message = (HEADERS["Webhook-Id"] + "." + HEADERS["Webhook-Timestamp"] + ".").encode() + BODY
    return "v1," + base64.b64encode(hmac.new(key, message, hashlib.sha256).digest()).decode()


def load_asset(skill, module):
    """Import copilot/skills/<skill>/assets/<module>.py by path."""
    path = SKILLS / skill / "assets" / (module + ".py")
    spec = importlib.util.spec_from_file_location(module, path)
    loaded = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(loaded)
    return loaded


def run_asset_tests(skill):
    """Run a skill's asset tests the way a developer would. Returns (exit code, output)."""
    proc = subprocess.run(
        [sys.executable, "-m", "unittest", "discover", "-s", str(SKILLS / skill / "assets"),
         "-p", "test_*.py"],
        capture_output=True, text=True, timeout=120, cwd=ROOT,
        env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
    return proc.returncode, proc.stdout + proc.stderr


def asset_files():
    return sorted(SKILLS.glob("*/assets/*.py"))


class TestReferenceCode(unittest.TestCase):
    def test_reference_client_tests_pass(self):
        code, out = run_asset_tests("add-placecall-to-your-app")
        self.assertEqual(code, 0, out)
        self.assertGreaterEqual(int(re.search(r"Ran (\d+) tests", out).group(1)), 62)

    def test_reference_webhook_tests_pass(self):
        code, out = run_asset_tests("placecall-webhook-receiver")
        self.assertEqual(code, 0, out)
        self.assertGreaterEqual(int(re.search(r"Ran (\d+) tests", out).group(1)), 24)

    def webhook(self):
        return load_asset("placecall-webhook-receiver", "placecall_webhook")

    def test_webhook_signature_vector(self):
        message = (HEADERS["Webhook-Id"] + "." + HEADERS["Webhook-Timestamp"] + ".").encode() + BODY
        digest = hmac.new(SECRET.encode("utf-8"), message, hashlib.sha256).digest()
        self.assertEqual("v1," + base64.b64encode(digest).decode(), HEADERS["Webhook-Signature"])
        self.assertIsNone(self.webhook().verify_signature(SECRET, HEADERS, BODY))

    def test_webhook_rejects_tampered_body(self):
        mod = self.webhook()
        with self.assertRaises(mod.SignatureError):
            mod.verify_signature(SECRET, HEADERS, BODY + b" ")

    def test_webhook_rejects_decoded_secret(self):
        mod = self.webhook()
        signature = decoded_secret_signature()
        self.assertNotEqual(signature, HEADERS["Webhook-Signature"])
        doc = SKILLS / "placecall-webhook-receiver" / "references" / "webhooks.md"
        self.assertIn("`%s`" % signature, doc.read_text())  # the value the doc tells readers to refuse
        headers = {**HEADERS, "Webhook-Signature": signature}
        with self.assertRaises(mod.SignatureError):
            mod.verify_signature(SECRET, headers, BODY)

    def test_webhook_rejects_reserialized_body(self):
        mod = self.webhook()
        with self.assertRaises(mod.SignatureError):
            mod.verify_signature(SECRET, HEADERS, json.dumps(json.loads(BODY)).encode())

    def test_webhook_dedupes_webhook_id(self):
        mod, calls, seen = self.webhook(), [], set()
        for _ in range(2):
            self.assertEqual(mod.handle_delivery(SECRET, HEADERS, BODY, seen, calls.append), 200)
        self.assertEqual(len(calls), 1)

    def test_load_asset_imports_the_client(self):
        client = load_asset("add-placecall-to-your-app", "placecall_client")
        self.assertEqual(client.API_BASE, "https://api.voygr.tech")
        self.assertTrue(callable(client.PlaceCallClient))

    def test_no_key_in_reference_code(self):
        files = asset_files()
        self.assertTrue(files)
        for path in files:
            text = path.read_text()
            self.assertNotIn("pk_live_", text, path.name)
            for line in text.splitlines():
                if re.search(r"print\(|logging|logger", line, re.I):
                    with self.subTest(file=path.name, line=line):
                        self.assertIsNone(re.search(r"api_key|secret|PLACECALL_", line, re.I))

    def test_reference_code_is_python_39_stdlib_only(self):
        files = asset_files()
        self.assertTrue(files)
        for path in files:
            source = path.read_text()
            tree = ast.parse(source, feature_version=(3, 9))
            self.assertIn("from __future__ import annotations", source, path.name)
            for node in ast.walk(tree):
                names = []
                if isinstance(node, ast.Import):
                    names = [a.name for a in node.names]
                elif isinstance(node, ast.ImportFrom):
                    names = [node.module]
                for name in names:
                    with self.subTest(file=path.name, module=name):
                        self.assertIn(name.split(".")[0], STDLIB_ONLY)


if __name__ == "__main__":
    unittest.main()
