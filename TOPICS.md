# Topic index

**English** · [简体中文](TOPICS.zh-CN.md)

Every piece of accumulated knowledge in this repo is listed here — one row per topic, with the
layer it belongs to and where it lives. Adding a topic means adding a row **and** a document pair
(`X.md` + `X.zh-CN.md`).

Status legend: `✅ written` · `🚧 in progress` · `📝 planned`

| # | Topic | Layer | English | 中文 | Status |
|---|---|---|---|---|---|
| 01 | AI gateway monitoring metrics | 30-deploy | [gateway metrics](30-deploy/gateway-metrics/README.md) | [网关监控指标](30-deploy/gateway-metrics/README.zh-CN.md) | ✅ |
| 02 | Agent runtime design (SSE, tool loop, sessions) | 20-runtime | [runtime](20-runtime/README.md) | [运行时](20-runtime/README.zh-CN.md) | ✅ |
| 03 | Offline field delivery (bundles, K3s, checklists) | 10-playbooks | [playbook](10-playbooks/field-delivery.md) | [交付手册](10-playbooks/field-delivery.zh-CN.md) | ✅ |
| 04 | Evals: turning opinions into numbers | 40-evals | [evals](40-evals/README.md) | [评测](40-evals/README.zh-CN.md) | ✅ |
| 05 | Pod/network security baseline | 30-deploy | [baseline](30-deploy/security/baseline.md) | [安全基线](30-deploy/security/baseline.zh-CN.md) | ✅ |
| 06 | Stateless runtime (why, and what it costs) | 00-architecture | [ADR-001](00-architecture/adr/001-stateless-runtime.md) | [ADR-001](00-architecture/adr/001-stateless-runtime.zh-CN.md) | ✅ |
| 07 | Cost cap: one search per turn | 00-architecture | [ADR-002](00-architecture/adr/002-single-search-cost-cap.md) | [ADR-002](00-architecture/adr/002-single-search-cost-cap.zh-CN.md) | ✅ |
| 08 | Runtime without LangGraph | 00-architecture | [ADR-003](00-architecture/adr/003-runtime-without-langgraph.md) | [ADR-003](00-architecture/adr/003-runtime-without-langgraph.zh-CN.md) | ✅ |
| 09 | LiteLLM instrumentation: metrics into metadata | 30-deploy | [instrumentation](30-deploy/litellm-instrumentation/README.md) | [打点](30-deploy/litellm-instrumentation/README.zh-CN.md) | ✅ |

## Backlog (planned topics)

These are the topics I intend to write next. They are listed so the structure is visible, not to
promise dates. Move a row up into the table above when the document pair exists.

| Topic | Where it will live | Notes |
|---|---|---|
| Streaming TTFT/TPOT measurement end to end | 30-deploy/gateway-metrics | gateway → client, including proxy buffering (metadata side is covered by 09) |
| Prompt/context budget accounting | 20-runtime | what actually enters the prompt, and why token counts disagree |
| Multi-tenant key isolation on the gateway | 30-deploy | virtual keys, per-team budgets, leak paths |
| RAG evaluation without ground truth | 40-evals | LLM-as-judge caveats, sample sizes |
| Upgrade playbook: model swap without downtime | 10-playbooks | canary at the gateway, not at the app |
| Incident template: streaming stalls | 50-postmortems | the most common production failure |

## How to add a topic

1. Add the row above (both language columns, status `📝`).
2. Create the folder under the right layer, with `README.md` + `README.zh-CN.md`.
3. Only then flip the status to `✅`.
