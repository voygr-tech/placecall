"""Offline tests for placecall_client. No key, no network, no real sleeping.

Run from this folder: python3 -m unittest discover -p "test_*.py"
"""
from __future__ import annotations

import copy
import json
import os
import threading
import unittest
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest import mock

import placecall_client
from placecall_client import API_BASE, PlaceCallClient, PlaceCallError

KEY = "pk_test_secret"
PHONE = "+15551234567"
CALL_ID = "c_abc123"

# Response bodies copied from the public OpenAPI examples.
QUEUED = {"call_id": CALL_ID, "position": 0, "status": "queued", "credits_reserved": 0,
          "credits_charge_on_success": 10, "call": {"call_id": CALL_ID, "status": "queued"}}
CREATED = {"call": {"call_id": CALL_ID, "customer_id": "cus_xyz", "target_phone": PHONE,
                    "language": "en", "status": "dialing", "outcome_summary": None,
                    "outcome_charge_cents": 0, "created_at": "2026-07-17T12:00:00Z"},
           "credits_reserved": 0, "credits_charge_on_success": 10}
REQ = "req_0123456789abcdef01234567"
BACKEND_ERROR = {"success": False, "error": "backend error", "error_code": "BACKEND_ERROR",
                 "code": "BACKEND_ERROR", "message": "backend error", "request_id": REQ}
FREE_CALLS_USED = {"success": False, "error_code": "FREE_CALLS_USED", "code": "FREE_CALLS_USED",
                   "message": "You've used your free calls.", "request_id": REQ,
                   "detail": {"error_code": "FREE_CALLS_USED",
                              "top_up_url": "https://api.voygr.tech/account"}}
IN_PROGRESS = {"success": False, "code": "idempotency_in_progress", "request_id": REQ,
               "message": "An earlier request with this Idempotency-Key is still running.",
               "detail": {"error": "idempotency_in_progress", "retry_after_seconds": 2}}
STATE_UNKNOWN = {"success": False, "code": "idempotency_state_unknown", "request_id": REQ,
                 "message": "The first request stopped without recording whether the call was placed.",
                 "detail": {"error": "idempotency_state_unknown"}}
REGION = {"success": False, "error_code": "region_not_supported",
          "code": "region_not_supported", "message": "Calls to this destination are not supported.",
          "request_id": REQ,
          "detail": {"error": "region_not_supported", "blocked_code": "PK",
                     "hint": "Do not retry this number."}}
RATE_LIMITED = {"success": False, "error_code": "RATE_LIMIT_ERROR", "code": "RATE_LIMIT_ERROR",
                "message": "rate limit exceeded", "request_id": REQ,
                "detail": {"error": "rate limit exceeded", "retry_after_seconds": 4}}
DAILY_CEILING = {"success": False, "code": "daily_call_ceiling_reached", "message": "...",
                 "request_id": REQ,
                 "detail": {"error": "daily_call_ceiling_reached", "limit": 100, "used": 100,
                            "resets_at": "2026-08-01T00:00:00+00:00"}}
NOT_FOUND = {"success": False, "detail": "Call not found", "error": "Call not found",
             "code": "NOT_FOUND", "message": "Call not found", "request_id": REQ}
RUNNING = {"call_id": CALL_ID, "status": "in_progress", "result": None}


def reply(status, body, **headers):
    return (status, headers, body)


def stamp(seconds_ago):
    when = datetime.now(timezone.utc) - timedelta(seconds=seconds_ago)
    return when.isoformat()


class FakeTransport:
    """Plays a script of replies or exceptions and records every request."""

    def __init__(self, *script):
        self.script = list(script)
        self.requests = []

    def __call__(self, method, url, headers, body, timeout):
        self.requests.append({"method": method, "url": url, "headers": dict(headers),
                              "body": body})
        item = self.script.pop(0)
        if isinstance(item, Exception):
            raise item
        status, headers_, payload = item
        return status, headers_, json.dumps(payload).encode()


class ClientCase(unittest.TestCase):
    def setUp(self):
        self.sleeps = []

    def make(self, *script, **kwargs):
        self.transport = FakeTransport(*script)
        return PlaceCallClient(KEY, transport=self.transport, sleep=self.sleeps.append, **kwargs)

    def key_of(self, index):
        return self.transport.requests[index]["headers"]["Idempotency-Key"]


