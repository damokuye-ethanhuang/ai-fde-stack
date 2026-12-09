# Application architecture: the MaaS capability map, and how LiteLLM and Higress divide the work

**English** · [简体中文](app-architecture.zh-CN.md)

[Back to overview](README.md)

[Architecture and interfaces](architecture.md) answers "how many layers, what do the interfaces
promise": the technical architecture. This document answers "which capabilities does the platform
offer, which applications carry them, and who owns each": the application architecture. It also
compares two open-source gateways: LiteLLM, and Higress, the AI gateway open-sourced by Alibaba.

## 1. Application map

![](diagrams/app-arch.en.svg)

| Layer | Applications / capability centres | Serves |
|---|---|---|
| Users and channels | Business apps and SDKs, developer portal, operations console, agents and MCP clients | Business developers, platform operators, agent builders |
| AI gateway (traffic entry) | Unified entry, auth, WAF, token limits, content safety, AI cache, MCP hosting | All traffic |
| Model governance | Tenants and keys, budgets and quotas, model routing and fallback, vendor adapters, metering | Every model call |
| MaaS control plane | Model catalogue and listing, releases and versions, tenant onboarding, billing | Platform operations, model teams |
| Inference services | Self-hosted pools, inference-aware scheduling, autoscaling, external models | Model teams, AI infra |
| Operations and observability | End-to-end tracing, SLOs, error attribution, cost dashboards | Platform operations |
| Compute foundation | K8s, GPU pools, object storage, databases, Redis | AI infra |

## 2. MaaS capability list

By capability domain, what a MaaS platform should have, and how LiteLLM and Higress support it.
"Native" means out of the box, "plugin" means an official plugin, "extend" means building it or
integrating something else.

| Domain | Feature | LiteLLM | Higress | Note |
|---|---|---|---|---|
| **Unified access** | OpenAI-compatible API | Native | Native (`ai-proxy`) | Both normalise many vendors to the OpenAI protocol |
| | Vendor and self-hosted adapters | Native, very wide coverage | Native (`ai-proxy` providers) | LiteLLM covers more vendors; Higress is strong on Chinese clouds |
| | Protocol translation (e.g. OpenAI ↔ Anthropic) | Native | Plugin (`ai-transformer` and others) | |
| | Model-name mapping and routing by model | Native (logical name → deployment) | Plugin (`model-router`, `model-mapper`) | |
| **Tenancy and metering** | Tenant / app / key model | Native (Team, Virtual Key) | Consumers + `key-auth` / `jwt-auth` | LiteLLM's tenant model is fuller and has its own admin UI |
| | Budgets (money, per period) | Native | Extend | Higress has token quotas (`ai-quota`) but no money budgets |
| | Token quotas | Native (TPM) | Plugin (`ai-quota`) | |
| | Metering and cost | Native (SpendLogs, priced) | Plugin (`ai-statistics` counts tokens) | Billing needs cost; LiteLLM is more direct |
| **Traffic governance** | Request limits (RPM) | Native (key / team / deployment) | Native (`cluster-key-rate-limit` and others) | |
| | Token limits (TPM) | Native | Plugin (`ai-token-ratelimit`) | |
| | Load balancing | Native (several strategies) | Plugin (`ai-load-balancer`, hot-swappable) | |
| | Retries, fallback, cooldown | Native (incl. context-window fallback) | Native (multi-model fallback) | |
| | Inference-aware routing (queue, KV cache) | No | Yes (conformant Gateway API Inference Extension implementation, `ai-endpoint-picker`) | Higress is stronger on the inference side |
| | Context-length limits | Native (per model window) | Plugin (`ai-context-limit`) | |
| **Security and compliance** | Auth (key, JWT, OIDC) | Native; some SSO features enterprise-only | Native (many auth plugins) | |
| | WAF, CC protection | Out of scope | Native (`waf` and others) | Edge concern |
| | Content safety (input / output) | Native guardrail framework, many moderation services | Plugin (`ai-security-guard`, Alibaba Cloud content safety) | |
| | No content stored, audit | Native (content logging can be off) | Configurable | |
| **AI enhancements** | Result / semantic cache | Native (Redis, semantic) | Plugin (`ai-cache`) | |
| | Prompt templates and decoration | Native (prompt management) | Plugin (`ai-prompt-template`, `ai-prompt-decorator`) | |
| | RAG, web search | Not a focus | Plugin (`ai-rag`, `ai-search`) | Better placed in the application layer than in a gateway |
| **Tools and agents** | MCP gateway / hosting | Native (MCP gateway) | Native (`mcp-server`, `mcp-router`; turns REST APIs into MCP) | Higress's MCP hosting leans towards "make existing APIs into tools" |
| **Observability** | Metrics, logs, traces | Native (Prometheus, OTel, many callbacks) | Native (`ai-statistics`: tokens, first-token latency by gateway / route / service / model) | |
| **Operations and console** | Admin UI | Native (tenants, keys, models, usage) | Native (routes, plugins, services) | The consoles manage different things |
| **Engineering** | Implementation and performance | Python; horizontal scaling | Envoy + Wasm; high performance, hot plugin updates without dropping long connections | |
| | K8s standards | Helm | Conformant Ingress / Gateway API implementation | |

