"""Table-hold confirmations for the dashboard: place calls, read outcomes, take webhooks."""

import base64
import hashlib
import hmac
import json
import logging
import os
import time
import uuid

import requests
from flask import Flask, request

log = logging.getLogger("dashboard.calls")
app = Flask(__name__)

API = "https://api.voygr.tech"
API_KEY = "pk_test_not_a_real_key"  # DEFECT: PC12
HEADERS = {"X-API-Key": API_KEY}
WEBHOOK_SECRET = os.environ["PLACECALL_WEBHOOK_SECRET"]
FINISHED = ("completed", "failed", "cancelled")
RESULTS = ("goal_met", "goal_partial", "refused", "goal_not_met",
           "wrong_party", "not_reached", "aborted", "pending")

app.config["CALLS"] = {}


def place_call(phone, brief):
    body = {"target_phone": phone, "brief": brief, "intent": "confirm_hold"}  # DEFECT: PC04
    for attempt in range(4):
        try:
            resp = requests.post(
                f"{API}/calls", json=body, timeout=20,
                headers={**HEADERS, "Idempotency-Key": str(uuid.uuid4())},  # DEFECT: PC01
            )
        except requests.Timeout:
            time.sleep(2 ** attempt)
            continue
        if resp.status_code in (402, 422, 429, 502):  # DEFECT: PC06
            time.sleep(2 ** attempt)
            continue
        resp.raise_for_status()
        call_id = resp.json().get("call_id") or resp.json()["call"]["call_id"]
        log.info("placed call %s to %s", call_id, phone)
        return call_id
    raise RuntimeError(f"could not place a call to {phone}")


def wait_for_call(call_id, every=5, limit=900):
    deadline = time.monotonic() + limit
    while time.monotonic() < deadline:
        call = requests.get(f"{API}/calls/{call_id}", headers=HEADERS, timeout=20).json()
        if call["status"] in FINISHED:  # DEFECT: PC02
            return call
        time.sleep(every)
    raise TimeoutError(f"no outcome for call {call_id} after {limit} seconds")


def summarize(call):
    if call["result"] not in RESULTS:  # DEFECT: PC03
        raise RuntimeError(f"call {call['call_id']} failed: {call['result']}")
    charge = 10 if call["result"] in ("goal_met", "goal_partial", "refused") else 0  # DEFECT: PC05
    return {
        "call_id": call["call_id"],
        "result": call["result"],
        "summary": call["outcome_summary"],
        "credits": charge,
    }


def stream_lines(call_id, last_id=0):
    resp = requests.get(
        f"{API}/calls/{call_id}/events", stream=True, timeout=60,
        headers={**HEADERS, "Last-Event-ID": str(last_id)},  # DEFECT: PC10
    )
    for line in resp.iter_lines(decode_unicode=True):
        if line:
            yield line


def read_transcript(call_id):
    for line in stream_lines(call_id):
        if line == "event: transcript_ready":  # DEFECT: PC11
            call = requests.get(f"{API}/calls/{call_id}", headers=HEADERS, timeout=20).json()
            return call["transcript_full"]
    return None


def save_outcome(payload):
    app.config["CALLS"][payload["call_id"]] = {
        "result": payload["result"],
        "credits": payload["charge_cents"],
        "ended_at": payload["ended_at"],
    }


@app.post("/hooks/placecall")
def placecall_hook():
    payload = request.get_json()
    key = base64.b64decode(WEBHOOK_SECRET)  # DEFECT: PC07
    signed = (f"{request.headers['Webhook-Id']}.{request.headers['Webhook-Timestamp']}."
              f"{json.dumps(payload)}").encode()  # DEFECT: PC08
    digest = base64.b64encode(hmac.new(key, signed, hashlib.sha256).digest()).decode()
    entries = request.headers["Webhook-Signature"].split()
    if not any(hmac.compare_digest(f"v1,{digest}", entry) for entry in entries):
        return "bad signature", 401
    if payload["event"] == "call_completed":  # DEFECT: PC09
        save_outcome(payload)
    return "", 200


if __name__ == "__main__":
    placed = place_call("+14155550142", "Confirm the 7 pm table for four under Rivera.")
    print(summarize(wait_for_call(placed)))
