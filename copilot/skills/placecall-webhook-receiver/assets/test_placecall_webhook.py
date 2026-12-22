"""Offline tests for placecall_webhook. No key, no network beyond 127.0.0.1.

Run from this folder: python3 -m unittest discover -p "test_*.py"
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import http.client
import json
import os
import socket
import threading
import unittest
import urllib.error
import urllib.request
from unittest import mock

from placecall_webhook import MAX_BODY_BYTES, SignatureError, handle_delivery, make_server, verify_signature

SECRET = "q3Jv8kX0bF5yW2mN7tL1cR9eHs4dZa6pU0iOgVnYxEw"
HEADERS = {"Webhook-Id": "msg_2b8f1c", "Webhook-Timestamp": "1766390400",
           "Webhook-Signature": "v1,1LMRNMt0O/UOsxRX3MnyzVAvBvWpsu5Bvthol7kNQpg="}
BODY = b'{"event":"call_completed","call_id":"c_abc123","result":"goal_met","charge_cents":10}'


class Recorder:
    def __init__(self, error=None):
        self.calls = []
        self.error = error

    def __call__(self, payload):
        if self.error:
            raise self.error
        self.calls.append(payload)


class TestVerifySignature(unittest.TestCase):
    def test_known_vector_passes(self):
        self.assertIsNone(verify_signature(SECRET, HEADERS, BODY))

    def test_tampered_body_fails(self):
        with self.assertRaises(SignatureError):
            verify_signature(SECRET, HEADERS, BODY + b" ")

    def test_wrong_secret_fails(self):
        with self.assertRaises(SignatureError):
            verify_signature(SECRET + "x", HEADERS, BODY)

    def test_decoded_secret_signature_fails(self):
        decoded_key = base64.b64decode(SECRET + "=" * (-len(SECRET) % 4))
        signature = sign(BODY, key=decoded_key)
        self.assertNotEqual(signature, HEADERS["Webhook-Signature"])
        headers = {**HEADERS, "Webhook-Signature": signature}
        with self.assertRaises(SignatureError):
            verify_signature(SECRET, headers, BODY)

    def test_reserialized_body_fails(self):
        again = json.dumps(json.loads(BODY)).encode()
        self.assertNotEqual(again, BODY)
        with self.assertRaises(SignatureError):
            verify_signature(SECRET, HEADERS, again)

    def test_missing_header_fails(self):
        for name in HEADERS:
            with self.subTest(missing=name):
                headers = {k: v for k, v in HEADERS.items() if k != name}
                with self.assertRaises(SignatureError):
                    verify_signature(SECRET, headers, BODY)

    def test_header_names_are_case_insensitive(self):
        headers = {k.lower(): v for k, v in HEADERS.items()}
        self.assertIsNone(verify_signature(SECRET, headers, BODY))
        headers = {k.upper(): v for k, v in HEADERS.items()}
        self.assertIsNone(verify_signature(SECRET, headers, BODY))

    def test_one_valid_signature_among_several_passes(self):
        good = HEADERS["Webhook-Signature"]
        headers = {**HEADERS, "Webhook-Signature": "v1,AAAA v2,zzzz " + good + " v1,BBBB"}
        self.assertIsNone(verify_signature(SECRET, headers, BODY))

    def test_other_version_prefix_is_skipped(self):
        headers = {**HEADERS, "Webhook-Signature": "v2," + HEADERS["Webhook-Signature"][3:]}
        with self.assertRaises(SignatureError):
            verify_signature(SECRET, headers, BODY)

    def test_malformed_signature_values_only_fail_the_check(self):
        for value in ("", "v1", "v1,", "v1,not base64!!", "v1,ééé", "garbage"):
            with self.subTest(value=value):
                with self.assertRaises(SignatureError):
                    verify_signature(SECRET, {**HEADERS, "Webhook-Signature": value}, BODY)

    def test_empty_secret_is_refused(self):
        headers = {**HEADERS, "Webhook-Signature": sign(BODY, secret="")}
        with self.assertRaises(SignatureError):
            verify_signature("", headers, BODY)
        self.assertEqual(handle_delivery("", headers, BODY, set(), Recorder()), 401)

    def test_blank_secret_is_refused(self):
        for blank in (" ", "\t", "  \n"):
            with self.subTest(secret=repr(blank)):
                headers = {**HEADERS, "Webhook-Signature": sign(BODY, secret=blank)}
                handler = Recorder()
                with self.assertRaises(SignatureError):
                    verify_signature(blank, headers, BODY)
                self.assertEqual(handle_delivery(blank, headers, BODY, set(), handler), 401)
                self.assertEqual(handler.calls, [])

    def test_old_timestamp_is_not_refused(self):
        # The public docs name no freshness window, so the receiver has none.
        self.assertIsNone(verify_signature(SECRET, HEADERS, BODY))


class TestHandleDelivery(unittest.TestCase):
    def test_good_delivery_calls_handler_once_and_marks_seen(self):
        handler, seen = Recorder(), set()
        self.assertEqual(handle_delivery(SECRET, HEADERS, BODY, seen, handler), 200)
        self.assertEqual(handler.calls, [json.loads(BODY)])
        self.assertEqual(seen, {"msg_2b8f1c"})

    def test_bad_signature_returns_401_and_skips_handler(self):
        handler, seen = Recorder(), set()
        self.assertEqual(handle_delivery(SECRET, HEADERS, BODY + b" ", seen, handler), 401)
        self.assertEqual(handle_delivery(SECRET, {}, BODY, seen, handler), 401)
        self.assertEqual(handler.calls, [])
        self.assertEqual(seen, set())

    def test_duplicate_webhook_id_is_handled_once(self):
        handler, seen = Recorder(), set()
        self.assertEqual(handle_delivery(SECRET, HEADERS, BODY, seen, handler), 200)
        self.assertEqual(handle_delivery(SECRET, HEADERS, BODY, seen, handler), 200)
        self.assertEqual(len(handler.calls), 1)

    def test_duplicate_with_bad_signature_is_still_401(self):
        handler, seen = Recorder(), {"msg_2b8f1c"}
        self.assertEqual(handle_delivery(SECRET, HEADERS, BODY + b" ", seen, handler), 401)

    def test_failed_handler_is_not_marked_seen(self):
        seen = set()
        with self.assertLogs(level="ERROR"):
            self.assertEqual(handle_delivery(SECRET, HEADERS, BODY, seen, Recorder(error=RuntimeError("x"))), 500)
        self.assertEqual(seen, set())
        handler = Recorder()
        self.assertEqual(handle_delivery(SECRET, HEADERS, BODY, seen, handler), 200)
        self.assertEqual(len(handler.calls), 1)

    def test_handler_error_is_logged_with_the_webhook_id(self):
        with self.assertLogs(level="ERROR") as logs:
            status = handle_delivery(SECRET, HEADERS, BODY, set(), Recorder(error=RuntimeError("database is down")))
        self.assertEqual(status, 500)
        text = "\n".join(logs.output)
        self.assertIn("database is down", text)
        self.assertIn(HEADERS["Webhook-Id"], text)

    def test_handler_error_log_leaves_out_secret_signature_and_body(self):
        with self.assertLogs(level="ERROR") as logs:
            handle_delivery(SECRET, HEADERS, BODY, set(), Recorder(error=RuntimeError("database is down")))
        text = "\n".join(logs.output)
        self.assertNotIn(SECRET, text)
        self.assertNotIn(HEADERS["Webhook-Signature"], text)
        self.assertNotIn("goal_met", text)  # a value that only the body carries

    def test_signed_non_json_body_returns_400(self):
        for body in (b"not json", b"[1, 2]", b'"text"', b"\xff\xfe"):
            with self.subTest(body=body):
                handler, seen = Recorder(), set()
                headers = {**HEADERS, "Webhook-Signature": sign(body)}
                self.assertEqual(handle_delivery(SECRET, headers, body, seen, handler), 400)
                self.assertEqual((handler.calls, seen), ([], set()))

    def test_other_event_is_ignored(self):
        body = b'{"event":"something_else","call_id":"c_abc123"}'
        handler, seen = Recorder(), set()
        headers = {**HEADERS, "Webhook-Signature": sign(body)}
        self.assertEqual(handle_delivery(SECRET, headers, body, seen, handler), 200)
        self.assertEqual((handler.calls, seen), ([], set()))


def sign(body, headers=HEADERS, secret=SECRET, key=None):
    msg = headers["Webhook-Id"].encode() + b"." + headers["Webhook-Timestamp"].encode() + b"." + body
    key = secret.encode() if key is None else key
    return "v1," + base64.b64encode(hmac.new(key, msg, hashlib.sha256).digest()).decode()


class TestServer(unittest.TestCase):
    def start(self, handler):
        server = make_server(SECRET, handler, port=0)
        self.server = server
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return "http://127.0.0.1:%d/" % server.server_address[1]

    def post(self, url, body, headers, method="POST"):
        request = urllib.request.Request(url, data=body, headers=headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=5) as response:
                return response.status, response.headers, response.read()
        except urllib.error.HTTPError as err:
            with err:
                return err.code, err.headers, err.read()

    def test_server_round_trip(self):
        handler = Recorder()
        url = self.start(handler)
        with mock.patch.dict(os.environ, {"no_proxy": "127.0.0.1", "NO_PROXY": "127.0.0.1"}):
            for _ in range(2):
                status, _headers, body = self.post(url, BODY, HEADERS)
                self.assertEqual((status, body), (200, b""))
            self.assertEqual(self.post(url, BODY + b" ", HEADERS)[0], 401)
            self.assertEqual(self.post(url, None, HEADERS)[0], 401)
        self.assertEqual(handler.calls, [json.loads(BODY)])

    def test_server_rejects_other_methods(self):
        handler = Recorder()
        url = self.start(handler)
        with mock.patch.dict(os.environ, {"no_proxy": "127.0.0.1", "NO_PROXY": "127.0.0.1"}):
            for method in ("GET", "HEAD", "PUT", "DELETE"):
                with self.subTest(method=method):
                    status, headers, body = self.post(url, None, HEADERS, method=method)
                    self.assertEqual(status, 405)
                    self.assertEqual(headers["Allow"], "POST")
                    self.assertEqual(headers["Content-Length"], "0")
                    self.assertEqual(body, b"")
        self.assertEqual(handler.calls, [])

    def raw_request(self, lines):
        sock = socket.create_connection(("127.0.0.1", self.server.server_address[1]), timeout=5)
        self.addCleanup(sock.close)
        sock.sendall(("\r\n".join(lines) + "\r\n\r\n").encode())
        return sock

    def test_server_refuses_oversized_body(self):
        handler = Recorder()
        url = self.start(handler)
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_address[1], timeout=5)
        self.addCleanup(conn.close)
        conn.putrequest("POST", "/")
        conn.putheader("Content-Length", str(MAX_BODY_BYTES + 1))
        for name, value in HEADERS.items():
            conn.putheader(name, value)
        conn.endheaders()
        response = conn.getresponse()
        self.assertEqual(response.status, 413)
        self.assertEqual(response.getheader("Content-Length"), "0")
        self.assertEqual(response.read(), b"")
        self.assertEqual(handler.calls, [])
        self.assertEqual(self.post(url, BODY, HEADERS)[0], 200)

    def test_server_times_out_a_stalled_client(self):
        handler = Recorder()
        url = self.start(handler)
        self.assertEqual(self.server.RequestHandlerClass.timeout, 10)  # the shipped default
        self.server.RequestHandlerClass.timeout = 0.2
        with mock.patch.object(self.server, "handle_error") as handle_error:
            sock = self.raw_request(["POST / HTTP/1.1", "Content-Length: 10"])
            self.assertEqual(sock.recv(4096), b"")  # the server gave up and closed the connection
            with mock.patch.dict(os.environ, {"no_proxy": "127.0.0.1", "NO_PROXY": "127.0.0.1"}):
                self.assertEqual(self.post(url, BODY, HEADERS)[0], 200)
        handle_error.assert_not_called()  # a stall is not an unhandled server error
        self.assertEqual(len(handler.calls), 1)  # only the normal delivery reached the handler


if __name__ == "__main__":
    unittest.main()
