# Playbooks

**English** · [简体中文](README.zh-CN.md)

Playbooks are what you re-read at 2 a.m. on a customer site. Each one is a sequence with exit
conditions and a checklist — not a concept explainer.

## Index

| Playbook | Use it when | 中文 |
|---|---|---|
| [Field delivery](field-delivery.md) | getting the runtime into a customer network: single-node Compose or two-node K3s | [现场交付](field-delivery.zh-CN.md) |
| [Feishu as the chat surface](integrations/feishu.md) | the customer wants to ask from Feishu (needs a bridge service today) | [中文](integrations/feishu.zh-CN.md) |

Planned (see [TOPICS.md](../TOPICS.md) backlog):

- Model swap without downtime — canary at the gateway, not in the app
- Multi-tenant key isolation — virtual keys, per-team budgets, leak paths
- Upgrade a running deployment — what to check before and after

## What makes a playbook usable

1. **Exit condition per stage.** "Installed" is not an exit condition; `curl /v1/models` returning
   model ids from inside the customer network is.
2. **Copy-pasteable commands.** No placeholders that require interpretation at 2 a.m.
3. **A failure appendix.** The five things that go wrong, with the *symptom* first — you will be
   searching by symptom, not by cause.
4. **Checklists that fit on one screen.** If it needs scrolling, it will be skipped.

## Writing a new one

Add a row to [TOPICS.md](../TOPICS.md), create `X.md` + `X.zh-CN.md` here, and keep the structure:
stage → commands → exit condition → failure appendix.