> Capabilities change between releases. The table follows both projects' official docs and plugin
> catalogues; re-check against the exact versions you pin before choosing.

## 3. How they differ

| | LiteLLM | Higress |
|---|---|---|
| Essence | **Model-governance gateway**: who may use which model, how much, at what cost | **Traffic AI gateway**: getting traffic in and out safely and efficiently |
| Strengths | Tenants and budgets, cost metering, vendor coverage, fallback policies, admin UI | Performance, plugin ecosystem, WAF and security, MCP hosting, inference-aware routing, K8s standards |
| Gaps | Limited per-replica throughput; no edge security; blind to inference internals | No money budgets or billing; simpler tenant model |
| Belongs at | The model-gateway layer | The edge, and scheduling in front of inference |

They are not alternatives; they **sit at different layers**.

## 4. Combinations

| Option | Shape | Fits | Cost |
|---|---|---|---|
| A LiteLLM only | Envoy / cloud LB → LiteLLM → inference | Fast start, mostly external APIs, tenancy and billing matter | Edge security and inference-aware routing must be added |
| B Higress only | Higress → inference | Mostly self-hosted, high performance and plugin needs, simple billing | Budgets, billing and tenant management must be built |
| **C Combined (recommended)** | Higress (edge) → LiteLLM (governance) → Higress inference extension / pools | Many business units, self-hosted and external models, real billing | One more hop; ownership of each capability must be explicit |

Why C, in terms of this chapter's design:

1. **Edge**: Higress takes TLS, WAF, global limits, content safety and MCP hosting. Like the current
   Envoy Gateway it is Envoy-based and supports Gateway API, so switching is contained (see
   [Envoy Gateway](../30-deploy/envoy-gateway/README.md)).
2. **Model governance**: LiteLLM keeps tenants, budgets, routing, fallback and metering (see
   [ADR-001](adr/001-litellm-as-gateway.md)).
