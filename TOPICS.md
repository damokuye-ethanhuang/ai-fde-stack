# Topic index

**English** · [简体中文](TOPICS.zh-CN.md)

Everything this repo knows about full-stack AI, one row per topic, grouped by the layer it belongs
to. A row is a promise: the document exists in both languages, or it is marked as planned.

Status legend: `✅ written` · `🚧 in progress` · `📝 planned`

Jump to: [L1](#l1-model--inference) · [L2](#l2-gateway--routing) · [L3](#l3-observability--metrics) · [L4](#l4-agents--orchestration) · [L5](#l5-data--retrieval) · [L6](#l6-evaluation--quality) · [L7](#l7-delivery--security) · [L8](#l8-cost--organisation)

## L1 Model & inference

Choosing a model and serving it: capability, cost per token, context windows, caching, quantisation.

| # | Topic | Document | Status |
|---|---|---|---|
| L1-01 | Inference engines: vLLM vs SGLang, and which numbers are comparable | — | 📝 |
| L1-02 | Context length, caching and the real monthly bill | — | 📝 |

## L2 Gateway & routing

One endpoint for many models: virtual keys, routing, fallback, quotas, and the telemetry that makes
any of it auditable.

| # | Topic | Document | Status |
|---|---|---|---|
| L2-01 | LiteLLM instrumentation: getting metrics into metadata | [EN](30-deploy/litellm-instrumentation/README.md) · [中文](30-deploy/litellm-instrumentation/README.zh-CN.md) | ✅ |
| L2-02 | Multi-tenant keys, quotas and the paths they leak | — | 📝 |
| L2-03 | Hot-swapping a model behind the gateway (canary, not big bang) | — | 📝 |
| L2-04 | LiteLLM as an internal HA gateway (private CCE, RDS, Redis, ELB) | [EN](30-deploy/litellm-ha/README.md) · [中文](30-deploy/litellm-ha/README.zh-CN.md) | ✅ |
| L2-05 | Gateway entry points: Ingress vs Envoy Gateway, and the header allow-list | [EN](30-deploy/envoy-gateway/README.md) · [中文](30-deploy/envoy-gateway/README.zh-CN.md) | ✅ |
| L2-06 | MaaS platform design: layers, interfaces, model releases, inference capacity, multi-tenant governance | [EN](60-maas-platform/README.md) · [中文](60-maas-platform/README.zh-CN.md) | ✅ |

## L3 Observability & metrics

What to measure, how each number is defined, and which ones deserve a 3 a.m. page.

| # | Topic | Document | Status |
|---|---|---|---|
| L3-01 | AI gateway monitoring metrics: the metric set, the SQL, the lies | [EN](30-deploy/gateway-metrics/README.md) · [中文](30-deploy/gateway-metrics/README.zh-CN.md) | ✅ |
| L3-02 | The first token is three different numbers (end-to-end TTFT/TPOT) | [EN](30-deploy/latency/README.md) · [中文](30-deploy/latency/README.zh-CN.md) | ✅ |
| L3-03 | Alert catalogue: which metric earns a page | — | 📝 |

## L4 Agents & orchestration

The loop, the state, the tools: how to build an agent you can debug at 2 a.m.

| # | Topic | Document | Status |
|---|---|---|---|
| L4-01 | Agent runtime: SSE streaming, tool loop, stateless sessions | [EN](20-runtime/README.md) · [中文](20-runtime/README.zh-CN.md) | ✅ |
| L4-02 | ADR: stateless runtime — why, and what it costs | [EN](00-architecture/adr/001-stateless-runtime.md) · [中文](00-architecture/adr/001-stateless-runtime.zh-CN.md) | ✅ |
| L4-03 | ADR: one search per turn — a hard cost cap | [EN](00-architecture/adr/002-single-search-cost-cap.md) · [中文](00-architecture/adr/002-single-search-cost-cap.zh-CN.md) | ✅ |
| L4-04 | ADR: a hand-rolled loop instead of LangGraph | [EN](00-architecture/adr/003-runtime-without-langgraph.md) · [中文](00-architecture/adr/003-runtime-without-langgraph.zh-CN.md) | ✅ |
| L4-05 | Prompt and context accounting: why token counts disagree | — | 📝 |
| L4-06 | MCP tools: the permission model nobody writes down | — | 📝 |

## L5 Data & retrieval

Getting the right context into the window: chunking, recall, vector stores, freshness.

| # | Topic | Document | Status |
|---|---|---|---|
| L5-01 | RAG chunking and how to measure recall without ground truth | — | 📝 |
| L5-02 | Vector store choice: pgvector vs Qdrant vs Milvus | — | 📝 |

## L6 Evaluation & quality

Turning opinions into numbers, and keeping those numbers honest.

| # | Topic | Document | Status |
|---|---|---|---|
| L6-01 | Evals: a zero-dependency runner and a baseline suite | [EN](40-evals/README.md) · [中文](40-evals/README.zh-CN.md) | ✅ |
| L6-02 | LLM-as-judge: bias, sample size, and when not to trust it | — | 📝 |
| L6-03 | Regression sets that do not rot | — | 📝 |

## L7 Delivery & security

Shipping into a customer network and keeping it alive: offline bundles, K8s, baselines, upgrades.

| # | Topic | Document | Status |
|---|---|---|---|
| L7-01 | Offline field delivery: bundles, K3s, checklists | [EN](10-playbooks/field-delivery.md) · [中文](10-playbooks/field-delivery.zh-CN.md) | ✅ |
| L7-02 | Pod and network security baseline | [EN](30-deploy/security/baseline.md) · [中文](30-deploy/security/baseline.zh-CN.md) | ✅ |
| L7-03 | Upgrading an air-gapped deployment without downtime | — | 📝 |
| L7-04 | Postmortem: streaming stalls halfway | — | 📝 |
| L7-05 | Deploying onto a customer's internal K8s: preparation, three options, recommendation (LiteLLM example) | [EN](30-deploy/airgap-delivery/README.md) · [中文](30-deploy/airgap-delivery/README.zh-CN.md) | ✅ |

## L8 Cost & organisation

The questions that decide whether the project survives: unit cost, adoption, proof of value.

| # | Topic | Document | Status |
|---|---|---|---|
| L8-01 | What one conversation really costs (and how to say it out loud) | — | 📝 |
| L8-02 | POC to production in 90 days | — | 📝 |

## How to add a topic

1. Add the row under the right layer, with status `📝` — both this file and `TOPICS.zh-CN.md`.
2. Write the pair (`X.md` + `X.zh-CN.md`), in any directory that fits; a topic does not need code.
3. Flip the status to `✅` in both files.

If a topic outgrows one layer, split it rather than moving it: a row that answers two questions
usually answers neither well.
