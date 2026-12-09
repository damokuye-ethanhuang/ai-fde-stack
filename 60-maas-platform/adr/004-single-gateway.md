# ADR-004: One gateway on the request path

**English** · [简体中文](004-single-gateway.zh-CN.md)

- **Status**: proposed
- **Date**: 2026-12
- **Context**: LiteLLM and Higress can both act as an AI gateway and overlap heavily; the first design chained an edge gateway in front of LiteLLM

## Context

Two gateways in series look like a clean split: the front handles traffic and security, the back handles tenants and billing. In operation it causes these problems:

- **Duplicated capabilities**: both sides have rate limits, auth, fallback and token counting. Without a strict split, both do it, thresholds fight, bills don't reconcile, and nobody can say who switched what.
- **One more hop to debug**: every hop adds a log, a set of timeouts and a place where errors can be swallowed. The operating lesson "a hop without logs is where debugging time goes" applies directly.
- **Cancellation and timeouts must cross every hop**: when a client disconnects, each hop has to pass the cancellation on, or the engine keeps generating and wastes compute.
- **Latency and failure points**: one more hop means more latency budget and one more component to make highly available.
- **Changes need coordination**: renaming a model, adding a route or tuning a limit often means releasing both gateways together.

## Decision

**There is one L7 gateway on the request path: LiteLLM.** Higress is a capability reference and an alternative, never chained with LiteLLM.

| Capability the edge gateway used to own | Owner now |
|---|---|
| TCP forwarding, TLS termination | An L4 load balancer the enterprise already has (SLB / F5 / MetalLB): forwards only, never parses HTTP or applies policy. LiteLLM can also terminate TLS itself |
| IP allow-list, path allow-list, request size limit | The LiteLLM entry, through official extension points (custom auth, middleware) |
| Coarse global limit | LiteLLM's global concurrency cap plus the L4 load balancer's connection cap |
| WAF, CC protection | The enterprise's existing perimeter security, shared company-wide; not deployed again inside MaaS |
| Content safety | LiteLLM's guardrail framework, calling a moderation service |
| MCP tool hosting | LiteLLM's MCP gateway |
| Picking replicas by queue and KV cache | LiteLLM routing strategies; a custom routing strategy when engine metrics are needed, with no extra proxy behind the gateway |

The test: **any component that does auth, rate limiting, metering, routing or fallback is a gateway, and the request path has exactly one.**
An L4 load balancer only forwards TCP, and an engine's internal scheduler only queues among one model's replicas; neither is a gateway.

## Alternatives

| Option | Why not |
|---|---|
| Higress → LiteLLM in series | All the problems above |
| Higress as the only gateway | Better performance and plugins, but budgets, money-based billing and tenant management must be built in the control plane, and those are the core of MaaS and the most expensive to build. Reconsider when inference is mostly self-hosted and billing is simple |
| A self-built gateway | Protocol adaptation, streaming, retries and metering have many edge cases and no differentiation |

## Consequences

**Benefits**

- Every capability has one owner by construction; no ownership agreement is needed.
- A request has one gateway log, so tracing by request id is faster.
- Cancellation, timeouts and error semantics are implemented in one place.

**Costs**

- LiteLLM's per-replica throughput is limited; it scales horizontally, and capacity planning has to include the gateway.
- There is no off-the-shelf conformant implementation for inference-aware replica picking; it is written as a LiteLLM custom routing strategy and regression-tested on every upgrade.
- Edge security relies on the enterprise's existing perimeter; where there is none, add it before exposing the platform.

**Revisit when**

- The gateway becomes a bottleneck that horizontal scaling cannot fix.
- The business moves to mostly self-hosted inference with simple billing, making Higress as the only gateway cheaper overall.
- Switching gateways is a **replacement**, never an addition: the request path always has exactly one gateway.
