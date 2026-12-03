# AI FDE Stack

**English** · [简体中文](README.zh-CN.md)

[![ci](https://github.com/damokuye-ethanhuang/ai-fde-stack/actions/workflows/ci.yml/badge.svg)](https://github.com/damokuye-ethanhuang/ai-fde-stack/actions/workflows/ci.yml)
![license](https://img.shields.io/badge/license-Apache--2.0-blue)

A bilingual, field-tested reference stack for **delivering** enterprise AI — not for demoing it.

Most open-source agent projects assume a cloud account, a public network, and a developer laptop.
This one assumes the opposite: a customer's private network, an air-gapped 2-node cluster, a
gateway you don't control, and a reviewer asking "how much does one conversation cost?"

> Status: **v0.1 (pre-1.0)** — the runtime and local deploy path are verified; the eval suite and
> postmortems are skeletons you are invited to fill in.

---

## The 15-minute path

```bash
cp .env.example .env        # set LITELLM_API_BASE / LITELLM_API_KEY / ADMIN_TOKEN
docker compose up -d --build
curl -s localhost:8000/v1/models | jq '.data[].id'
open http://localhost:8000/docs
```

No cloud account, no Kubernetes, no Python environment. Postgres comes up in the same compose file.
`bash scripts/deploy-local.sh` does the same thing plus a smoke test, and is what CI runs.

Kubernetes (2-node K3s, offline): see [30-deploy/](30-deploy/README.md).

---

## What this is

An **OpenAI-compatible agent runtime** plus everything around it that makes delivery survivable:

| Layer | What lives here | Why it matters |
|---|---|---|
| [`00-architecture/`](00-architecture/README.md) | ADRs — the decisions, not the code | The part people actually learn from |
| [`10-playbooks/`](10-playbooks/README.md) | Field delivery playbook + checklists | What you re-read at 2 a.m. on site |
| [`20-runtime/`](20-runtime/README.md) | FastAPI runtime: SSE, tool-calling, stateless sessions | ~1,500 lines, no framework lock-in |
| [`30-deploy/`](30-deploy/README.md) | Compose, Helm, K3s, security baseline, **gateway metrics** | Delivery is a deployment problem |
| [`40-evals/`](40-evals/README.md) | Eval cases + runner (zero dependencies) | Turns opinions into numbers |
| [`50-postmortems/`](50-postmortems/README.md) | Anonymised incident reviews | The most expensive content to write |

## What this is not

- Not a framework. There is no plugin API to learn, and no breaking changes to track.
- Not a platform. No multi-tenant control plane, no billing, no SSO.
- Not vendor-locked. Feishu (Lark) is **one adapter**, not the product.

---

## The five decisions that shaped it

Each one has an ADR — read those before the code.

1. **Stateless runtime** — sessions in Postgres, so replicas scale without sticky sessions. ([ADR-001](00-architecture/adr/001-stateless-runtime.md))
2. **Hard cost cap** — the model may search at most once per turn, three results. ([ADR-002](00-architecture/adr/002-single-search-cost-cap.md))
3. **Hand-rolled tool loop over LangGraph** — 200 lines you can debug beats a graph you can't. ([ADR-003](00-architecture/adr/003-runtime-without-langgraph.md))
4. **Stream a reasoning block, then content** — clients need progress, not a spinner.
5. **Pod security from day one** — read-only rootfs, dropped capabilities, no root: the security
   review is the real gate in enterprise delivery, not the model choice.

---

## Topic index

Everything I accumulate about full-stack AI — including gateway monitoring metrics, runtime design,
offline delivery, evals — is catalogued in **[TOPICS.md](TOPICS.md)** (中文: [TOPICS.zh-CN.md](TOPICS.zh-CN.md)).
Add a row there before adding a folder; that is what keeps this a framework instead of a junk drawer.

---

## Language policy

Every document ships as a pair: `X.md` (English) and `X.zh-CN.md` (简体中文), each with a language
switch on line 3. See [CONTRIBUTING.md](CONTRIBUTING.md).

## License

[Apache-2.0](LICENSE) — patents included, which is what an enterprise legal review asks about.
