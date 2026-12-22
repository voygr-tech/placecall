# PlaceCall webhooks: what the receiver uses

## Register: `PUT /users/me/webhook`

Request body:

| Field | Meaning |
| --- | --- |
| `url` | Required. Your HTTPS endpoint. Plain HTTP is refused. It must be publicly routable: no credentials in the URL, no localhost, and nothing the host resolves to may be a private, link-local or otherwise reserved address. An unusable URL gets `400`, and nothing is stored. |
| `events` | Which webhooks the endpoint receives. Omit it to leave the current subscription unchanged. `[]` receives nothing. An unknown value is refused with `422 unknown_webhook_event`. |
| `regenerate_secret` | Defaults to `true`: a new signing secret is issued and the old one stops working. `false` changes only the URL. A key with no secret yet gets one either way. |

Response (`200`): `url` (the canonical form; the host is lowercased), `events` (the subscription now in force) and `secret`. The `secret` is present only when this request issued one, and it is shown once. No endpoint returns it again. `null` means the existing secret was kept.

Example request body for this skill: `{"url": "https://hooks.example.com/placecall", "events": ["call_completed"]}`

`GET /users/me` reads `ask_user_webhook_url` and `ask_user_webhook_configured`. `DELETE /users/me/webhook` removes the URL and its secret.

## What PlaceCall sends

A `POST` to your URL with a JSON body and three headers:

- `Webhook-Id`: the same value on every retry of one delivery
- `Webhook-Timestamp`
- `Webhook-Signature`: the Standard Webhooks v1 format, `v1,<base64>`. That format allows several space-separated entries in one header, so the reference receiver accepts a delivery when any `v1,` entry matches.

A failed delivery is retried with the same `Webhook-Id`, so deduplicate on it. The public docs name no freshness window for `Webhook-Timestamp`.

## Check the signature

1. Build the signed content: `Webhook-Id`, a dot, `Webhook-Timestamp`, a dot, then the raw body bytes.
2. Compute HMAC-SHA256 over it. The key is the secret string exactly as returned, UTF-8 encoded, with no `whsec_` prefix. Do not base64-decode it first.
3. Base64 the digest and compare it with the part after `v1,`. Use a constant-time comparison.

Sign the bytes you received, never a re-serialization of them: whitespace and key order change the bytes without changing the meaning.

Test vector (the secret is the example from the public docs):

```
secret:            q3Jv8kX0bF5yW2mN7tL1cR9eHs4dZa6pU0iOgVnYxEw
Webhook-Id:        msg_2b8f1c
Webhook-Timestamp: 1766390400
body:              {"event":"call_completed","call_id":"c_abc123","result":"goal_met","charge_cents":10}
Webhook-Signature: v1,1LMRNMt0O/UOsxRX3MnyzVAvBvWpsu5Bvthol7kNQpg=
```

The same message signed with the base64-decoded secret gives `v1,lJgWuyuQwuUD3FrOn0mC5tJkg6BfKqrdlj/3UOyY5tg=`. A correct receiver refuses it.

## The `call_completed` body

Sent once when a call reaches its outcome. The JSON body includes: `event` (`call_completed`), `call_id`, `result`, `ended_by`, `line_kind`, `result_reason`, `client_needed`, `handoff`, `call_again`, `billable`, `charge_cents`, `charge_reason`, `summary`, `items` (the per-item answers, as `GET /calls/{call_id}` serves them), `target_phone`, `started_at`, `ended_at` and `at`.

A call placed under a sub-account also carries `sub_account_id`.

The body carries no transcript or recording. Read them from `GET /calls/{call_id}`.
