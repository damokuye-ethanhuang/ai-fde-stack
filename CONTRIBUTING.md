# Contributing

**English** · [简体中文](CONTRIBUTING.zh-CN.md)

This repo is a personal accumulation framework that is public. That shape has a few rules.

## Language pairs (mandatory)

Every document ships in two files:

```
X.md          English (default, what GitHub renders)
X.zh-CN.md    简体中文
```

Line 3 of each file is the language switch:

```markdown
**English** · [简体中文](X.zh-CN.md)      <!-- in X.md -->
[English](X.md) · **简体中文**            <!-- in X.zh-CN.md -->
```

Write both at the same time. A document with only one language is a draft; mark it `📝` in
[TOPICS.md](TOPICS.md) until the pair exists. Translations may be shorter, but they may not
contradict the source: **the English file is the contract, the Chinese file is the explanation.**

## Adding a topic

1. Add a row to [TOPICS.md](TOPICS.md) under the layer it belongs to (L1 models … L8 cost), status
   `📝`, in both languages.
2. Write the pair. A topic does not need code — the notes are the product; the runtime is proof they
   survive contact with a deployment.
3. Flip the status to `✅` in both index files.

## Writing rules

- **Numbers over adjectives.** "p95 dropped 40%" not "much faster".
- **Say what you gave up.** Every design note has a cost; if it doesn't, it's marketing.
- **Copy-pasteable commands**, with the placeholders obvious.
- **No customer names, no IPs, no keys** — in code, screenshots, or logs.
- Demo data stays generic: no employer-specific brands in the product name.

## Commits

```
<type>: <what changed>

type ∈ feat | fix | docs | chore | eval | adr
```

Example: `adr: add 004 stream resumability trade-off`.

## Checks before you push

```bash
python -m compileall -q 20-runtime/agent-platform
python scripts/check-docs.py                          # language pairs, links, TOPICS status
python -m unittest discover -s 20-runtime/tests       # runtime tests, no model needed
docker compose config -q
bash scripts/deploy-local.sh          # builds, starts, smoke-tests
python 40-evals/run_evals.py 40-evals/cases/web-search.json --endpoint http://localhost:8000
```

If a check cannot run (no Docker on this machine), say so in the PR description — do not tick it.
