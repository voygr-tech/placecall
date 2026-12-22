---
name: add-placecall-to-your-app
description: "Add PlaceCall phone calls to your own app: write a client for the PlaceCall REST API in this repo, with safe retries, result polling and tests that run offline. Use when a developer wants their code to place calls to US businesses and read the outcome."
license: MIT
metadata:
  version: "6.8.0"
  author: voygr-tech
---

# Add PlaceCall to your app

You write a PlaceCall client into the developer's repo. You do not write it from memory: you port a reference client and its tests that ship in this skill's `assets/` folder.

## When to use

Use this skill when the developer's code should place calls and read their outcomes. If the developer only wants one call placed now, use the `place-a-call` skill instead.

## Steps

1. Detect the repo's language and test runner. Match its layout, style and dependencies.
2. Port [assets/placecall_client.py](assets/placecall_client.py) into one module in the repo's language. Keep the same public methods: `place_call`, `get_call`, `wait_for_result`, `list_calls`, `cancel_call` and `usage`. Keep the transport and the sleep function injectable. Use the repo's own HTTP library if it has one.
3. Read the key from `PLACECALL_API_KEY`. Never put it in code, logs, fixtures, exception text or a file you commit. If the repo has no key yet, see "Getting a key" below.
4. Port [assets/test_placecall_client.py](assets/test_placecall_client.py) into the repo's test setup. The tests must pass with no key and no network. Run them and show the result.
5. Run the brief the app builds through the `check_call` tool. It is free and dials nothing. Fix whatever its `questions` show: the brief should answer them.
6. Offer one live call, and place it only if the developer says yes. Say first that a call costs at most 10 credits, or uses one of the account's free calls.

The request fields, response fields and error codes are in [references/api.md](references/api.md). Use only what that file lists.

## Rules the client keeps

- Every `POST /calls` carries an `Idempotency-Key`: a fresh UUID per call, the same value only to retry that same call.
- A `502`, or no answer in time (a timeout, a dropped connection, a gateway timeout): retry with the same key and the same body bytes, a few times, then raise. The call may still have been placed.
- `409 idempotency_in_progress`: wait `detail.retry_after_seconds`, then retry with the same key.
- `409 idempotency_state_unknown`: list recent calls. If one has the same `target_phone` and was created no more than 60 seconds before the first attempt, return its `call_id`. If none, send once more with a new key. The docs say to look for the call in the list and then keep it or retry with a new key. The 60 seconds is the reference client's own window (`RECOVERY_WINDOW_SECONDS`); an app may pick another.
- `429`: wait the `Retry-After` header, else `detail.retry_after_seconds`, else 1 second (a value that is negative, not a number or infinite is not used, and the client waits at most 60 seconds, its own cap), then retry with the same key. `429 daily_call_ceiling_reached` raises at once.
- Every other `4xx` and `503` raises at once. Never retry a `402`, and never retry a number refused with `422`.
- The error object carries `status`, `code`, `message`, `request_id` and `detail`. It never carries the key.
- `wait_for_result` polls `GET /calls/{call_id}` until `result` is not null. A finished `status` with a null `result` means keep polling. Any non-null `result` ends the wait, including a value the client does not know. A `404` raises. A `429` or `5xx` waits and goes on. Past the timeout it raises.
- The price is `outcome_charge_cents`, in credits. Never work it out from `result`, `ended_by`, `line_kind` or `result_reason`.

The reference client does not answer questions the call asks mid-call. A question nobody answers ends up in `unanswered_questions` on the finished call. If the app needs to answer them, tell the developer that this is a separate feature.

## Getting a key

If the developer has no key:

1. Ask for their email address.
2. Show them the links to the VOYGR [API Terms of Service](https://voygr.tech/terms-api/) and [Privacy Policy](https://voygr.tech/privacy-policy/), and say that continuing accepts them.
3. Send `POST /signup` with their `email`, `delivery: "email_key"` and `terms_presented: true`.
4. The key arrives by email. It never passes through you. The developer sets `PLACECALL_API_KEY` themselves.

## At the end

Tell the developer:

- which files you added, and that the tests pass with no key and no network
- how to set `PLACECALL_API_KEY`, without asking for its value
- what `check_call` showed, and whether you placed a live call
- that the client does not answer mid-call questions