class TestConstruction(ClientCase):
    def test_missing_key_raises_before_any_request(self):
        transport = FakeTransport()
        with mock.patch.dict(os.environ, {"PLACECALL_API_KEY": ""}):
            with self.assertRaises(PlaceCallError):
                PlaceCallClient(transport=transport)
        with mock.patch.dict(os.environ):
            os.environ.pop("PLACECALL_API_KEY", None)
            with self.assertRaises(PlaceCallError):
                PlaceCallClient(transport=transport)
        self.assertEqual(transport.requests, [])

    def test_key_is_read_from_environment(self):
        transport = FakeTransport(reply(202, QUEUED))
        with mock.patch.dict(os.environ, {"PLACECALL_API_KEY": KEY}):
            client = PlaceCallClient(transport=transport, sleep=self.sleeps.append)
        client.place_call(PHONE, "Ask what time the kitchen closes.")
        self.assertEqual(transport.requests[0]["headers"]["X-API-Key"], KEY)

    def test_key_with_whitespace_is_refused_without_echo(self):
        for bad in ("pk_te st", "pk_te\nst", "pk_te\tst", "pk_te\rst", "pk_te\x00st", "pk_te\x7fst"):
            with self.subTest(key=repr(bad)):
                transport = FakeTransport()
                with self.assertRaises(PlaceCallError) as caught:
                    PlaceCallClient(bad, transport=transport)
                err = caught.exception
                for text in (str(err), repr(err), err.message):
                    self.assertNotIn(bad, text)
                    self.assertNotIn("pk_te", text)
                self.assertEqual(transport.requests, [])


