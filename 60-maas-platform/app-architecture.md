# Application architecture: the MaaS capability map, and why there is one gateway

**English** · [简体中文](app-architecture.zh-CN.md)

[Back to overview](README.md)

[Architecture and interfaces](architecture.md) answers "how many layers, what do the interfaces
promise": the technical architecture. This document answers "which capabilities does the platform
offer, which applications carry them, and who owns each": the application architecture. It also
compares two open-source gateways: LiteLLM, and Higress, the AI gateway open-sourced by Alibaba.

Design constraint: **the request path has exactly one gateway; no two gateways in series** (decision in [ADR-004](adr/004-single-gateway.md)).

## 1. Application map

![](diagrams/app-arch.en.svg)

| Layer | Applications / capability centres | Serves |
|---|---|---|
| Users and channels | Business apps and SDKs, developer portal, operations console, agents and MCP clients | Business developers, platform operators, agent builders |
| Model gateway (the only gateway, LiteLLM) | Unified entry, entry checks, auth, tenants and keys, budgets and quotas, routing and fallback, content-safety guardrails, cache, MCP gateway, metering | All traffic |
| MaaS control plane | Model catalogue and listing, releases and versions, tenant onboarding, billing | Platform operations, model teams |
| Inference services | Self-hosted pools, autoscaling, external models | Model teams, AI infra |
| Operations and observability | End-to-end tracing, SLOs, error attribution, cost dashboards | Platform operations |
| Compute foundation | K8s, GPU pools, object storage, databases, Redis | AI infra |

In front of the gateway there is only an L4 load balancer the enterprise already has (SLB / F5 / MetalLB). It forwards TCP, never parses HTTP and applies no policy, so it is not a gateway layer.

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
| | Inference-aware routing (queue, KV cache) | Extend (custom routing strategy reading engine metrics) | Yes (conformant Gateway API Inference Extension implementation, `ai-endpoint-picker`) | Higress has it built in; with LiteLLM as the only gateway, write it yourself |
| | Context-length limits | Native (per model window) | Plugin (`ai-context-limit`) | |
| **Security and compliance** | Auth (key, JWT, OIDC) | Native; some SSO features enterprise-only | Native (many auth plugins) | |
| | WAF, CC protection | Out of scope | Native (`waf` and others) | With one gateway, left to the enterprise's existing perimeter security |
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
| Best as the only gateway when | Tenants, budgets and billing are the core; self-hosted and external models mix | Inference is mostly self-hosted, performance and plugins matter most, billing is simple |

They overlap heavily. Chaining them on one request path duplicates rate limits, auth, metering and fallback, so this design **picks one as the gateway** and uses the other as a capability reference.

## 4. Choosing the one gateway

| Option | Request path | Fits | Cost |
|---|---|---|---|
| **A LiteLLM as the only gateway (recommended)** | L4 load balancer → LiteLLM → inference replicas / external APIs | Tenants, budgets and billing are the core; self-hosted and external models mix | Limited per-replica throughput, scaled horizontally; inference-aware replica picking is written as a custom routing strategy |
| B Higress as the only gateway | L4 load balancer → Higress → inference replicas / external APIs | Mostly self-hosted inference, performance and plugins matter most, simple billing | Budgets, money-based billing and tenant management are built in the control plane, a much larger effort |
| Rejected: in series | Higress → LiteLLM → inference | — | One more hop of latency and failure; capabilities done twice; cancellation and timeouts must cross every hop; one more hop to debug |

Why A:

1. **MaaS is about "who used which model and what it cost"**, which LiteLLM does natively. What Higress lacks, budgets and billing, is exactly the most expensive part to build.
2. **Higress's strengths still have a home with one gateway**: WAF and CC protection go to the enterprise's existing perimeter security; content safety uses LiteLLM guardrails; MCP hosting uses LiteLLM's MCP gateway;
   inference-aware replica picking uses a LiteLLM custom routing strategy that reads engine metrics (queue depth, KV-cache usage).
3. **Switching gateways is a replacement, not an addition.** If the business later moves to mostly self-hosted inference with simple billing, switch wholly to option B; the request path still has one gateway.

## 5. Ownership: one owner per capability with one gateway

Chaining gateways risks doing a capability twice. With one gateway that risk is gone by construction; the table only says where each capability lands:

