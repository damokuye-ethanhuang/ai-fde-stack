# ADR-001: LiteLLM as the model gateway; custom code only in plugins and the control plane

**English** · [简体中文](001-litellm-as-gateway.zh-CN.md)

- **Status**: proposed
- **Date**: 2026-12
- **Context**: one model entry point shared by many business units; an HA LiteLLM deployment already exists on Huawei Cloud ([LiteLLM HA deployment](../../30-deploy/litellm-ha/README.md))

## Context

What a model gateway must do is well understood: an OpenAI-compatible API, adapters for many vendors,
tenant / app keys, budgets and RPM / TPM, routing, retries, fallback, cooldown, usage records. The needs
are much the same in every enterprise, and open-source gateways already cover most of them.

Options:

| Option | Coverage | Risk |
|---|---|---|
| Build (Go / Python) | Exact fit | Protocol differences across dozens of vendors, streaming details and token counting become a permanent maintenance load |
| LiteLLM Proxy | API, adapters, tenants, budgets, limits, routing, fallback all present | Some advanced features are enterprise-only; fast release cadence, versions must be pinned |
| Generic API gateway + plugins (e.g. Envoy AI Gateway, Higress) | Strong at the edge | Model semantics such as tenant budgets and per-token billing must be added |

## Decision

**The data plane is LiteLLM Proxy, pinned to an exact version.** Custom code appears in two places only:

1. **LiteLLM plugins (callbacks / hooks)**: SLA tier resolution, audit logs, error sanitisation,
   per-tenant fallback constraints (e.g. "no external models").
2. **Control plane**: model registry, release pipeline, converging tenant declarations, billing. Not on
   the request path.

LiteLLM is the only gateway on the request path; no edge gateway is chained in front. TLS terminates at an L4 load balancer, IP and path allow-lists go through LiteLLM extension points, and WAF is the enterprise's existing perimeter security ([ADR-004](004-single-gateway.md)).

Each piece of custom code adds a line to this ADR's appendix: what it does, why LiteLLM cannot, and
which release might make it native (at which point the custom code is deleted).

## Consequences

**Benefits**

- The first usable version takes weeks, not quarters; vendor adapters arrive with upstream upgrades.
- The data model for tenants, keys and budgets exists, and so does an admin UI.

**Costs**

- Upstream's release cadence sets the pace: upgrades need regression testing, see the upgrade procedure
  in [LiteLLM HA deployment](../../30-deploy/litellm-ha/README.md).
- A Python gateway has limited per-replica throughput; high concurrency means horizontal scaling, and the
  gateway's own CPU cost counts toward platform cost.
- Some capabilities (fine-grained permissions beyond SSO, some audit features) may be enterprise-only;
  buy or build has to be evaluated.

**Revisit when**

- Gateway CPU cost exceeds 5% of total platform cost; or
- Two or more core needs can only be met by patching LiteLLM's source.
