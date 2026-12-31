# PlaceCall REST API: what the client uses

Base URL: `https://api.voygr.tech`. Send `X-API-Key: <key>` on every request.

## Endpoints

| Call | Use |
| --- | --- |
| `POST /calls` | Place a call. Send an `Idempotency-Key` header. |
| `GET /calls/{call_id}` | Read one call, with its transcript. |
| `GET /calls` | List your calls, most recent first. Query: `limit` (1 to 1000). No transcript. |
| `POST /calls/{call_id}/cancel` | Cancel a queued or active call. Answers `{"cancelled": true}` or `{"cancelled": false}`. Never `404`. |
| `GET /v1/usage` | Credits for the key: `available`, `call_credit_hold` (one call's hold) and `free_call_credits_left`. `available // call_credit_hold` is how many calls the credits can fund, including calls still queued: we hold credits for a queued call when we dial it. |
| `POST /signup` | Get a key by email (see below). Needs no key. |

## Request: `POST /calls`

| Field | Meaning |
| --- | --- |
| `target_phone` | E.164 number, such as `+15551234567`. |
| `brief` | The task in plain words. Up to 4000 characters. |
| `language` | `auto` (default) or an ISO 639-1 code. |
| `items` | Optional. Up to 12 things the call must find out, each `{"id", "ask"}`: `id` is 1 to 64 characters of letters, digits, `_`, `.` and `-`, unique in the request; `ask` is 1 to 120 characters. |

Headers: `X-API-Key`, `Content-Type: application/json`, `Idempotency-Key` (1 to 255 printable ASCII characters).

## Response

`202` (queued) has a top-level `call_id` and `status`. `201` has the call under `call.call_id`. Then poll `GET /calls/{call_id}`.

Fields the client reads from a call:

| Field | Meaning |
| --- | --- |
| `call_id`, `status` | `status` is one of `scheduled`, `queued`, `dialing`, `in_progress`, `completed`, `failed`, `cancelled`. |
| `result` | Null while the call runs. Then one of `goal_met`, `goal_partial`, `refused`, `goal_not_met`, `wrong_party`, `not_reached`, `aborted`, `pending`. Treat any non-null value as final. |
| `ended_by` | Why the call stopped. |
| `line_kind` | What was on the line. |
| `result_reason` | The detail behind `result`. |
| `outcome_summary` | A short summary. |
| `outcome_charge_cents` | The settled charge, in credits despite the name. This is the price. |
| `items` | What came of each item, in order. Null until graded. |
| `transcript_full`, `transcript_status` | The transcript, and `live` or `final`. |
| `unanswered_questions` | Questions the call sent that closed without an answer. |

## Errors

The error body has top-level `code`, `message` and `request_id`, and may carry a `detail`. `detail` can be an object, a list (plain validation errors) or a string, as in the `404` example: `"detail": "Call not found"`.

| Status | Code | What to do |
| --- | --- | --- |
| `400` | `idempotency_key_invalid` | Fix the key. Nothing was dialed. |
| `401` | `AUTHENTICATION_ERROR` | Fix the key. |
| `402` | `quota_exceeded`, `FREE_CALLS_USED` | Do not retry in a loop: the account needs credits first. After they are added, send the call again with the same `Idempotency-Key`. |
| `403` | `account_suspended`, `freeform_disabled`, `TIER_NOT_PERMITTED`, `MISSING_ENTITLEMENT` | Stop. Contact support. |
| `404` | `NOT_FOUND` | Unknown call, or not yours. |
| `409` | `idempotency_conflict` | The key was used with a different body. Use a new key. |
| `409` | `idempotency_in_progress` | Wait `detail.retry_after_seconds`, retry with the same key. |
| `409` | `idempotency_state_unknown` | Look in `GET /calls`, then keep that call or send once with a new key. |
| `422` | `missing_target_phone`, `invalid_target_phone`, `missing_brief`, `unsupported_language`, `brief_policy_violation` | Fix the request and use a new key: a `422` is replayed as is for its key. |
| `422` | `emergency_code_blocked`, `service_code_blocked`, `premium_rate_blocked`, `region_not_supported`, `destination_blocked` | Do not retry this number. It stays blocked. |
| `429` | `RATE_LIMIT_ERROR` | Wait `Retry-After`, else `detail.retry_after_seconds`. |
| `429` | `daily_call_ceiling_reached` | Stop. Retry after `detail.resets_at`. |
| `502` | `BACKEND_ERROR` | Retry with the same key and body. The call may exist. |
| `503` | `maintenance` and others | Nothing was dialed. Do not loop: try later with the same key. |

## Removed request fields

A request that sends one of these is refused with `422 field_removed`, and `detail.removed_fields` says what to use instead.

- `intent`: removed from `POST /calls`. Send a `brief`.
- `slots`: removed from `POST /calls`. Send a `brief`.
- `kind` and `skill`: removed from `POST /calls`. Send a `brief`.

## Removed response field

- `outcome_type`: removed from the call. Read `result`.

## `POST /signup`

Body: `email`, `delivery` (`email_key` by default), `terms_presented` (set it to `true` only after you showed the person the API Terms and Privacy Policy), and an optional `name`. With `email_key` the key is emailed and the response never contains it. If the address already has an account, no new key is sent: recover it at `/recover`. A `200` looks the same for every address. A `422` means the address was refused (a disposable or malformed address). A `429` means too many signups from this IP address: try later. A `503` means the email could not be sent.
