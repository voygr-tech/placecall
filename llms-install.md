# Installing PlaceCall (for AI agents such as Cline)

PlaceCall is a hosted remote MCP server: nothing to clone, build or run
locally. Your agent connects to `https://api.voygr.tech/mcp` over Streamable
HTTP, then places real outbound phone calls to businesses and reads back
the outcome and transcript.

## 1. Get an API key
The user gets a key at <https://api.voygr.tech/checkout>: sign in and press "Get API
key", or use "Get an API key by email".
The user puts it into the config in step 2 themselves: don't request it in chat,
and never invent one. Keep the key out of chat logs and commits.

No browser? Sign the user up by email code instead. `POST /signup` with
`"delivery":"code"` emails them a 6-digit code, and `POST /signup/verify` swaps
the code for the key. The commands in
[AGENTS.md, Sign up by email code](./AGENTS.md#sign-up-by-email-code) save the
key to `~/.codex/placecall.env` without printing it. Copy it from there into
step 2, still without printing it.

## 2. Add the server
Add this entry to `cline_mcp_settings.json`. The user replaces `<PLACECALL_API_KEY>`
with their key in the file, or you copy it in from `~/.codex/placecall.env`:

```json
{
  "mcpServers": {
    "placecall": {
      "type": "streamableHttp",
      "url": "https://api.voygr.tech/mcp",
      "headers": {
        "X-API-Key": "<PLACECALL_API_KEY>"
      },
      "disabled": false,
      "autoApprove": []
    }
  }
}
```

`Authorization: Bearer <PLACECALL_API_KEY>` works in place of `X-API-Key`.
Clients that support MCP OAuth can drop the `headers` block and sign in in a
browser instead.

## 3. Check it
The server exposes six tools: `suggest_places`, `check_call`, `place_call`,
`get_call_result`, `answer_question` and `cancel_call`. `check_call` dials
nothing and is free, so it is a safe test. `suggest_places` places no call but
is billed: 5 credits per answered request. Do not run `place_call` as a test;
every invocation dials a real phone and is billed.

Keep `autoApprove` empty for `place_call`, so the user confirms each call.

## Notes
- Countries it calls: United States, United Kingdom, Canada, Australia, New Zealand,
  Brazil, Mexico, Colombia, Argentina (landlines), Germany, France, Spain,
  Netherlands, Austria, Switzerland (landlines), Belgium, Sweden, Norway, Denmark,
  Ireland, Portugal, Poland, Luxembourg, South Korea, Japan (landlines), Israel (landlines), Indonesia, Singapore, Malaysia, India, Hong Kong, the United Arab Emirates, Kuwait, Bahrain and Qatar
  (current list: <https://api.voygr.tech/docs/placecall/#countries>). A number anywhere
  else is refused before it is dialed, at no charge. Outside the US, each call follows
  that country's rules: PlaceCall refuses sales calls, and in some countries it never
  records the call.
- Calls are recorded where the country allows it; recordings and transcripts are kept for up to 90 days.
- Docs: <https://api.voygr.tech/docs>. Network details: [README, Network access](./README.md#network-access).
