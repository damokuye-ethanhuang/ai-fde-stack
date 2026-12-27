# When the customer's chat surface is Feishu: current state and how to connect

**English** · [简体中文](feishu.zh-CN.md)

"We live in Feishu — can people just ask there?" This page answers three things: what works today, what
has to be added, and what to settle with the customer before quoting it.

## Today: the runtime does not connect to Feishu

| Capability | State |
|---|---|
| A Feishu user @-mentions a bot and gets an answer | **No.** The runtime exposes only the OpenAI-compatible API; nothing receives Feishu events |
| The agent calls Feishu APIs (create a doc, send a message, write a Bitable row) | **Not wired.** `core/feishu.py` has eight wrappers, but they are not in the tool registry, so the model cannot call them; their parameter schemas are empty and path parameters are never filled |
| `FEISHU_APP_ID` / `FEISHU_APP_SECRET` in `.env` | read only by `core/feishu.py`; setting them changes nothing today |

So the honest answer to the customer is: **a Feishu entry point needs a bridge service, which is not in
the current delivery scope** and has to be estimated separately.

## Connecting it: the bridge

The runtime stays as it is. A small service in front of it turns a Feishu message into one
`/v1/chat/completions` call:

```
Feishu bot (event subscription: message received)
    │  HTTP callback
    ▼
bridge service
    │  ① answer 200 immediately, work asynchronously (slow callbacks are redelivered)
    │  ② de-duplicate by event_id
    │  ③ POST /v1/chat/completions
    │       X-Session-Id: <Feishu chat_id>     ← one group or one direct chat = one session
    │       messages: [only this user message]
    │  ④ reply through the Feishu send-message API (for long answers, post "working on it" first, then update)
    ▼
agent runtime (unchanged)
```

Mapping `X-Session-Id` to the Feishu `chat_id` lets the runtime keep multi-turn memory in Postgres; the
bridge itself stays stateless.

## Settle with the customer first

- **Who creates and approves the app**: a custom Feishu app needs the customer admin's review. Request only
  the scopes needed to receive and send messages, and record them in the handover document.
- **Can Feishu reach the callback**: event callbacks must reach the bridge from the internet. If the
  customer network is fully isolated, it takes the long-connection mode or the customer's egress proxy —
  confirm this before estimating.
- **Who may use it in groups**: which groups the bot joins and whether it answers only @-mentions directly
  drive gateway spend.

## When this does not apply

- WeCom, DingTalk or Teams: same pattern, a different bridge; the runtime does not change.
- The customer needs deterministic, auditable actions ("write a row once approved"): call the Feishu
  OpenAPI directly with your own retries; do not let a model decide.

## Aside: Feishu skills on your development machine

Feishu publishes a set of skills on skills.sh for coding agents (Claude Code, Cursor and others). They go on
**your own development machine**, for writing the bridge or demo scripts, and are not part of what the
customer receives:

```bash
npx skills add https://open.feishu.cn     # needs network
npx skills list                           # check what was installed
```

They are instructions for an agent, not a stable SDK: the current list is whatever Feishu publishes; pin a
version and re-test before relying on one.
