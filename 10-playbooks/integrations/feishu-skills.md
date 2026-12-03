# Feishu (Lark) skills integration

**English** · [简体中文](feishu-skills.zh-CN.md) — the Chinese page carries the full skill tables.

Feishu is **one adapter**, not the product. This page covers the fastest way to give a coding agent
(or this runtime) hands on the customer's collaboration suite: 28 official Feishu skills, installed
with one command.

## Install

```bash
# every official Feishu skill, for a coding agent
npx skills add https://open.feishu.cn

# or target a specific agent
npx skills add https://open.feishu.cn --agent claude-code
```

## What you get

| Area | Skills | Typical use on site |
|---|---|---|
| Docs & content | `lark-doc`, `lark-sheets`, `lark-slides`, `lark-base`, `lark-wiki`, `lark-whiteboard`, `lark-note`, `lark-markdown` | generate the weekly report, build a defect tracker in Bitable |
| Communication | `lark-im`, `lark-calendar`, `lark-vc`, `lark-vc-agent`, `lark-mail` | send results, book the review, summarise the meeting |
| Org | `lark-contact`, `lark-approval`, `lark-attendance`, `lark-task`, `lark-okr` | approvals and tasks as tools, not manual steps |
| Storage & dev | `lark-drive`, `lark-event`, `lark-openapi-explorer`, `lark-apps` | file moves, event subscriptions, API discovery |

Exact names and demo scripts: [中文版](feishu-skills.zh-CN.md).

## Three demos that land in a customer meeting

1. **Defect tracker in 5 minutes** — install the skills, ask the agent to create a Bitable with
   linked fields, then paste the result on screen.
2. **Weekly report, generated and delivered** — pull numbers, write the doc, send it to the group,
   all in one prompt.
3. **Approval automation** — a task that raises an approval and reports back when it is approved.

## When not to use this

- The customer's surface is WeCom / DingTalk / Teams → this adapter does not apply; the runtime's
  OpenAI-compatible API is the portable part.
- The customer forbids `npx` or external package installs → vendor the skills or skip the adapter.
- You need deterministic, auditable calls rather than an agent deciding → call the Feishu OpenAPI
  directly, with your own retry policy.

## Caveats

- `npx skills add` needs network access; on an offline site, pre-fetch the skills into the bundle.
- Skills are agent-facing instructions, not a stable SDK: pin a version and re-test before a delivery.
- Permissions are still the customer's: the app needs the right scopes, and a reviewer will ask which
  ones. Keep the minimum and write them down in the handover document.