| Capability | Owner | How |
|---|---|---|
| TCP forwarding, TLS termination | L4 load balancer, or LiteLLM terminates TLS | Pick one; the load balancer applies no L7 policy |
| WAF, CC protection | The enterprise's existing perimeter security | Not deployed again inside MaaS |
| IP allow-list, path allow-list, request size limit | LiteLLM entry | Custom auth or middleware; scanners stop here |
| Auth | LiteLLM | App keys; enterprise SSO through custom auth |
| Coarse global limit | LiteLLM | Global concurrency cap plus the load balancer's connection cap |
| Tenant / app RPM, TPM, budgets | LiteLLM | Native |
| Model routing, retries, fallback | LiteLLM | Native |
| Replica picking | LiteLLM | Built-in routing strategies; a custom routing strategy when queue and KV cache matter |
| Content safety | LiteLLM | Guardrail framework calling a moderation service |
| MCP tool hosting | LiteLLM | MCP gateway |
| Cache | LiteLLM | Isolated per tenant |
| Metering and billing | LiteLLM records, the control plane reconciles and bills | Callbacks push to the metering system |
| Metrics and tracing | LiteLLM and the engines | One request id joins both |

## 6. Key business flows

| Flow | Applications involved | Design |
|---|---|---|
| Tenant onboarding | Developer portal → control plane → LiteLLM creates tenant and key | [Governance](governance.md#tenant-model) |
| Model listing | Control plane registers → inference deploys → gates → canary → visible in catalogue | [Model lifecycle](model-lifecycle.md) |
| One call | Business app → L4 load balancer → LiteLLM → inference replica | [Architecture](architecture.md#the-path-of-one-request) |
| Agent tool call | Agent → LiteLLM MCP gateway → backend API | Section 5 |
| Billing | LiteLLM usage → control plane aggregation → bill | [Governance](governance.md#metering-and-chargeback) |
| Fault isolation | Request id → gateway log → engine log | [Operating lessons](operations.md) |

## 7. Build strategy: open source as the engine, a self-built control plane

When building your own MaaS with LiteLLM as the gateway and Higress as a capability reference, **don't fork as the backbone**. The backbone is your own control plane (tenants, model catalogue, releases, metering, portal).
LiteLLM is the data-plane engine pulled in by version, driven by the control plane through its admin API and official extension points.

**Why not fork**: LiteLLM moves fast. A fork means resolving conflicts on every upstream merge, and after a few releases you can no longer merge at all, so you end up maintaining your own gateway.
A MaaS platform differentiates on tenancy, metering, releases and operations, and none of that lives in the gateway core anyway.

**Extension order** (use a higher row whenever it is enough):

| Priority | Method | LiteLLM | Higress (if option B) |
|---|---|---|---|
| 1 | Configuration | model_list, routing, fallbacks, limits, prices | Routes, plugin parameters |
| 2 | Official extension points | Callbacks, hooks, custom auth, custom routing strategy, guardrails | Wasm plugins |
| 3 | External services | Admin API called by the control plane | External auth |
| 4 | Minimal patches | Change source only when no extension point works, and upstream it quickly | Same |

**Versions and merges**:

- Pin versions and pull images by version number, never latest.
- Before upgrading, run your own regression suite: interface contract, error semantics, metering definitions, fallback paths, custom routing strategy.
- LiteLLM moves fast, so review upstream monthly; Higress, as the alternative, gets a capability-gap review every six months.
- Keep a "self-built vs upstream" parity table: once upstream supports a capability, delete your implementation and switch back.

**Licences**: LiteLLM is MIT except the `enterprise/` directory, so confirm you don't depend on it before commercial use. Higress is Apache-2.0.

**Build in phases, always with one gateway**:

| Phase | Gateway | Build yourself |
|---|---|---|
| Start (P0–P1) | LiteLLM as the only gateway, behind an L4 load balancer | Control plane: tenants, model catalogue and releases, metering and billing, portal, operating capabilities |
| Scale (P2–P3) | Still LiteLLM alone, scaled horizontally | A custom routing strategy that picks replicas from engine queue and KV-cache metrics |
| Only if necessary | Switch wholly to Higress, or build a gateway data plane; a replacement, never an addition | The control plane stays; only the gateway it drives changes |

**Don't rewrite both projects from their designs**: protocol adaptation, streaming, retries and fallbacks, and token counting have the most edge cases and no differentiation. A rewrite reaches a demo fast,
but streaming interruptions, cancellation and metering reconciliation keep failing in production. AI-assisted coding pays off more in the control plane, where the work follows enterprise processes.

In one line: **one gateway (LiteLLM), a self-built control plane, connected only through extension points.**

## References

- Higress project and AI plugin catalogue: <https://github.com/higress-group/higress> (`plugins/wasm-go/extensions`)
- Higress AI gateway: <https://higress.cn/en/ai-gateway>
- Gateway API Inference Extension implementations: <https://gateway-api-inference-extension.sigs.k8s.io/implementations/gateways/>
- LiteLLM documentation: <https://docs.litellm.ai/>
