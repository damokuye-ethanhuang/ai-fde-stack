# MaaS platform design: enterprise model serving with LiteLLM as the gateway

**English** · [简体中文](README.zh-CN.md)

Serve self-built, open-source and third-party models to business teams (R&D, manufacturing, supply
chain) through **one OpenAI-compatible API**. This chapter is design only: where the boundaries
are, what the interfaces promise, and what each choice costs. The deployable parts already live in
[LiteLLM HA deployment](../30-deploy/litellm-ha/README.md) and
[air-gapped delivery](../30-deploy/airgap-delivery/README.md); they are not repeated here.

> Status: design draft v0.1. Numeric conclusions (latency, throughput, unit cost) are marked
> "to be benchmarked"; estimates are never passed off as measurements.

## The three problems

| Problem | Symptom | This design's answer |
|---|---|---|
| Slow model onboarding | Weeks from "the model works" to "the business can call it", hand-built every time | One model registry and a five-gate release pipeline; canary and rollback are configuration, not surgery ([model lifecycle](model-lifecycle.md)) |
| Instability under multi-tenant load | One batch job wrecks interactive P99; one vendor outage fails everything | Per-tenant and per-app quotas and limits, SLA-tiered pools, automatic fallback and failover ([governance](governance.md)) |
| Expensive inference, idle GPUs | Low utilisation; nobody can say what a million tokens costs | Workload-specific engine profiles, queue-depth autoscaling, one reproducible unit-cost formula ([inference and capacity](inference.md)) |

## Architecture

![](diagrams/overview.en.svg)

Four layers, each doing one thing. The request path has **exactly one gateway**; no two gateways in series ([ADR-004](adr/004-single-gateway.md)):

| Layer | Responsibility | Components | Does not |
|---|---|---|---|
| Entry | TCP forwarding, optional TLS termination | L4 load balancer (already in place) | Parse HTTP or apply any policy; it is not a gateway layer |
| Model gateway (the only gateway) | Entry checks (IP / path allow-list, request size), response-header allow-list, auth, tenant/app quotas, routing, retries and fallback, metering | LiteLLM Proxy + PostgreSQL + Redis | Manage GPUs or run inference |
| Inference | Produce tokens: engine, batching, KV cache, autoscaling | vLLM (primary) / SGLang (comparison) on a K8s GPU pool; external model APIs | Know tenants or bill anyone |
| Control plane | Model registry and releases, tenant onboarding, quota templates, billing | Declarative config (Git) + gateway admin API + GitOps | Sit on the request path |

Observability (metrics, logs, traces) and security (SSO, keys, audit, network policy) cut across all four.

Boundaries, interface contracts and the request path: **[architecture and interfaces](architecture.md)**.

## Documents

