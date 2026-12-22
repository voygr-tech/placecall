"""Reference receiver for PlaceCall call_completed webhooks. Standard library only.

Port it to your framework. The one rule: verify the signature on the raw body bytes
before anything parses them.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import http.server
import json
import logging
from typing import Callable, Mapping, MutableSet

MAX_BODY_BYTES = 1024 * 1024  # the reference receiver's own limit; PlaceCall names none


class SignatureError(Exception):
    """The delivery is not signed by the secret."""


def verify_signature(secret: str, headers: Mapping[str, str], raw_body: bytes) -> None:
    """Raise SignatureError unless one v1 signature matches. No freshness window: the docs name none."""
    if not secret or not secret.strip():  # an unset secret would let anyone sign with the empty key
        raise SignatureError("no webhook secret is set")
    lowered = {k.lower(): v for k, v in headers.items()}
    try:
        msg_id, stamp, header = (lowered[n] for n in ("webhook-id", "webhook-timestamp", "webhook-signature"))
    except KeyError as err:
        raise SignatureError("missing header %s" % err) from None
    # The key is the secret string as returned, UTF-8 encoded. Do not base64-decode it.
    signed = msg_id.encode("utf-8") + b"." + stamp.encode("utf-8") + b"." + raw_body
    digest = hmac.new(secret.encode("utf-8"), signed, hashlib.sha256).digest()
    expected = base64.b64encode(digest)
    for entry in header.split():
        version, _, value = entry.partition(",")
        if version == "v1" and hmac.compare_digest(value.encode("utf-8"), expected):
            return
    raise SignatureError("no matching v1 signature")


def handle_delivery(secret: str, headers: Mapping[str, str], raw_body: bytes,
                    seen: MutableSet[str], on_call_completed: Callable[[dict], None]) -> int:
    """Return the HTTP status to send. `seen` holds handled Webhook-Ids (keep it in a durable store)."""
    try:
        verify_signature(secret, headers, raw_body)
    except SignatureError:
        return 401
    webhook_id = {k.lower(): v for k, v in headers.items()}["webhook-id"]
    if webhook_id in seen:
        return 200
    try:
        payload = json.loads(raw_body)
    except ValueError:
        return 400
    if not isinstance(payload, dict):
        return 400
    if payload.get("event") != "call_completed":
        return 200
    try:
        on_call_completed(payload)
    except Exception:
        # The traceback and the Webhook-Id only: no header value and no body.
        logging.getLogger(__name__).exception("on_call_completed failed for Webhook-Id %s", webhook_id)
        return 500  # not marked seen, so the retry with the same Webhook-Id runs the handler again
    seen.add(webhook_id)
    return 200


def make_server(secret: str, on_call_completed: Callable[[dict], None],
                host: str = "127.0.0.1", port: int = 8000) -> http.server.HTTPServer:
    seen: set = set()  # in memory; use a durable store in production

    class Handler(http.server.BaseHTTPRequestHandler):
        timeout = 10  # seconds a socket read may block; the reference receiver's own choice

        def reply(self, status: int, allow: bool = False) -> None:
            self.send_response(status)
            if allow:
                self.send_header("Allow", "POST")
            self.send_header("Content-Length", "0")
            self.end_headers()

        def do_POST(self) -> None:
            try:
                length = max(int(self.headers.get("Content-Length") or 0), 0)
            except ValueError:
                length = 0
            if length > MAX_BODY_BYTES:  # unauthenticated input: refuse before reading it
                self.close_connection = True
                return self.reply(413)
            # a stalled read raises the socket timeout, which BaseHTTPRequestHandler turns into a closed connection
            self.reply(handle_delivery(secret, dict(self.headers.items()), self.rfile.read(length),
                                       seen, on_call_completed))

        def reject(self) -> None:
            self.reply(405, allow=True)

        do_GET = do_HEAD = do_OPTIONS = do_PUT = do_PATCH = do_DELETE = reject

        def log_message(self, format: str, *args) -> None:
            pass  # a request log line would sit next to signed payloads

    return http.server.HTTPServer((host, port), Handler)
