# AI FDE Stack

**English** · [简体中文](README.zh-CN.md)

[![ci](https://github.com/damokuye-ethanhuang/ai-fde-stack/actions/workflows/ci.yml/badge.svg)](https://github.com/damokuye-ethanhuang/ai-fde-stack/actions/workflows/ci.yml)
![license](https://img.shields.io/badge/license-Apache--2.0-blue)

Field notes on building, measuring and running **full-stack AI** — from model access to the bill.
Every topic answers one of three questions: *how to choose it, how to measure it, where it breaks.*

Not a framework, not a demo, not a vendor pitch. The notes are written from delivery work, where the
network is private, the cluster has two nodes, the gateway belongs to someone else, and a reviewer
asks what one conversation costs.

> Status: **v0.2** of the notes (the runtime image is versioned separately, currently `2.1.1`) — the
> runtime and delivery layers are runnable and CI-verified; the knowledge base
> grows one topic at a time, catalogued in **[TOPICS.md](TOPICS.md)**.

---

## The stack, in eight layers

| Layer | The question it answers | Published | Next |
|---|---|---|---|
| **L1 Model & inference** | Which model, how to serve it, what context and caching really cost | — | inference engines, context economics |
| **L2 Gateway & routing** | Many models, quotas, hot swaps, instrumentation | [instrumentation](30-deploy/litellm-instrumentation/README.md) | multi-tenant keys, canary swaps |
| **L3 Observability & metrics** | What to measure, how to compute it, when to page someone | [gateway metrics](30-deploy/gateway-metrics/README.md) | end-to-end TTFT, alert catalogue |
| **L4 Agents & orchestration** | Tool loops, memory, state, MCP | [runtime](20-runtime/README.md) · [ADR-001](00-architecture/adr/001-stateless-runtime.md) · [ADR-002](00-architecture/adr/002-single-search-cost-cap.md) · [ADR-003](00-architecture/adr/003-runtime-without-langgraph.md) | prompt budget, MCP permissions |
| **L5 Data & retrieval** | Chunking, recall, vector stores, freshness | — | RAG recall measurement, vector store choice |
| **L6 Evaluation & quality** | Turning opinions into numbers | [evals](40-evals/README.md) | judge bias, regression sets |
| **L7 Delivery & security** | Offline installs, K8s, baselines, upgrades | [playbook](10-playbooks/field-delivery.md) · [security baseline](30-deploy/security/baseline.md) | offline upgrades, incident reviews |
| **L8 Cost & organisation** | What a conversation costs, how to prove value | — | unit economics, POC→production |

Full catalogue, including what is planned: **[TOPICS.md](TOPICS.md)** · [中文](TOPICS.zh-CN.md).

## Three entry points

- **Measure it** — start with the [gateway metric set](30-deploy/gateway-metrics/README.md): ten
  metrics, the SQL, and the ways these dashboards lie. Then read
  [instrumentation](30-deploy/litellm-instrumentation/README.md) for the metrics that disappear when
  prompts are not stored.
- **Run it** — an OpenAI-compatible agent runtime with no framework lock-in:

  ```bash
  cp .env.example .env      # LITELLM_API_BASE / LITELLM_API_KEY / ADMIN_TOKEN
  docker compose up -d --build
  curl -s localhost:8000/v1/models | jq '.data[].id'
  ```

- **Deliver it** — the [field delivery playbook](10-playbooks/field-delivery.md): offline bundles,
  2-node K3s, the checklist you re-read at 2 a.m.

## The reference implementation

`00-architecture` … `50-postmortems` are the **runnable sample** behind L4 and L7 — a stateless
runtime, its deployment paths, and the measurements around them:

| Path | What it is |
|---|---|
| [`00-architecture/`](00-architecture/README.md) | ADRs — the decisions, not the code |
| [`10-playbooks/`](10-playbooks/README.md) | Field delivery playbook and checklists |
| [`20-runtime/`](20-runtime/README.md) | FastAPI runtime: SSE, tool calling, stateless sessions |
| [`30-deploy/`](30-deploy/README.md) | Compose, Helm, K3s, security baseline, gateway metrics |
| [`40-evals/`](40-evals/README.md) | Eval cases and a zero-dependency runner |
| [`50-postmortems/`](50-postmortems/README.md) | Incident reviews and the template for them |
| [`60-maas-platform/`](60-maas-platform/README.md) | MaaS platform design: architecture, interfaces, releases, inference capacity, governance (design only) |

A topic does not need code to exist: the index and the notes are the product, the sample is proof
that the notes survive contact with a real deployment.

## How this grows

1. A topic enters [TOPICS.md](TOPICS.md) as `📝 planned` — that is what keeps the structure visible.
2. It is written as a bilingual pair, under the layer it belongs to.
3. Only then does the status flip to `✅ written`.

The rule that matters: **the index comes first**. A new folder without a row is how a knowledge base
turns into a junk drawer.

## Writing rules

- **Numbers over adjectives** — "p95 dropped 40%", not "much faster".
- **Say what you gave up** — every choice has a cost; a note without one is marketing.
- **Commands must be copy-pasteable**, placeholders obvious.
- **No customer names, no IPs, no keys** — not in prose, not in screenshots, not in logs.

## Language policy

Every document ships as a pair: `X.md` (English, the contract) and `X.zh-CN.md` (简体中文, the
explanation), each with a language switch on line 3. See [CONTRIBUTING.md](CONTRIBUTING.md).

## License

[Apache-2.0](LICENSE) — patents included, which is what an enterprise legal review asks about.