class TestPlaceCall(ClientCase):
    def test_202_returns_top_level_call_id(self):
        client = self.make(reply(202, QUEUED))
        self.assertEqual(client.place_call(PHONE, "Ask what time the kitchen closes."), CALL_ID)
        sent = self.transport.requests[0]
        self.assertEqual(sent["method"], "POST")
        self.assertEqual(sent["url"], API_BASE + "/calls")
        self.assertEqual(sent["headers"]["X-API-Key"], KEY)
        self.assertEqual(sent["headers"]["Content-Type"], "application/json")
        self.assertTrue(sent["headers"]["Idempotency-Key"])

    def test_201_returns_nested_call_id(self):
        client = self.make(reply(201, CREATED))
        self.assertEqual(client.place_call(PHONE, "Ask what time the kitchen closes."), CALL_ID)

    def test_response_without_call_id_raises(self):
        client = self.make(reply(202, {"status": "queued"}))
        with self.assertRaises(PlaceCallError):
            client.place_call(PHONE, "Ask what time the kitchen closes.")

    def test_each_call_gets_a_fresh_idempotency_key(self):
        client = self.make(reply(202, QUEUED), reply(202, QUEUED))
        client.place_call(PHONE, "Ask one.")
        client.place_call(PHONE, "Ask two.")
        self.assertNotEqual(self.key_of(0), self.key_of(1))

    def test_given_idempotency_key_is_sent(self):
        client = self.make(reply(202, QUEUED))
        client.place_call(PHONE, "Ask one.", idempotency_key="order-42")
        self.assertEqual(self.key_of(0), "order-42")

    def test_body_has_only_documented_fields(self):
        client = self.make(reply(202, QUEUED), reply(202, QUEUED))
        items = [{"id": "close", "ask": "What time does the kitchen close?"}]
        client.place_call(PHONE, "Ask about closing time.", language="en", items=items)
        client.place_call(PHONE, "Ask about closing time.")
        first = json.loads(self.transport.requests[0]["body"])
        second = json.loads(self.transport.requests[1]["body"])
        self.assertEqual(first, {"target_phone": PHONE, "brief": "Ask about closing time.",
                                 "language": "en", "items": items})
        self.assertEqual(second, {"target_phone": PHONE, "brief": "Ask about closing time.",
                                  "language": "auto"})

    def test_502_retries_with_same_key_and_body(self):
        client = self.make(reply(502, BACKEND_ERROR), reply(202, QUEUED))
        self.assertEqual(client.place_call(PHONE, "Ask one."), CALL_ID)
        self.assertEqual(len(self.transport.requests), 2)
        self.assertEqual(self.key_of(0), self.key_of(1))
        self.assertEqual(self.transport.requests[0]["body"], self.transport.requests[1]["body"])
        self.assertEqual(len(self.sleeps), 1)

    def test_other_5xx_retries_with_same_key_and_body(self):
        for status in (500, 501, 504, 599):
            with self.subTest(status=status):
                client = self.make(reply(status, BACKEND_ERROR), reply(202, QUEUED))
                self.assertEqual(client.place_call(PHONE, "Ask one."), CALL_ID)
                self.assertEqual(self.key_of(0), self.key_of(1))
                self.assertEqual(self.transport.requests[0]["body"], self.transport.requests[1]["body"])

    def test_504_retries_with_same_key(self):
        client = self.make(reply(504, BACKEND_ERROR), reply(202, QUEUED))
        client.place_call(PHONE, "Ask one.")
        self.assertEqual(self.key_of(0), self.key_of(1))

    def test_timeout_retries_with_same_key_and_body(self):
        client = self.make(TimeoutError("timed out"), reply(202, QUEUED))
        self.assertEqual(client.place_call(PHONE, "Ask one."), CALL_ID)
        self.assertEqual(self.key_of(0), self.key_of(1))
        self.assertEqual(self.transport.requests[0]["body"], self.transport.requests[1]["body"])
        self.assertEqual(len(self.sleeps), 1)

    def test_retries_stop_after_max_retries(self):
        client = self.make(*[reply(502, BACKEND_ERROR)] * 3, max_retries=2)
        with self.assertRaises(PlaceCallError) as caught:
            client.place_call(PHONE, "Ask one.")
        self.assertEqual(caught.exception.status, 502)
        self.assertEqual(len(self.transport.requests), 3)
        self.assertEqual(len(self.sleeps), 2)

    def test_transport_failures_raise_after_budget(self):
        client = self.make(*[ConnectionResetError("reset")] * 2, max_retries=1)
        with self.assertRaises(PlaceCallError) as caught:
            client.place_call(PHONE, "Ask one.")
        self.assertEqual(caught.exception.status, 0)
        self.assertIn("may still have been placed", caught.exception.message)
        self.assertEqual(len(self.transport.requests), 2)

    def test_in_progress_waits_then_retries_same_key(self):
        client = self.make(reply(409, IN_PROGRESS), reply(202, QUEUED))
        self.assertEqual(client.place_call(PHONE, "Ask one."), CALL_ID)
        self.assertEqual(self.sleeps, [2])
        self.assertEqual(self.key_of(0), self.key_of(1))
        self.assertEqual(self.transport.requests[0]["body"], self.transport.requests[1]["body"])

    def test_state_unknown_returns_the_listed_call(self):
        listed = [{"call_id": "c_other", "target_phone": "+15559990000", "created_at": stamp(5)},
                  {"call_id": "c_old", "target_phone": PHONE, "created_at": stamp(5)}]
        client = self.make(reply(409, STATE_UNKNOWN), reply(200, listed))
        self.assertEqual(client.place_call(PHONE, "Ask one."), "c_old")
        self.assertEqual(len(self.transport.requests), 2)
        self.assertEqual(self.transport.requests[1]["method"], "GET")

    def test_state_unknown_with_no_listed_call_uses_a_new_key(self):
        listed = [{"call_id": "c_other", "target_phone": "+15559990000", "created_at": stamp(5)},
                  {"call_id": "c_stale", "target_phone": PHONE, "created_at": stamp(300)}]
        client = self.make(reply(409, STATE_UNKNOWN), reply(200, listed), reply(202, QUEUED))
        self.assertEqual(client.place_call(PHONE, "Ask one."), CALL_ID)
        self.assertEqual(len(self.transport.requests), 3)
        self.assertNotEqual(self.key_of(0), self.key_of(2))
        self.assertEqual(self.transport.requests[0]["body"], self.transport.requests[2]["body"])

    def test_state_unknown_lookup_asks_for_the_longest_list(self):
        client = self.make(reply(409, STATE_UNKNOWN), reply(200, []), reply(202, QUEUED))
        client.place_call(PHONE, "Ask one.")
        self.assertEqual(self.transport.requests[1]["url"], API_BASE + "/calls?limit=1000")

    def test_state_unknown_full_list_inside_the_window_raises_the_409(self):
        # 1000 newer calls fill the list, so the first attempt's call may sit just past its end
        listed = [{"call_id": "c_%d" % n, "target_phone": "+15559990000", "created_at": stamp(1)}
                  for n in range(1000)]
        client = self.make(reply(409, STATE_UNKNOWN), reply(200, listed), reply(202, QUEUED))
        with self.assertRaises(PlaceCallError) as caught:
            client.place_call(PHONE, "Ask one.")
        self.assertEqual((caught.exception.status, caught.exception.code), (409, "idempotency_state_unknown"))
        self.assertEqual([r["method"] for r in self.transport.requests], ["POST", "GET"])
        self.assertEqual(caught.exception.idempotency_key, self.key_of(0))

    def test_state_unknown_full_list_with_unreadable_times_raises_the_409(self):
        listed = [{"call_id": "c_%d" % n, "target_phone": "+15559990000", "created_at": None}
                  for n in range(1000)]
        client = self.make(reply(409, STATE_UNKNOWN), reply(200, listed), reply(202, QUEUED))
        with self.assertRaises(PlaceCallError) as caught:
            client.place_call(PHONE, "Ask one.")
        self.assertEqual(caught.exception.code, "idempotency_state_unknown")
        self.assertEqual([r["method"] for r in self.transport.requests], ["POST", "GET"])

    def test_state_unknown_full_list_reaching_past_the_window_uses_a_new_key(self):
        listed = [{"call_id": "c_%d" % n, "target_phone": "+15559990000", "created_at": stamp(1)}
                  for n in range(999)]
        listed.append({"call_id": "c_stale", "target_phone": PHONE, "created_at": stamp(300)})
        client = self.make(reply(409, STATE_UNKNOWN), reply(200, listed), reply(202, QUEUED))
        self.assertEqual(client.place_call(PHONE, "Ask one."), CALL_ID)
        self.assertNotEqual(self.key_of(0), self.key_of(2))

    def test_state_unknown_full_list_still_returns_a_listed_call(self):
        listed = [{"call_id": "c_%d" % n, "target_phone": "+15559990000", "created_at": stamp(1)}
                  for n in range(999)]
        listed.append({"call_id": "c_old", "target_phone": PHONE, "created_at": stamp(5)})
        client = self.make(reply(409, STATE_UNKNOWN), reply(200, listed))
        self.assertEqual(client.place_call(PHONE, "Ask one."), "c_old")

    def test_state_unknown_matches_created_at_with_z_suffix(self):
        when = (datetime.now(timezone.utc) - timedelta(seconds=5)).strftime("%Y-%m-%dT%H:%M:%SZ")
        listed = [{"call_id": "c_bad", "target_phone": PHONE, "created_at": "not a time"},
                  {"call_id": "c_num", "target_phone": PHONE, "created_at": 12345},
                  {"call_id": "c_none", "target_phone": PHONE, "created_at": None},
                  "not an object",
                  {"call_id": "c_z", "target_phone": PHONE, "created_at": when}]
        client = self.make(reply(409, STATE_UNKNOWN), reply(200, listed))
        self.assertEqual(client.place_call(PHONE, "Ask one."), "c_z")
        self.assertEqual(len(self.transport.requests), 2)

    def test_state_unknown_with_caller_key_never_sends_a_new_key(self):
        listed = [{"call_id": "c_stale", "target_phone": PHONE, "created_at": stamp(600)}]
        client = self.make(reply(409, STATE_UNKNOWN), reply(200, listed))
        with self.assertRaises(PlaceCallError) as caught:
            client.place_call(PHONE, "Ask one.", idempotency_key="order-42")
        self.assertEqual((caught.exception.status, caught.exception.code), (409, "idempotency_state_unknown"))
        self.assertEqual(caught.exception.idempotency_key, "order-42")
        self.assertEqual([r["method"] for r in self.transport.requests], ["POST", "GET"])

    def test_state_unknown_with_caller_key_returns_the_listed_call(self):
        listed = [{"call_id": "c_old", "target_phone": PHONE, "created_at": stamp(5)}]
        client = self.make(reply(409, STATE_UNKNOWN), reply(200, listed))
        self.assertEqual(client.place_call(PHONE, "Ask one.", idempotency_key="order-42"), "c_old")
        self.assertEqual([r["method"] for r in self.transport.requests], ["POST", "GET"])

    def test_state_unknown_lookup_failure_raises_the_409(self):
        failures = (reply(429, RATE_LIMITED), reply(502, BACKEND_ERROR), TimeoutError("timed out"),
                    reply(200, {"not": "a list"}))
        for failure in failures:
            with self.subTest(failure=repr(failure)[:40]):
                client = self.make(reply(409, STATE_UNKNOWN), failure)
                with self.assertRaises(PlaceCallError) as caught:
                    client.place_call(PHONE, "Ask one.")
                self.assertEqual((caught.exception.status, caught.exception.code),
                                 (409, "idempotency_state_unknown"))
                self.assertEqual(len(self.transport.requests), 2)

    def test_place_call_errors_carry_the_idempotency_key(self):
        client = self.make(reply(422, REGION))
        with self.assertRaises(PlaceCallError) as caught:
            client.place_call(PHONE, "Ask one.", idempotency_key="order-42")
        self.assertEqual(caught.exception.idempotency_key, "order-42")
        client = self.make(*[TimeoutError("timed out")] * 2, max_retries=1)
        with self.assertRaises(PlaceCallError) as caught:
            client.place_call(PHONE, "Ask one.")
        self.assertEqual(caught.exception.status, 0)
        self.assertEqual(caught.exception.idempotency_key, self.key_of(0))
        self.assertTrue(self.key_of(0))
        client = self.make(reply(202, {"status": "queued"}))
        with self.assertRaises(PlaceCallError) as caught:
            client.place_call(PHONE, "Ask one.", idempotency_key="order-43")
        self.assertEqual(caught.exception.idempotency_key, "order-43")

    def test_errors_from_other_calls_have_no_idempotency_key(self):
        client = self.make(reply(404, NOT_FOUND))
        with self.assertRaises(PlaceCallError) as caught:
            client.get_call(CALL_ID)
        self.assertIsNone(caught.exception.idempotency_key)

    def test_non_object_2xx_body_is_an_error(self):
        for body in ([], [1], "text", 7, {"call_id": None, "call": "c_abc123"}):
            with self.subTest(body=body):
                client = self.make(reply(202, body))
                with self.assertRaises(PlaceCallError):
                    client.place_call(PHONE, "Ask one.")
        for method, args in (("get_call", (CALL_ID,)), ("cancel_call", (CALL_ID,)), ("usage", ())):
            with self.subTest(method=method):
                client = self.make(reply(200, [1, 2]))
                with self.assertRaises(PlaceCallError):
                    getattr(client, method)(*args)

    def test_state_unknown_twice_raises(self):
        client = self.make(reply(409, STATE_UNKNOWN), reply(200, []), reply(409, STATE_UNKNOWN))
        with self.assertRaises(PlaceCallError) as caught:
            client.place_call(PHONE, "Ask one.")
        self.assertEqual(caught.exception.code, "idempotency_state_unknown")

    def test_402_is_not_retried(self):
        client = self.make(reply(402, FREE_CALLS_USED))
        with self.assertRaises(PlaceCallError) as caught:
            client.place_call(PHONE, "Ask one.")
        self.assertEqual(caught.exception.status, 402)
        self.assertEqual(caught.exception.code, "FREE_CALLS_USED")
        self.assertEqual(len(self.transport.requests), 1)
        self.assertEqual(self.sleeps, [])

    def test_blocked_number_is_not_retried(self):
        client = self.make(reply(422, REGION))
        with self.assertRaises(PlaceCallError) as caught:
            client.place_call("+442079460958", "Ask one.")
        self.assertEqual(caught.exception.code, "region_not_supported")
        self.assertEqual(len(self.transport.requests), 1)

    def test_503_is_not_retried(self):
        body = {"success": False, "code": "maintenance", "message": "...", "request_id": REQ,
                "detail": {"error": "maintenance", "resume_at": "2026-07-17T13:00:00Z"}}
        client = self.make(reply(503, body))
        with self.assertRaises(PlaceCallError) as caught:
            client.place_call(PHONE, "Ask one.")
        self.assertEqual(caught.exception.status, 503)
        self.assertEqual(len(self.transport.requests), 1)

    def test_429_waits_for_retry_after_header(self):
        client = self.make(reply(429, RATE_LIMITED, **{"Retry-After": "3"}), reply(202, QUEUED))
        client.place_call(PHONE, "Ask one.")
        self.assertEqual(self.sleeps, [3])
        self.assertEqual(self.key_of(0), self.key_of(1))
        self.assertEqual(self.transport.requests[0]["body"], self.transport.requests[1]["body"])

    def test_429_retry_after_header_any_case(self):
        client = self.make(reply(429, RATE_LIMITED, **{"retry-after": "7"}), reply(202, QUEUED))
        client.place_call(PHONE, "Ask one.")
        self.assertEqual(self.sleeps, [7])

    def test_429_falls_back_to_retry_after_seconds(self):
        client = self.make(reply(429, RATE_LIMITED), reply(202, QUEUED))
        client.place_call(PHONE, "Ask one.")
        self.assertEqual(self.sleeps, [4])

    def test_429_non_numeric_retry_after_falls_back(self):
        date = "Wed, 21 Oct 2026 07:28:00 GMT"
        client = self.make(reply(429, RATE_LIMITED, **{"Retry-After": date}), reply(202, QUEUED))
        client.place_call(PHONE, "Ask one.")
        self.assertEqual(self.sleeps, [4])

    def test_429_negative_retry_after_falls_back(self):
        client = self.make(reply(429, RATE_LIMITED, **{"Retry-After": "-1"}), reply(202, QUEUED))
        client.place_call(PHONE, "Ask one.")
        self.assertEqual(self.sleeps, [4])

    def test_429_nan_and_inf_retry_after_fall_back(self):
        for bad in ("nan", "inf", "-inf"):
            self.sleeps.clear()
            client = self.make(reply(429, RATE_LIMITED, **{"Retry-After": bad}), reply(202, QUEUED))
            client.place_call(PHONE, "Ask one.")
            self.assertEqual(self.sleeps, [4], bad)

    def test_429_retry_after_is_capped(self):
        client = self.make(reply(429, RATE_LIMITED, **{"Retry-After": "3600"}), reply(202, QUEUED))
        client.place_call(PHONE, "Ask one.")
        self.assertEqual(self.sleeps, [60])

    def test_429_retries_stop_after_max_retries(self):
        client = self.make(*[reply(429, RATE_LIMITED)] * 2, max_retries=1)
        with self.assertRaises(PlaceCallError) as caught:
            client.place_call(PHONE, "Ask one.")
        self.assertEqual(caught.exception.status, 429)
        self.assertEqual(len(self.transport.requests), 2)

    def test_daily_ceiling_is_not_retried(self):
        client = self.make(reply(429, DAILY_CEILING))
        with self.assertRaises(PlaceCallError) as caught:
            client.place_call(PHONE, "Ask one.")
        self.assertEqual(caught.exception.code, "daily_call_ceiling_reached")
        self.assertEqual(len(self.transport.requests), 1)
        self.assertEqual(self.sleeps, [])

    def test_error_carries_code_message_request_id(self):
        client = self.make(reply(422, REGION))
        with self.assertRaises(PlaceCallError) as caught:
            client.place_call(PHONE, "Ask one.")
        err = caught.exception
        self.assertEqual(err.status, 422)
        self.assertEqual(err.code, "region_not_supported")
        self.assertEqual(err.message, "Calls to this destination are not supported.")
        self.assertEqual(err.request_id, REQ)
        self.assertEqual(err.detail["blocked_code"], "PK")

    def test_error_with_non_dict_detail_still_raises_cleanly(self):
        body = {"success": False, "code": "VALIDATION_ERROR", "message": "request validation failed",
                "detail": [{"type": "string_type", "loc": ["body", "brief"]}]}
        client = self.make(reply(422, body))
        with self.assertRaises(PlaceCallError) as caught:
            client.place_call(PHONE, "Ask one.")
        self.assertIsInstance(caught.exception.detail, dict)

    def test_error_text_has_no_key(self):
        body = copy.deepcopy(REGION)
        body["message"] = "bad key " + KEY
        client = self.make(reply(422, body))
        with self.assertRaises(PlaceCallError) as caught:
            client.place_call(PHONE, "Ask one.")
        for text in (str(caught.exception), repr(caught.exception), caught.exception.message):
            self.assertNotIn(KEY, text)


