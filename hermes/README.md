# PlaceCall for Hermes Agent

PlaceCall phones businesses for you. Give Hermes a number and a task, for example "Use PlaceCall to ask this restaurant what time the kitchen closes tonight". An AI voice agent makes the call, gets through the phone menu or the hold, and Hermes tells you what the business said.

PlaceCall is a paid hosted service by [VOYGR](https://voygr.tech). This package contains the address of its MCP server and one skill. It runs no code on your machine.

## Install

You need Hermes 1.0.0 or newer.

```sh
hermes plugins install placecall
hermes plugins enable placecall
hermes mcp login placecall
```

Skip the second command if you already enabled the plugin when the install asked. The third one opens your browser to sign in or create a PlaceCall account. An account is subject to the [API Terms](https://voygr.tech/terms-api/) and the [Privacy Policy](https://voygr.tech/privacy-policy/). On a machine without a browser, open the printed link elsewhere, sign in, and paste the address you land on back into the terminal. `--flow device` does not work with PlaceCall.

Then start a new Hermes session and ask for a call with PlaceCall by name. The skill does not react to a general request to phone somebody.

## What it costs

| Tool | Credits |
|---|---|
| `place_call` | 10 when the call gets an answer, a refusal or a booking, otherwise 0 |
| `suggest_places` | 5 when it finds places, otherwise 0 |
| `check_call`, `get_call_result`, `answer_question` | 0 |
| `cancel_call` | 0 until 30 seconds after the business answers. Later the call costs its 10 |

New accounts start with free calls. After that, calls use credits you buy: $10 is 1,000 credits, at <https://api.voygr.tech/checkout>.

## Where it calls

Businesses in the US, UK, Canada, Australia and 27 more countries: see the [current list](https://api.voygr.tech/docs/placecall/#countries). PlaceCall refuses any other number before it dials, and you pay nothing. Outside the US it also refuses sales calls.

## What you should know before you install

- Calls reach real people, and they are billed to your PlaceCall account.
- Hermes does not ask again before a call. When you ask for a call with PlaceCall, it goes out, also in a scheduled job.
- Every tool call goes to `api.voygr.tech` over HTTPS: the number, the brief, the language, any names or callback number you put in, and your answers during a call. VOYGR places the call and keeps the result.
- In English a call opens with "Hi, I'm calling on behalf of a client on a transcribed line." In some countries no call is recorded, and the opening always says that an AI assistant is calling and that the call is transcribed. Asked directly, the agent always says that it is an AI assistant.
- Calls are transcribed, and recorded where the country allows it. This package has no switch for that. The API has one: see the [docs](https://api.voygr.tech/docs/placecall/).
- VOYGR keeps recordings and transcripts for up to 90 days, and for 7 days when the call is to Canada.
- Hermes stores your sign-in token and renews it. The package never sees a key or a password.
- The tools come from our server while you use them. They can change without an update of this package and are not covered by the commit the catalog pins.
- The package sends no telemetry. As with any MCP server, ours sees that the client is Hermes and which version.

## Already connected with `hermes mcp add`?

An entry named `placecall` in your `config.yaml` replaces the address and sign-in from this package. Remove it to use the browser sign-in:

```sh
hermes mcp remove placecall
```

## Remove it

```sh
hermes mcp logout placecall
hermes plugins remove placecall
```

Your PlaceCall account stays. For help with it, write to support@voygr.tech.

Security reports: [SECURITY.md](https://github.com/voygr-tech/placecall/blob/main/SECURITY.md). License: MIT.
