# Postmortems

**English** · [简体中文](README.zh-CN.md)

The most expensive content in this repo to produce, and the only content nobody else can copy:
**what actually broke, in a real customer environment, and what we changed afterwards.**

No naming of customers, no IPs, no keys, no internal ticket ids. Keep the mechanism, drop the identity.

## Why bother

- A postmortem is the difference between "we handled it" and "we know why it happened".
- It is the only artifact that proves operational maturity to a prospective customer.
- Writing one forces you to fix the class of bug, not the instance.

## Rules

1. **Blame the system, not the person.** "The script had no idempotency" > "the engineer ran it twice".
2. **Timeline in UTC, minute granularity.** Vague timelines produce vague lessons.
3. **Every finding gets an owner and a date**, or it is a wish.
4. **Publish the detection gap.** "How long until we knew" is usually the most useful number.
5. **If nothing was learned, publish nothing.** A postmortem that says "no action needed" teaches
   readers to skip the category.

## Index

| # | Title | Class | Detection time | 中文 |
|---|---|---|---|---|
| — | *(none yet — this is an empty but honest index)* | | | |

First one to write: **streaming stalls behind a buffering proxy** — the most common production failure
in this stack, and the one every playbook mentions but nobody documents end to end.

## Template

[TEMPLATE.md](TEMPLATE.md) · [中文](TEMPLATE.zh-CN.md)

Fill it in, delete the prompts, add a row to the index above, and update
[TOPICS.md](../TOPICS.md).