class FakeClock:
    """A monotonic clock that only the fake sleep advances."""

    def __init__(self):
        self.now = 1000.0
        self.sleeps = []

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds


class TestWaitForResult(ClientCase):
    def setUp(self):
        super().setUp()
        self.clock = FakeClock()
        patcher = mock.patch.object(placecall_client.time, "monotonic", self.clock.monotonic)
        patcher.start()
        self.addCleanup(patcher.stop)

    def make(self, *script, **kwargs):
        self.transport = FakeTransport(*script)
        return PlaceCallClient(KEY, transport=self.transport, sleep=self.clock.sleep, **kwargs)

    def test_wait_polls_past_terminal_status_until_result(self):
        done = {"call_id": CALL_ID, "status": "completed", "result": "goal_met"}
        client = self.make(reply(200, RUNNING),
                           reply(200, {"call_id": CALL_ID, "status": "completed", "result": None}),
                           reply(200, done))
        self.assertEqual(client.wait_for_result(CALL_ID, interval=5), done)
        self.assertEqual(self.clock.sleeps, [5, 5])
        self.assertTrue(self.transport.requests[0]["url"].endswith("/calls/" + CALL_ID))

    def test_unknown_result_is_final(self):
        body = {"call_id": CALL_ID, "status": "completed", "result": "a_value_added_later"}
        client = self.make(reply(200, body))
        self.assertEqual(client.wait_for_result(CALL_ID), body)
        self.assertEqual(self.clock.sleeps, [])

    def test_wait_times_out(self):
        client = self.make(*[reply(200, RUNNING)] * 20)
        with self.assertRaises(TimeoutError) as caught:
            client.wait_for_result(CALL_ID, timeout=12, interval=5)
        self.assertIn(CALL_ID, str(caught.exception))
        self.assertIn("may still be running", str(caught.exception))
        self.assertIn("may still be charged", str(caught.exception))
        self.assertEqual(self.clock.sleeps, [5, 5, 2])

    def test_wait_never_sleeps_past_the_deadline(self):
        client = self.make(*[reply(429, RATE_LIMITED, **{"Retry-After": "3600"})] * 20)
        with self.assertRaises(TimeoutError):
            client.wait_for_result(CALL_ID, timeout=12, interval=5)
        self.assertLessEqual(sum(self.clock.sleeps), 12)

    def test_slow_requests_count_against_the_timeout(self):
        def slow(*args):
            self.clock.now += 40
            return 200, {}, json.dumps(RUNNING).encode()
        client = PlaceCallClient(KEY, transport=slow, sleep=self.clock.sleep)
        with self.assertRaises(TimeoutError):
            client.wait_for_result(CALL_ID, timeout=60, interval=5)
        self.assertLessEqual(len(self.clock.sleeps), 2)

    def test_wait_never_polls_faster_than_interval(self):
        done = {"call_id": CALL_ID, "status": "completed", "result": "goal_met"}
        client = self.make(*[reply(429, RATE_LIMITED, **{"Retry-After": "0"})] * 3, reply(200, done))
        self.assertEqual(client.wait_for_result(CALL_ID, interval=5), done)
        self.assertEqual(self.clock.sleeps, [5, 5, 5])

    def test_wait_non_object_body_is_an_error(self):
        client = self.make(reply(200, [RUNNING]))
        with self.assertRaises(PlaceCallError):
            client.wait_for_result(CALL_ID)

    def test_wait_survives_429_and_5xx(self):
        done = {"call_id": CALL_ID, "status": "completed", "result": "goal_met"}
        client = self.make(reply(429, RATE_LIMITED), reply(502, BACKEND_ERROR),
                           TimeoutError("timed out"), reply(200, done))
        self.assertEqual(client.wait_for_result(CALL_ID, interval=2), done)
        self.assertEqual(self.clock.sleeps, [4, 2, 2])

    def test_wait_survives_transport_error(self):
        done = {"call_id": CALL_ID, "status": "completed", "result": "goal_met"}
        client = self.make(ConnectionResetError("reset"), OSError("down"), reply(200, done))
        self.assertEqual(client.wait_for_result(CALL_ID, interval=5), done)
        self.assertEqual(self.clock.sleeps, [5, 5])

    def test_wait_times_out_when_every_poll_fails(self):
        client = self.make(*[OSError("down")] * 20)
        with self.assertRaises(TimeoutError):
            client.wait_for_result(CALL_ID, timeout=12, interval=5)
        self.assertEqual(self.clock.sleeps, [5, 5, 2])

    def test_wait_404_raises(self):
        client = self.make(reply(404, NOT_FOUND))
        with self.assertRaises(PlaceCallError) as caught:
            client.wait_for_result(CALL_ID)
        self.assertEqual(caught.exception.status, 404)
        self.assertEqual(len(self.transport.requests), 1)
        self.assertEqual(self.clock.sleeps, [])