3. **Inference scheduling**: Higress's Gateway API Inference Extension support picks replicas by queue
   and KV cache, which is exactly the "inference-aware routing moves into the inference layer" step in
   [architecture](architecture.md#roadmap).

## 5. Ownership: one owner per capability

The biggest risk of combining is **doing one capability in two places**: two limiters fighting over
thresholds, two meters that never reconcile, two fallbacks and nobody knows who switched. Every
capability gets exactly one owner:

| Capability | Owner | The other |
|---|---|---|
| TLS, WAF, IP and CC protection | Higress | Does not |
| Coarse global limits (IP, path) | Higress | Does not |
| Authentication | LiteLLM (app keys) | Higress checks origin only, never re-validates keys |
| Tenant / app RPM, TPM, budgets | LiteLLM | Does not |
| Model routing, retries, fallback | LiteLLM | Does not |
| Replica selection (inference-aware) | Higress inference extension | LiteLLM treats a model's replicas as one backend |
| Metering and billing | LiteLLM | Higress token stats are for observability, never billing |
| Content safety | Higress (in and out) | LiteLLM does not moderate again |
| MCP tool hosting | Higress | LiteLLM's MCP gateway off, or internal only |
| Caching | One of them; recommended LiteLLM (cache hits must be isolated per tenant) | The other off |
| Metrics and traces | Both emit, joined by one request id | — |

## 6. Key business flows

| Flow | Applications involved | Design |
|---|---|---|
| Tenant onboarding | Developer portal → control plane → LiteLLM creates tenant and keys | [Governance](governance.md#tenant-model) |
| Listing a model | Control plane registers → inference deploys → gates → canary → visible in the catalogue | [Model lifecycle](model-lifecycle.md) |
| One call | App → Higress → LiteLLM → inference extension picks a replica → inference service | [Architecture](architecture.md#the-path-of-one-request) |
| Agent calls a tool | Agent → Higress MCP hosting → backend API | Section 5 above |
| Billing | LiteLLM usage → control-plane aggregation → bill | [Governance](governance.md#metering-and-chargeback) |
| Fault isolation | Request id → each hop's logs → the failing hop | [Operating lessons](operations.md) |

## 7. Build strategy: open source as the engine, a self-built control plane

When building your own MaaS on LiteLLM and Higress, **don't fork either one as the backbone**. The backbone is your own control plane (tenants, model catalogue, releases, metering, portal). The two projects are data-plane engines pulled in by version, connected only through their extension points.

**Why not fork**: both move fast. A fork means resolving conflicts on every upstream merge, and after a few releases you can no longer merge at all, so you end up maintaining your own gateway. A MaaS platform differentiates on tenancy, metering, releases and operations, and none of that lives in the gateway core anyway.

**Extension order** (use a higher row whenever it is enough):

| Priority | Method | LiteLLM | Higress |
|---|---|---|---|
| 1 | Configuration | model_list, routing, fallbacks, limits, prices | Routes, plugin parameters |
| 2 | Official extension points | Callbacks, hooks, custom auth, custom routing strategy | Wasm plugins |
| 3 | External services | Admin API called by the control plane | External auth, the inference extension's EPP |
| 4 | Minimal patches | Change source only when no extension point works, and upstream it quickly | Same |

**Versions and merges**:

- Pin versions and pull images by version number, never latest.
- Before upgrading, run your own regression suite: interface contract, error semantics, metering definitions, fallback paths.
- Review upstream on a cadence: LiteLLM moves fast, so monthly; Higress quarterly.
- Keep a "self-built vs upstream" parity table: once upstream supports a capability, delete your implementation and switch back.

**Licences**: LiteLLM is MIT except the `enterprise/` directory, so confirm you don't depend on it before commercial use. Higress is Apache-2.0.

**Bring them in by phase, not both on day one**:

| Phase | Use | Build yourself |
|---|---|---|
| Start (P0–P1) | LiteLLM as the model gateway; your existing Ingress or K8s gateway at the edge | Control plane: tenants, model catalogue and releases, metering and billing, portal, operating capabilities |
| Scale (P2–P3) | Add Higress when needed: unified WAF and guardrails, MCP hosting, the inference extension picking replicas by KV cache and queue | Control plane pushes Higress configuration |
| Only if necessary | A self-built gateway data plane, only if LiteLLM's performance or extension points really block you and a team owns it long term | Only the data plane is replaced; the control plane stays |

**Don't rewrite both projects from their designs**: protocol adaptation, streaming, retries and fallbacks, and token counting have the most edge cases and no differentiation. A rewrite reaches a demo fast, but streaming interruptions, cancellation and metering reconciliation keep failing in production. AI-assisted coding pays off more in the control plane, where the work follows enterprise processes.

In one line: **open source for the data plane, a self-built control plane, connected only through extension points.**

## References

- Higress project and AI plugin catalogue: <https://github.com/higress-group/higress> (`plugins/wasm-go/extensions`)
- Higress AI gateway: <https://higress.cn/en/ai-gateway>
- Gateway API Inference Extension implementations: <https://gateway-api-inference-extension.sigs.k8s.io/implementations/gateways/>
- LiteLLM documentation: <https://docs.litellm.ai/>
