---
name: placecall-webhook-receiver
description: "Build a signed webhook endpoint in your app that PlaceCall posts to when a call ends: signature check on the raw body, duplicate deliveries dropped, tests with a known vector. Use when a developer wants to be told about finished calls instead of polling."
license: MIT
metadata:
  version: "6.8.0"
  author: voygr-tech
---

# Build a PlaceCall webhook receiver

You write a webhook endpoint into the developer's repo. You do not write it from memory: you port a reference receiver and its tests that ship in this skill's `assets/` folder.

## When to use

Use this skill when the developer wants their app told when a call ends, instead of polling `GET /calls/{call_id}`. If the app also needs to place calls, use the `add-placecall-to-your-app` skill for that part.

## Steps

1. Detect the repo's web framework and test runner. Match its layout, style and dependencies.
2. Port [assets/placecall_webhook.py](assets/placecall_webhook.py) into a route in that framework. Keep `verify_signature` and `handle_delivery` as they are. The route must read the raw body bytes before any JSON parsing, and pass those bytes on.
3. Read the secret from `PLACECALL_WEBHOOK_SECRET`. Never put it in code, logs, fixtures, exception text or a file you commit.
4. Port [assets/test_placecall_webhook.py](assets/test_placecall_webhook.py) into the repo's test setup, known vector included. The tests must pass with no key and no network. Run them and show the result.
5. Register the endpoint (see "Register the endpoint" below).
6. Offer one real delivery. It needs one call, which costs credits, so place it only if the developer says yes.

The request, the headers, the signature recipe and the body fields are in [references/webhooks.md](references/webhooks.md). Use only what that file lists.

## Register the endpoint

The developer deploys the route first, because the URL must be HTTPS and publicly routable. Then, in this order:

1. Send `GET /users/me`. If `ask_user_webhook_configured` is true, tell the developer that registering replaces that URL and issues a new secret. Go on only with their yes.
2. Send `PUT /users/me/webhook` with the developer's URL and `"events": ["call_completed"]`. Authenticate with `PLACECALL_API_KEY`; if the developer has no key, use the "Getting a key" steps in the `add-placecall-to-your-app` skill.
3. The response shows `secret` once. The developer stores it as `PLACECALL_WEBHOOK_SECRET` themselves. Do not print it, ask for it or write it to the repo.

Example body: `{"url": "https://hooks.example.com/placecall", "events": ["call_completed"]}`

## Rules the receiver keeps

- Verify the raw bytes you received. Never verify a re-serialized body: whitespace and key order change the bytes.
- The HMAC key is the secret string exactly as returned, UTF-8 encoded. Do not base64-decode it. The public docs say: "That differs from the Standard Webhooks whsec_ convention, so a stock Standard Webhooks verifier needs the raw key passed to it, not this string."
- Handle `call_completed` only. Subscribe with `"events": ["call_completed"]`, and answer 200 to any other event without acting on it.
- Deduplicate on `Webhook-Id`. A failed delivery is retried with the same id. Mark an id as handled only after the handler succeeds. The reference keeps ids in memory; in production use a store that survives restarts.
- Limit the body size and read it with a timeout before the signature check, because that input is not yet authenticated. The reference refuses a body over 1 MiB with 413 and gives a stalled read 10 seconds. Both numbers are the reference receiver's own choices, not PlaceCall's.
- The body carries no transcript. Fetch it with `GET /calls/{call_id}`.
- There is no freshness check on `Webhook-Timestamp`: the public docs name no window, so the receiver does not invent one.

## At the end

Tell the developer:

- which files you added, and that the tests pass with no key and no network
- how to set `PLACECALL_WEBHOOK_SECRET`, without asking for its value
- whether you registered the endpoint, and whether you replaced an existing one
- that the dedupe store in the reference is in memory