class TestOtherCalls(ClientCase):
    def test_get_call_returns_body(self):
        client = self.make(reply(200, RUNNING))
        self.assertEqual(client.get_call(CALL_ID), RUNNING)
        self.assertEqual(self.transport.requests[0]["method"], "GET")
        self.assertEqual(self.transport.requests[0]["url"], API_BASE + "/calls/" + CALL_ID)

    def test_get_call_404_raises(self):
        client = self.make(reply(404, NOT_FOUND))
        with self.assertRaises(PlaceCallError):
            client.get_call("c_missing")

    def test_list_calls_sends_limit(self):
        client = self.make(reply(200, [RUNNING]))
        self.assertEqual(client.list_calls(limit=5), [RUNNING])
        self.assertEqual(self.transport.requests[0]["url"], API_BASE + "/calls?limit=5")

    def test_list_calls_non_list_body_is_an_error(self):
        for body in ({"calls": []}, {}, "text"):
            with self.subTest(body=body):
                client = self.make(reply(200, body))
                with self.assertRaises(PlaceCallError):
                    client.list_calls()

    def test_cancel_returns_flag(self):
        client = self.make(reply(200, {"cancelled": True}), reply(200, {"cancelled": False}))
        self.assertIs(client.cancel_call(CALL_ID), True)
        self.assertIs(client.cancel_call(CALL_ID), False)
        sent = self.transport.requests[0]
        self.assertEqual(sent["method"], "POST")
        self.assertEqual(sent["url"], API_BASE + "/calls/" + CALL_ID + "/cancel")

    def test_usage_returns_body(self):
        quota = {"available": 40, "call_credit_hold": 10, "free_call_credits_left": 2}
        client = self.make(reply(200, quota))
        self.assertEqual(client.usage(), quota)
        self.assertEqual(self.transport.requests[0]["url"], API_BASE + "/v1/usage")

    def test_401_raises(self):
        client = self.make(reply(401, {"code": "AUTHENTICATION_ERROR", "message": "bad key"}))
        with self.assertRaises(PlaceCallError) as caught:
            client.usage()
        self.assertEqual(caught.exception.status, 401)