| Document | Answers |
|---|---|
| [Architecture and interfaces](architecture.md) | Layer boundaries, northbound / southbound / admin contracts, the full request path, HA topology, roadmap |
| [Application architecture](app-architecture.md) | MaaS capability list across LiteLLM and Higress, choosing one gateway, one owner per capability, build strategy (don't fork, extend through extension points) |
| [Model onboarding and release](model-lifecycle.md) | Model registry, five gates, canary steps and rollback triggers, self-hosted and external models behind one API |
| [Inference and capacity planning](inference.md) | Interactive / long-context / batch profiles, continuous batching and KV-cache trade-offs, autoscaling signals, benchmark definitions, capacity and unit-cost formulas |
| [Governance and reliability](governance.md) | Tenant model, four layers of limits, SLA routing, metering and chargeback, monitoring and alerts, fallback and failover, SLOs |
| [Operating lessons](operations.md) | Ten lessons abstracted from a real project: hop-by-hop isolation, error tiers, fallback drills, cancellation, PD disaggregation, metric semantics, change and compliance |
| [Gateway-domain change scope](gateway-scope.md) | Layers L0–L5 the gateway domain controls, what each changes and why; LiteLLM code changes: hooks, `model_list` conventions, error codes, tenant classes, billing, off-peak operation |
| [LiteLLM source and docs analysis](litellm-analysis.md) | What LiteLLM 1.114 already has (native / enterprise / extension), hook pitfalls, removing fingerprints, licence boundaries and enterprise pricing, qualifications for selling tokens in China |
| [Compliance architecture](compliance.md) | Eight compliance capabilities (C1–C8) turning obligations into platform features, conflicts between obligations, phases |
| [Content compliance technical design](content-compliance.zh-CN.md) (Chinese only) | Moderation pipeline on LiteLLM guardrails, streaming moderation, violation evidence store, generated-content labeling, tests against the national standard; China-specific, so no English version |
| [ADR-001 LiteLLM as the model gateway](adr/001-litellm-as-gateway.md) | Why not build a gateway, and where the boundary is |
| [ADR-002 vLLM primary, SGLang as comparison](adr/002-vllm-primary-engine.md) | Engine choice and switching criteria |
| [ADR-003 SLA-tiered pools, not one big pool](adr/003-sla-tiered-pools.md) | How a shared GPU fleet is isolated |
| [ADR-004 One gateway on the request path](adr/004-single-gateway.md) | Why no two gateways in series, and where the old edge capabilities went |

Config examples (design artifacts, not wired to scripts):
[`examples/litellm-config.yaml`](examples/litellm-config.yaml),
[`examples/tenants.yaml`](examples/tenants.yaml).

## Mapping to the role

The chapter follows the scope of a "MaaS platform architect" role: every responsibility maps to a
design document and to an output someone can accept or reject.

| Responsibility / requirement | Design | Acceptable output |
|---|---|---|
| Platform architecture: boundaries between model management, inference, gateway and compute; interface specs; roadmap | [Architecture](architecture.md), [application architecture](app-architecture.md) | Four-layer boundary table, three interface contracts, roadmap |
| Model onboarding and release: register → validate → canary → rollback; self-hosted and external behind one API | [Model lifecycle](model-lifecycle.md) | Registry schema, five gates, rollback triggers |
| Inference optimisation: deployment and scaling for interactive / long-context / batch; TTFT, output speed, throughput, unit cost | [Inference and capacity](inference.md) | Three profiles, benchmark definitions, cost formula |
| Governance and reliability: per-tenant and per-app auth, quotas, limits, routing, metering; monitoring, alerting, fallback, failover | [Governance](governance.md) | Tenant model, layered limits, SLOs and alert list, fallback matrix |
| Delivery and collaboration: component selection, critical-path validation, go-live; data-driven optimisation | [ADRs](adr/001-litellm-as-gateway.md), [go-live checklist](governance.md#go-live-checklist), [operating lessons](operations.md) | Selection ADRs, acceptance checklist, lessons and an operating system drawn from real operation |
| Engines: how continuous batching, KV cache, quantisation and multi-GPU parallelism affect latency, throughput and memory | [Inference](inference.md#how-engine-settings-move-the-three-numbers) | Effect table, KV-cache memory worked example |
| Kubernetes and GPU resource management | [Inference](inference.md#gpu-pools-and-sharing) | Pool layout, sharing modes, priority and pre-emption |
| Multi-tenant API governance: routing, quotas and capacity by latency, availability and cost | [Governance](governance.md#sla-tiers-and-routing), [capacity planning](inference.md#capacity-planning) | SLA tier table, capacity formula and worked example |
| Plus: shared GPU pools, heterogeneous compute, cost-reduction evidence | [ADR-003](adr/003-sla-tiered-pools.md), [heterogeneous compute](inference.md#heterogeneous-compute) | Pool design, heterogeneity boundary, cost method |

## From operating lessons to product capabilities

An operating lesson is "a person fixes it afterwards"; a product capability is "the platform does it by
default". For each [operating lesson](operations.md), ask: without a person, what must the platform build
in to do this automatically? The answer is the feature.

| # | Operating lesson | Product capability | Module | Phase |
|---|---|---|---|---|
| 1 | A hop without logs is hardest to debug | **End-to-end tracing**: request id injected and passed through every hop; one lookup shows each hop's latency and status | Gateway, southbound contract, console | P0 |
| 2 | Separate platform faults from client behaviour | **Error attribution**: every error tagged client / path / platform; availability reports exclude client disconnects automatically | Gateway plugin, reports | P1 |
| 3 | Tier error codes so customers self-serve | **Developer self-diagnosis**: error handbook in the console; tenants see their own error mix and next steps | Tenant portal | P1 |
| 4 | An unrehearsed fallback does not exist | **Fallback health**: scheduled drills and probes of fallback targets; each chain marked verified / unverified | Control plane | P1 |
| 5 | Empty response in zero time never reached the engine | **Upstream connectivity probe**: a direct check after every deployment or change; no traffic until it passes | Release gate 2 | P2 |
| 6 | Cancellation must reach the engine | **Cancellation propagation and waste metering**: mandatory in the contract; compute spent after the client left is metered separately | Southbound contract, cost dashboard | P2 |
| 7 | PD disaggregation adds failure modes | **Inference-topology awareness**: P/D roles detected automatically; P, D and KV capacity shown together; requests stuck in one state detected | Inference monitoring, capacity planning | P3 |
| 8 | Metric definitions beat metric count | **Built-in metric semantics**: TTFT, availability, hit rate defined once by the platform, aggregation included; dashboards do not compute their own | Observability platform | P0 |
| 9 | Changes outnumber failures | **Change as configuration**: retiring models, groups and keys goes through declarations and approval, with impact analysis and one-step rollback | Control plane, release pipeline | P2 |
| 10 | Compliance shapes metering | **Privacy-first metering**: no content stored by default; requests without usage estimated by a calibrated model and labelled as estimates | Gateway, billing | P1 |

## Principles

1. **Buy the gateway, don't build it.** Auth, quotas, routing and fallback use LiteLLM's native
   features; custom code lives only in plugins and the control plane, and each piece must say why
   LiteLLM cannot do it ([ADR-001](adr/001-litellm-as-gateway.md)).
2. **The model name is the contract.** Once published, the `model` name a business calls never
   changes; engines, GPUs and vendors behind it can change without the business noticing.
3. **Separate pools first, share second.** Interactive and batch do not fight over the same GPUs;
   sharing is done by scheduling and pre-emption, not luck ([ADR-003](adr/003-sla-tiered-pools.md)).
4. **Every number has one definition.** TTFT, TPOT, throughput and unit cost are defined once in
   [inference](inference.md#benchmark-definitions) and used everywhere.
5. **Content is not stored.** Metering needs token counts, not prompts and answers; storing content
   needs the data owner's written approval.

## Phased roadmap

| Phase | Goal | Built-in operating capabilities | Exit criteria |
|---|---|---|---|
| P0 Baseline | HA gateway live, external APIs behind it, tenants and keys issued | End-to-end tracing, built-in metric semantics | One app per business unit onboarded; gateway availability ≥ 99.9% |
| P1 Governance | Budgets, limits, SLA routing, monthly bills | Error attribution, self-diagnosis, fallback health, privacy-first metering | Per-tenant monthly bill; false-positive throttling < 0.1% |
| P2 Self-hosted inference | vLLM pool live; private models go through the release pipeline | Upstream connectivity probe, cancellation and waste metering, change as configuration | Registration to GA ≤ 3 working days |
| P3 Optimisation | Three profiles, queue-depth autoscaling, benchmark baselines | Inference-topology awareness | Unit cost has a baseline and a monthly trend; GPU utilisation has a target |
| P4 Scale | Multi-cluster / heterogeneous compute, cross-zone failover | All of the above, uniform across clusters | Drill record: one zone down, interactive traffic unaffected |
