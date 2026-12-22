"""A small PlaceCall REST client. Python 3.9+, standard library only.

The API key comes from the PLACECALL_API_KEY environment variable. The client never
prints, logs or stores it, and it never appears in an exception's text.
"""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timedelta, timezone
from typing import Callable, Optional, Tuple

API_BASE = "https://api.voygr.tech"
# method, url, headers, body, timeout -> status, response headers, body.
# A transport raises OSError (TimeoutError included) when no response arrived.
Transport = Callable[[str, str, dict, Optional[bytes], float], Tuple[int, dict, bytes]]
# The reference client's own choices, not API rules.
MAX_WAIT_SECONDS = 60  # the longest pause the client takes because a server asked for it
RECOVERY_WINDOW_SECONDS = 60  # how far back a listed call still counts as the first attempt's call


class PlaceCallError(Exception):
    """An error answer from the API (status > 0) or a transport failure (status 0)."""

    def __init__(self, status: int, code: Optional[str], message: str,
                 request_id: Optional[str] = None, detail: Optional[dict] = None):
        super().__init__("%s %s: %s" % (status, code or "error", message))
        self.status, self.code, self.message = status, code, message
        self.request_id, self.detail = request_id, detail or {}


def urllib_transport(method, url, headers, body, timeout):
    request = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, dict(response.headers), response.read()
    except urllib.error.HTTPError as err:  # an HTTP answer, not a failure to get one
        try:
            return err.code, dict(err.headers), err.read()
        finally:
            err.close()


class PlaceCallClient:
    def __init__(self, api_key: Optional[str] = None, *, base_url: str = API_BASE,
                 timeout: float = 30.0, transport: Optional[Transport] = None,
                 sleep: Callable[[float], None] = time.sleep, max_retries: int = 3):
        self._key = (api_key or os.environ.get("PLACECALL_API_KEY") or "").strip()
        if not self._key:
            raise PlaceCallError(0, "missing_api_key", "Set the PLACECALL_API_KEY environment variable.")
        self._base, self._timeout = base_url.rstrip("/"), timeout
        self._transport = transport or urllib_transport
        self._sleep, self._max_retries = sleep, max_retries

    def _request(self, method, path, body=None, extra=None):
        headers = {"X-API-Key": self._key, "Accept": "application/json"}
        if body is not None:
            headers["Content-Type"] = "application/json"
        headers.update(extra or {})
        status, response_headers, raw = self._transport(method, self._base + path, headers,
                                                        body, self._timeout)
        try:
            data = json.loads(raw) if raw else {}
        except ValueError:
            data = {}
        return status, {k.lower(): v for k, v in response_headers.items()}, data

    def _error(self, status, data):
        data = data if isinstance(data, dict) else {}
        detail = data.get("detail")
        if not isinstance(detail, dict):
            detail = {"errors": detail} if detail else {}
        message = str(data.get("message") or "HTTP %s" % status).replace(self._key, "[redacted]")
        return PlaceCallError(status, data.get("code"), message, data.get("request_id"), detail)

    def _call(self, method, path):
        status, _, data = self._request(method, path)
        if not 200 <= status < 300:
            raise self._error(status, data)
        return data

    @staticmethod
    def _retry_after(headers, err):
        """Seconds to wait: the Retry-After header, else detail.retry_after_seconds, else 1."""
        for value in (headers.get("retry-after"), err.detail.get("retry_after_seconds")):
            try:
                seconds = float(value)
            except (TypeError, ValueError):
                continue
            if 0 <= seconds < float("inf"):  # false for NaN, negatives and inf
                return min(seconds, MAX_WAIT_SECONDS)
        return 1

    def place_call(self, target_phone: str, brief: str, *, language: str = "auto",
                   items: Optional[list] = None, idempotency_key: Optional[str] = None) -> str:
        """Place a call and return its call_id. Retries reuse the same key and body."""
        payload = {"target_phone": target_phone, "brief": brief, "language": language}
        if items is not None:
            payload["items"] = items
        body = json.dumps(payload).encode()
        key = idempotency_key or str(uuid.uuid4())
        first_attempt = datetime.now(timezone.utc)
        retries, swapped_key = 0, False
        while True:
            try:
                status, headers, data = self._request("POST", "/calls", body, {"Idempotency-Key": key})
            except OSError:
                err = PlaceCallError(0, None, "No response arrived. The call may still have been placed.")
                wait = 2 ** retries
            else:
                if status in (201, 202):
                    call_id = data.get("call_id") or (data.get("call") or {}).get("call_id")
                    if call_id:
                        return call_id
                    raise PlaceCallError(status, None, "The answer had no call_id.")
                err, wait = self._error(status, data), None
                if status in (502, 504):  # 502 is the documented case; 504 is a gateway timeout,
                    # handled the same way because the request may have reached the server
                    wait = 2 ** retries
                elif status == 409 and err.code == "idempotency_in_progress":
                    wait = self._retry_after(headers, err)
                elif status == 409 and err.code == "idempotency_state_unknown" and not swapped_key:
                    found = self._find_recent(target_phone, first_attempt)
                    if found:
                        return found
                    key, swapped_key = str(uuid.uuid4()), True  # one more send, with a new key
                    continue
                elif status == 429 and err.code != "daily_call_ceiling_reached":
                    wait = self._retry_after(headers, err)
            if wait is None or retries >= self._max_retries:
                raise err
            retries += 1
            self._sleep(wait)

    def _find_recent(self, target_phone, first_attempt):
        """The call_id of a call to this number created at most RECOVERY_WINDOW_SECONDS before first_attempt."""
        oldest = first_attempt - timedelta(seconds=RECOVERY_WINDOW_SECONDS)
        for call in self.list_calls():
            try:
                created = datetime.fromisoformat(call["created_at"].replace("Z", "+00:00"))
            except (KeyError, AttributeError, ValueError):
                continue
            if created.tzinfo is None:
                created = created.replace(tzinfo=timezone.utc)
            if call.get("target_phone") == target_phone and created >= oldest:
                return call.get("call_id")
        return None

    def get_call(self, call_id: str) -> dict:
        return self._call("GET", "/calls/" + urllib.parse.quote(call_id, safe=""))

    def wait_for_result(self, call_id: str, *, timeout: float = 900.0, interval: float = 5.0) -> dict:
        """Poll until `result` is not null. Any non-null value, known or not, ends the wait."""
        deadline = time.monotonic() + timeout
        path = "/calls/" + urllib.parse.quote(call_id, safe="")
        while True:
            try:
                status, headers, data = self._request("GET", path)
            except OSError:
                wait = interval
            else:
                if 200 <= status < 300:
                    if data.get("result") is not None:
                        return data
                    wait = interval
                elif status == 429:
                    wait = self._retry_after(headers, self._error(status, data))
                elif status >= 500:
                    wait = interval
                else:
                    raise self._error(status, data)
            left = deadline - time.monotonic()
            if left <= 0:
                raise TimeoutError("No result for call %s after %s seconds." % (call_id, timeout))
            self._sleep(min(wait, left))

    def list_calls(self, limit: int = 20) -> list:
        data = self._call("GET", "/calls?limit=%d" % limit)
        return data if isinstance(data, list) else []

    def cancel_call(self, call_id: str) -> bool:
        return bool(self._call("POST", "/calls/%s/cancel" % urllib.parse.quote(call_id, safe="")).get("cancelled"))

    def usage(self) -> dict:
        return self._call("GET", "/v1/usage")