class _Handler(BaseHTTPRequestHandler):
    def _answer(self, status, payload):
        data = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("X-Test", "yes")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        self._answer(200, {"ok": True})

    def do_POST(self):
        size = int(self.headers.get("Content-Length") or 0)
        self._answer(404, {"code": "NOT_FOUND", "echo": self.rfile.read(size).decode(),
                           "key": self.headers.get("X-API-Key")})

    def log_message(self, *args):
        pass


class _TruncatingHandler(_Handler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", "100")
        self.end_headers()
        self.wfile.write(b'{"call_id": "c_')
        self.close_connection = True


class TestDefaultTransport(unittest.TestCase):
    def test_default_transport_round_trip(self):
        server = HTTPServer(("127.0.0.1", 0), _Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        base = "http://127.0.0.1:%d" % server.server_address[1]
        with mock.patch.dict(os.environ, {"no_proxy": "127.0.0.1", "NO_PROXY": "127.0.0.1"}):
            status, headers, body = placecall_client.urllib_transport("GET", base + "/a", {}, None, 5)
            self.assertEqual((status, json.loads(body)), (200, {"ok": True}))
            self.assertEqual(headers["X-Test"], "yes")
            status, _, body = placecall_client.urllib_transport(
                "POST", base + "/b", {"X-API-Key": KEY}, b'{"a": 1}', 5)
            self.assertEqual(status, 404)
            self.assertEqual(json.loads(body)["echo"], '{"a": 1}')
            self.assertEqual(json.loads(body)["key"], KEY)

    def test_default_transport_truncated_response_is_an_oserror(self):
        server = HTTPServer(("127.0.0.1", 0), _TruncatingHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        base = "http://127.0.0.1:%d" % server.server_address[1]
        with mock.patch.dict(os.environ, {"no_proxy": "127.0.0.1", "NO_PROXY": "127.0.0.1"}):
            with self.assertRaises(OSError):
                placecall_client.urllib_transport("GET", base + "/a", {}, None, 5)

    def test_connection_failure_is_an_oserror(self):
        server = HTTPServer(("127.0.0.1", 0), _Handler)
        port = server.server_address[1]
        server.server_close()
        with mock.patch.dict(os.environ, {"no_proxy": "127.0.0.1", "NO_PROXY": "127.0.0.1"}):
            with self.assertRaises(OSError):
                placecall_client.urllib_transport("GET", "http://127.0.0.1:%d/" % port, {}, None, 2)


if __name__ == "__main__":
    unittest.main()
