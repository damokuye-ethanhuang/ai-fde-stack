# One MaaS for internal and external customers: gateway-domain layers and change scope

**English** · [简体中文](gateway-scope.zh-CN.md)

[Back to overview](README.md) · [LiteLLM source and docs analysis](litellm-analysis.md) · [Compliance architecture](compliance.md)

> Status: review draft. This document only settles the change scope, what each layer does and what problem each change solves. **It does not start implementation.**
> No concrete thresholds are given; they are set during load testing and go-live acceptance for the actual environment.

## 1. Business goals

The platform is built by the company's internal IT, and one platform carries three kinds of business:

| Business | Served | The platform must |
|---|---|---|
| Internal service | Business units and lines across the group | Be stable and support chargeback; internal SLAs always come first |
| External sales | External enterprise customers | Provide billing-grade metering, contract pricing, tenant isolation, external security and compliance |
| Off-peak monetisation | Price-sensitive customers with relaxed latency needs | Sell idle self-built capacity at night and weekends at a discount, and take it back at any time when internal load rises |

So this round **builds the platform right first**: the capabilities that external sales and off-peak operation rely on (tenant classes, metering events, error codes, admission control) are in the design from day one,
rather than reworked when external sales start.

## 2. Scope and principles

**What we may change and control**, called the "gateway domain" below, is the LiteLLM application itself plus what it directly depends on:

- Cloud services: load balancers, networking, secrets, object storage, managed monitoring
- Cluster components: node pools, autoscaling, probes, network policy, certificates, secret sync, observability collection, GitOps
- PostgreSQL
- Redis

**Out of scope**: business applications, the self-built control plane, inference engines and pools, model weights, enterprise perimeter security (WAF and the like).
For these we only define interface agreements (section 7); we do not change them.

**Principles**:

1. **Do not change LiteLLM source.** Prefer configuration over extension points, and extension points over patches (see [application architecture · build strategy](app-architecture.md#7-build-strategy-open-source-as-the-engine-a-self-built-control-plane)).
2. **One gateway.** LiteLLM is the only L7 gateway on the request path ([ADR-004](adr/004-single-gateway.md)).
3. **Stateless gateway, external state.** All state lives in PostgreSQL and Redis; gateway replicas can be replaced at any time.
4. **Every change must map to a problem it solves.** A change that cannot say what it solves is not made.
5. **Commercial capabilities come first.** Even before external access opens, tenant classes, metering events and error codes are designed to external standards, so later it is a switch, not a restructuring.

## 3. Layers at a glance

| Layer | Components | Does | Does not |
|---|---|---|---|
| L5 Interface contracts | Northbound API, management API, southbound spec | Defines what the gateway domain promises and what it requires of others | Change systems outside the scope |
| L4 Extensions | Our code, attached only to official LiteLLM extension points | Enterprise-specific logic: auth, metering, error attribution, routing, guardrails | Change the LiteLLM core, or run control-plane business flows |
| L3 Gateway runtime | LiteLLM version, configuration, deployment shape | Makes the open-source features run our way: routing, fallback, timeouts, no content stored | Write code |
| L2 Data | PostgreSQL, Redis | Holds all state: configuration, usage records, rate-limit counters, cache | Serve reporting and analytical queries |
| L1 Cluster platform | Kubernetes and platform components | Scheduling, autoscaling, graceful rollout, network isolation, secret and config delivery, collection | Know about tenants or models |
| L0 Cloud infrastructure | Load balancers, networking, key service, object storage, managed monitoring | Provides entry, isolation, key custody and long-term storage | Apply any L7 policy |

The LiteLLM code changes (L3 and L4) are the focus of this document and get their own section 5. Observability, security, change and drills are cross-cutting; see section 6.

## 4. Changes by layer

### L0 Cloud infrastructure

**Job**: bring traffic in, keep networks isolated, keep keys and long-term data in custody.

| Change | Problem it solves | Phase |
|---|---|---|
| One L4 load balancer for the internal entry and one for the public entry: the internal entry serves internal business; the public entry sits behind enterprise perimeter security and serves only external customers | Internal and external traffic share an entry and cannot be limited or audited separately; the public attack surface is too large | P2 (before external) |
| L4 load balancers forward TCP only (optional TLS offload), with health checks on the gateway readiness probe | An L4 balancer applying L7 policy is a second gateway; a health check on the wrong target keeps dead replicas in traffic | P0 |
| Set the load-balancer idle timeout for the longest streaming request, aligned with gateway and engine timeouts | Long streams are cut mid-way by the balancer; clients see a broken stream and no error is found | P0 |
| Keep the real client IP (Proxy Protocol or equivalent) | Otherwise the gateway sees only balancer addresses, and IP allowlists and per-source limits stop working | P0 |
| Network zoning: allow only "balancer → gateway" and "gateway → database, Redis, inference pools, external API egress" | Components besides the gateway can reach the database or inference pools directly, bypassing auth and metering | P0 |
| Fixed egress (NAT or egress proxy) for external model APIs | Providers need allowlists; without fixed egress there is no audit of what data left the intranet | P1 |
| Key custody: master key, provider API keys and database passwords in the cloud key service | Secrets in plain text in config files, Git or environment variables | P0 |
| Object storage for cold archives of usage records and audit logs | The usage table grows without bound and slows the database | P1 |
| Managed monitoring / logging for long-term metrics and logs | In-cluster retention is short; monthly reconciliation and post-incident reviews find no data | P1 |

### L1 Cluster platform

**Job**: gateway replicas can be scaled, replaced and drained at any time without the business noticing.

| Change | Problem it solves | Phase |
|---|---|---|
| Split the serving plane into two deployments, internal and external (same image, same config source, side by side, never in series); the external one exposes only `/v1/*` and sellable models | An external traffic spike takes down internal business; external callers reach admin APIs and internal models | P2 (before external) |
| A dedicated CPU node pool for the gateway, isolated from GPU pools | Gateway and inference compete for resources; GPU node maintenance takes the gateway with it | P0 |
| Spread replicas across nodes and zones, with a PodDisruptionBudget | Node maintenance or a single-zone failure takes all gateway replicas down | P0 |
| Graceful shutdown: leave readiness first, then wait for in-flight streams; the termination grace period covers the longest stream | Rolling releases cut streams, so every release is a small incident ([lesson 9](operations.md#lesson-9-changes-outnumber-failures)) | P0 |
| Split probe roles: liveness checks only the process; readiness checks dependencies such as the database and Redis | A dependency failure makes processes restart repeatedly and widens the incident | P0 |
| Autoscale on in-flight requests or concurrent connections (custom metric) instead of CPU | With long streaming connections, CPU stays low while connections are full, so CPU-based scaling never triggers | P1 |
| NetworkPolicy enforces the L0 zoning at pod level | Other workloads in the cluster can reach the database and inference services directly | P1 |
| A secret-sync component (such as External Secrets) syncs from the cloud key service into the cluster | Key rotation needs manual edits in several places and something gets missed | P1 |
| Certificate management (such as cert-manager) for gateway TLS termination or mTLS to backends | An expired certificate causes a full outage, with no alert beforehand | P1 |
| Observability collection: Prometheus scrapes gateway metrics, an OTel Collector gathers traces, logs carry metadata only | Without unified collection, "which hop failed" cannot be answered ([lesson 1](operations.md#lesson-1-a-hop-without-logs-is-where-debugging-time-goes)) | P0 |
| GitOps delivers gateway configuration and manifests | Configuration changes cannot be traced or rolled back | P0 |

### L2 Data

**Job**: hold all state, and make sure the gateway behaves in a pre-decided way when the database or Redis fails.

**PostgreSQL**

| Change | Problem it solves | Phase |
|---|---|---|
| Separate two kinds of data: configuration (tenants, keys, model permissions; read-heavy) and records (usage; append-only, high volume) | Managed together, the bloated record tables slow configuration queries | P0 (design) |
| Billing-grade metering: usage events carry an idempotency key and flow through a message queue into the metering pipeline; external customer detail is kept for the contract period | Lost or duplicated charges when billing externally, or no evidence available | P1 (design early), P2 live |
| Partition usage records by time; archive to object storage or sync to the warehouse regularly | Tables grow without bound; queries and backups get slower | P1 |
| Reporting and reconciliation queries use a read replica or the warehouse, never the primary | Admin and reconciliation queries contend with gateway writes on the primary | P1 |
| Connection pooling (such as PgBouncer) | Database connections grow linearly with gateway replicas and run out | P1 |
| Primary/standby HA; allow cached keys when the database is unavailable; rehearse failover | Every request fails during failover, or the behaviour is unknown | P0 |
| Turn off automatic schema migration at gateway startup (`DISABLE_SCHEMA_UPDATE=true` on serving pods) and run migrations as a separate job in the release pipeline | Replicas race to migrate; a failed upgrade is hard to roll back | P0 |
| Backups and point-in-time recovery, with a rehearsed restore of the key table | Losing key data stops all business calls | P1 |

**Redis**

| Change | Problem it solves | Phase |
|---|---|---|
| Split by purpose: one instance for rate-limit counters and routing state (no eviction), another for response cache (evictable) | Cache pushes counters out of memory and rate limits silently stop working | P1 |
| Cache keys isolated per tenant | Tenants hit each other's cache, leaking data | P1 (must be done before enabling cache) |
| Primary/standby HA; decide the behaviour when Redis is down: by default each replica limits on its own (the total limit grows by the replica count); external traffic turns on `fail_closed_rate_limit_enforcement` to reject instead; rehearse and alert on both | Rate-limit behaviour during an outage is unknown, or nobody knows limits have multiplied | P0 |
| Monitor Redis latency | Redis is on every request's hot path; when it slows, time to first token rises directly | P0 |

### L3 Gateway runtime

**Job**: no code; make LiteLLM run our way through version, configuration and deployment shape only.

| Change | Problem it solves | Phase |
|---|---|---|
| Pin the version, mirror the image to the internal registry, run the regression suite before upgrading | Following `latest` changes behaviour without anyone knowing | P0 |
| Deploy serving and management separately: split background jobs with native `LITELLM_JOB_ROLE` (`worker` runs jobs, `serving` only handles requests); the serving plane exposes only `/v1/*`, and the admin UI and API are internal only | Admin actions and background jobs affect business traffic; admin APIs are exposed on the business network | P1 |
| Layered timeouts: connect, first token, total, aligned with load balancers and engines | Inconsistent timeouts make 504 and 499 impossible to attribute ([lesson 2](operations.md#lesson-2-separate-platform-faults-from-client-behaviour)) | P0 |
| Routing and fallback settings: retry counts, deployment cooldown, fallback chains, context-length fallback | One backend failure spreads into a full outage, or the fallback chain never actually worked ([lesson 4](operations.md#lesson-4-an-unrehearsed-fallback-does-not-exist)) | P0 |
| No content stored; errors sanitised | Prompts and answers reach logs and the database, a compliance risk; upstream errors leak intranet addresses to customers | P0 |
| Two configuration paths: models and routing via Git and rolling release; tenants, keys and budgets via the management API | Frequent key provisioning is forced through releases, or rare high-risk model changes bypass review | P0 |
| State the batch interval for usage writes and include it in the metering definitions | Budgets and usage lag but nobody knows by how much, so reconciliation shows unexplained gaps | P1 |

### L4 Extensions

**Job**: all enterprise-specific logic lives here, attached only to official LiteLLM extension points. The hooks, configuration conventions and error-code design are in [section 5](#5-focus-litellm-code-changes). Each extension is packaged on its own, unit-tested, and runs a compatibility regression on every LiteLLM upgrade.

| Change | Extension point | Problem it solves | Phase |
|---|---|---|---|
| Entry checks: IP allowlist, path allowlist, request size limit. Note that `max_request_size_mb` is **not enforced** in OSS, so request size must be checked ourselves | Custom auth / middleware | With one gateway, the checks the old edge layer did need a home; scanner traffic must be stopped before routing and metering | P0 |
| Enterprise identity (SSO / JWT) | Custom auth | Only platform keys work; no link to the enterprise identity system | P1 |
| Push usage events to our own metering pipeline with request ID and error-attribution fields | Callback | Billing from the built-in usage table alone cannot be reconciled with provider bills and GPU cost ([lesson 10](operations.md#lesson-10-compliance-shapes-metering)) | P1 |
| Error attribution: tag every failed request as client, gateway, upstream or engine, and emit a uniform error body | Failure callback / hook | Customers can't read errors and file tickets; the platform can't tell whose problem it is ([lesson 3](operations.md#lesson-3-tier-error-codes-so-customers-can-self-serve)) | P1 |
| Cancellation and waste metering: record tokens already generated when the client disconnects | Callback | No idea how much compute client disconnects waste ([lesson 6](operations.md#lesson-6-cancellation-must-reach-the-engine-hop-by-hop)) | P2 |
| Response-header allowlist and egress filtering | Hook | Response headers leak internal topology | P0 |
| Content-safety guardrails connected to a moderation service | Guardrail | No moderation of input or output | P2 |
| Inference-aware replica choice: pick replicas from engine queue and KV-cache metrics | Custom routing | Round-robin piles long requests onto one replica, making time to first token jitter | P3 |

**Decide extension failure behaviour in advance**: auth extensions reject the request on error (fail-closed); metering and observability extensions only log and alert, and let the request through (fail-open).
A failure in the latter must never take down the main path.

### L5 Interface contracts

**Job**: what the gateway domain promises and requires. No code in this layer; the output is documents and contract tests.

| Contract | Counterparty | Content | Existing design |
|---|---|---|---|
| Northbound | Business applications | OpenAI-compatible API, error semantics, response-header allowlist, request ID | [Architecture · northbound](architecture.md#northbound-what-the-business-calls) |
| Management | Self-built control plane | Idempotent management API calls, converge to declared state, change audit | [Architecture · admin](architecture.md#admin-control-plane--gateway) |
| Southbound | Inference services, external APIs | Health checks, usage, metrics, request-ID propagation, cancellation | [Architecture · southbound](architecture.md#southbound-what-a-backend-must-provide) |

Change: write a **contract test** suite for each of the three contracts, used as the regression gate for LiteLLM upgrades and extension changes. It solves the problem of interface behaviour changing silently after an upgrade and being found only when the business breaks. Phase P0.

## 5. Focus: LiteLLM code changes

Not touching the core does not mean there is no code to write. Code to write and change in the gateway domain falls into two groups:

- **General changes**: hooks, `model_list` and other configuration, error codes and error bodies, image and tests (5.1 to 5.4, 5.10, 5.11);
- **Changes for the three businesses**: tenant classes and isolation, billing and pricing, off-peak operation, external security and compliance, model catalog and self-service (5.5 to 5.9).

Both groups use the same extension points, so they are designed together: for example, the error-code catalog includes codes that only external business needs, such as insufficient balance or off-peak preemption, from the start.

**First, see what LiteLLM already has.** Every item in this section was checked against LiteLLM 1.114.0 source and product docs; see [LiteLLM source and docs analysis](litellm-analysis.md).
Items fall into four kinds by implementation, marked in each item:

| Mark | Meaning |
|---|---|
| Native config | Already in LiteLLM OSS; configuration only |
| Enterprise | In LiteLLM but needs an enterprise licence; an alternative without a licence is given |
| Extension | We write it through official extension points |
| Outside gateway | Not in LiteLLM; done in the metering pipeline or control plane |

> Interface names and signatures were checked against LiteLLM upstream main as of 2026-12 (`litellm/integrations/custom_logger.py`, `litellm/proxy/_types.py`, `litellm/exceptions.py`).
> LiteLLM moves fast and signatures change; implementation always follows the source of the pinned version, backed by the signature tests in 5.11.

### 5.1 What changes and what does not

| Category | Content | Changed? |
|---|---|---|
| LiteLLM core | Router, provider adapters, proxy main flow, database schema | **No**. Read and upgrade only |
| Configuration | `model_list`, `router_settings`, `litellm_settings`, `general_settings` | Yes, following 5.3 |
| Extension code | Hook classes inheriting `CustomLogger`, the `custom_auth` function, guardrails, deployment filters | New, as a separate package |
| Error handling | Platform error-code catalog, error-mapping hook | New |
| Image | Official image (pinned digest) + extension package + configuration | New build flow |
| Tests | Signature checks, contract tests, config validation | New |

Extension code lives in its own repository, suggested layout:

```
maas-gateway-ext/
  maas_ext/
    auth/entry.py          # custom_auth: enterprise identity, IP allowlist, path allowlist
    hooks/request.py       # request preprocessing: request ID, SLA tier, parameter rules
    hooks/errors.py        # error mapping: LiteLLM exception → platform error code
    hooks/headers.py       # response-header injection
    callbacks/metering.py  # request-level success / failure events → metering pipeline
    callbacks/attempts.py  # every deployment-level attempt → hop attribution and metrics
    routing/filter.py      # filter candidate replicas by engine metrics
    errors/catalog.yaml    # platform error-code catalog (single source)
  config/
    base.yaml              # router / litellm / general settings
    models/<logical>.yaml  # one file per logical model
    env/{dev,staging,prod}.yaml
  tests/
    signature/             # overridden hooks still compatible with the base class
    contract/              # snapshots of northbound error bodies, headers, metering events
    config/                # model_list convention checks
  Dockerfile               # FROM official image@digest, install maas_ext, copy config
```

### 5.2 Hooks: where, what, and how to add and change them

Extension points a request passes, in execution order:

| Order | Extension point | When | What we put there | On error |
|---|---|---|---|---|
| 1 | `general_settings.custom_auth` (`async def user_api_key_auth(request, api_key)`, returns `UserAPIKeyAuth`) | First, on every request | Enterprise SSO / JWT validation, IP and path allowlists, request size check. Also turn on `custom_auth_run_common_checks` so built-in budget and model-permission checks still apply | Reject (fail-closed) |
| 2 | `async_pre_call_hook(user_api_key_dict, cache, data, call_type)` | After auth, before routing | Create or pass through the request ID; write routing tags by `tenant_class` and SLA tier; normalise parameters, for example clip `max_tokens` above the limit; off-peak admission (see 5.7). Return the modified `data`, or raise to reject | Normalisation and admission reject; enrichment passes |
| 3 | `async_moderation_hook` or a `CustomGuardrail` | In parallel with the model call, or before / after it | Content moderation | Set by compliance requirements |
| 4 | `async_filter_deployments(model, healthy_deployments, …)` | Before the router picks a deployment | Remove overloaded replicas by engine metrics (queue depth, KV-cache usage), then let the built-in strategy pick | Pass: return candidates unchanged |
| 5 | `async_pre_call_deployment_hook(kwargs, call_type)` | Deployment chosen, before sending | Add headers for the chosen backend, for example propagate the request ID to the inference service | Pass |
| 6 | `async_post_call_success_deployment_hook` / `async_post_call_failure_deployment_hook` | On **every attempt**, including each retry and fallback hop (with `fallback_depth`) | Hop attribution: which deployment, which hop, what exception; deployment-level metrics | Pass, record only |
| 7 | `async_post_call_streaming_iterator_hook` | Each streaming chunk | Measure time to first token; filter streaming output (only when truly needed) | Pass; this is the most performance-sensitive point |
| 8 | `async_post_call_failure_hook(request_data, original_exception, user_api_key_dict, …)` | Request-level failure; auth failures pass here too | **Error-code mapping**: return an `HTTPException` to rewrite the error sent to the client (see 5.4) | Pass: returning `None` keeps the original error |
| 9 | `async_post_call_success_hook` | Request-level success | Usually unused; only to rewrite successful responses | Pass |
| 10 | `async_post_call_response_headers_hook` | On success and failure | Add platform headers: request ID, platform error code, remaining rate limit | Pass |
| 11 | `async_log_success_event` / `async_log_failure_event` | Asynchronously after the request, once per request | Push metering events to our pipeline; `async_logging_hook` for log redaction | Pass; must never block the request |
| 12 | `async_log_audit_log_event` | When an admin action produces an audit record | Forward admin audit records | Pass |
| — | `async_filter_listed_models` | Model-listing endpoints (`/v1/models` and others) | Filter the catalog per tenant so external customers cannot see internal models (see 5.9) | Reject: return an empty list on error, never more |

**Rules for adding a hook**

1. One class, one job: create a `CustomLogger` subclass that overrides only the methods it needs. No single handler doing everything, or every change needs a full regression.
2. Register through configuration: hook classes go in `litellm_settings.callbacks`, `custom_auth` in `general_settings.custom_auth`, both referenced as "module.object".
   When several callbacks implement the same hook, verify execution order and how results combine on the pinned version and put it into contract tests; do not assume.
3. No blocking I/O on the hot path: auth, request preprocessing, deployment filtering and streaming hooks sit on every request's critical path. Calls to external services need timeouts and a local cache.
4. Failure behaviour lives in code: auth and request-normalisation hooks reject on error; metering and observability hooks only log and alert. LiteLLM treats some hook exceptions as non-blocking, but do not rely on that; catch exceptions yourself.
5. Public interfaces only: no calls to underscore-prefixed internals, no monkey patching.

**Rules for changing an existing hook**

1. Behaviour changes sit behind a switch: put new logic behind a configuration item, enable it on one replica first, then everywhere.
2. Signature compatibility: base-class methods gain parameters, for example the deployment-level failure hook later gained `fallback_depth`. Keep `**kwargs` when overriding, and use signature tests to catch changes on upgrade.
3. When a change affects external behaviour (error body, headers, metering fields), update the contract-test snapshots and say so in the change notes.

**Problems these hooks solve**: the old edge checks have a home with one gateway (1); SLA tier and request ID run through the whole path (2, 5); every hop of a fallback chain can be attributed (6);
customers see errors they can act on themselves (8); metering can be reconciled with provider bills and GPU cost (11).

### 5.3 `model_list` and configuration conventions

**Naming**

- `model_name` is the external logical name: lowercase, "family-size-variant", for example `qwen3-8b`. No provider, engine, date or version in the logical name.
  To switch versions, attach several deployments under the same logical name and shift weights; the logical name stays the same.
- `model_info.id` is the deployment's unique ID, **always set explicitly**, as "logical-pool-index", for example `qwen3-8b-gold-01`. Logs, cooldown records, canary weights and rollbacks all line up on this ID.

**Required fields for every deployment**

| Field | Convention | If missing |
|---|---|---|
| `litellm_params.model` | `<provider prefix>/<actual model>` | Cannot route |
| `litellm_params.api_base` | In-cluster address of the inference service; the provider address for external APIs | — |
| `litellm_params.api_key` | Only `os.environ/<VAR>`, injected by secret sync | Plain-text secrets in Git |
| `litellm_params.timeout` / `stream_timeout` | Aligned with load balancer and engine timeouts | Inconsistent timeouts; 504 and 499 cannot be attributed |
| `litellm_params.rpm` / `tpm` | Deployment capacity, from load tests | The router overruns the backend |
| `litellm_params.tags` | SLA tier and pool, such as `gold`, `pool-interactive`, `pool-offpeak`; add `sellable` to deployments that may be sold | Tier routing fails; dedicated internal capacity is taken by external traffic |
| `litellm_params.weight` / `order` | Canary weight and primary/standby priority | Canary and rollback only by editing the deployment list |
| `model_info.mode` | `chat` / `embedding` and so on | Health checks hit the wrong endpoint |
| `model_info.max_input_tokens` / `max_output_tokens` | Match the engine's context settings | No early fallback on over-long context |
| `model_info.input_cost_per_token` / `output_cost_per_token` | The **cost price**: internal settlement price for self-hosted models, provider price for external models. External selling prices live in the price book, not here (see 5.6) | Cost recorded as zero; margin accounting is wrong |
| Custom `model_info` fields | For example owner and release state (canary / GA) | Nobody to call when it breaks |

**Rules**

1. One file per logical model (`config/models/<logical>.yaml`), generated and edited by the release pipeline; people do not edit production configuration directly.
2. Git is the source of truth for models: turn off `store_model_in_db`, and don't allow ad-hoc models in the admin UI, so there are never two truths.
3. No wildcard routing (`*`) in production, or every model of a provider is exposed.
4. Fallback chains only point to equal or lower cost and compliance levels; external APIs are open only to authorised tenants. Context fallback (`context_window_fallbacks`) points to the long-context pool.
5. Missing price, context window, timeout or ID fails config validation.

**Conventions for other configuration sections**

| Section | Must be explicit | Problem solved |
|---|---|---|
| `router_settings` | `routing_strategy`; retries per exception type (`retry_policy`: no retry for bad parameters or auth errors, retry for timeouts and unavailability); `allowed_fails` and `cooldown_time`; `enable_pre_call_checks` (context-window precheck); `enable_tag_filtering`; `fallbacks` | Useless retries amplify failures; bad deployments are removed too late |
| `general_settings` | `master_key` from the environment; `custom_auth`; `max_request_size_mb`; `global_max_parallel_requests`; `cancel_on_disconnect`; `allow_requests_on_db_unavailable`; `store_model_in_db: false`; `background_health_checks` | Entry checks, global backstop, cancellation, behaviour when the database fails |
| `litellm_settings` | `callbacks`; `turn_off_message_logging: true`; `request_timeout` | Hook registration, no content stored |

Example (all values are placeholders; real values come from load tests and acceptance):

```yaml
- model_name: qwen3-8b
  litellm_params:
    model: hosted_vllm/Qwen/Qwen3-8B
    api_base: http://qwen3-8b-gold.inference.svc:8000/v1
    api_key: os.environ/QWEN3_8B_KEY
    timeout: <total timeout>
    stream_timeout: <first-token timeout>
    rpm: <load-tested capacity>
    tpm: <load-tested capacity>
    tags: [gold, pool-interactive]
    weight: 1
  model_info:
    id: qwen3-8b-gold-01
    mode: chat
    max_input_tokens: <engine context>
    max_output_tokens: <output limit>
    input_cost_per_token: <internal settlement price>
    output_cost_per_token: <internal settlement price>
    owner: <owning team>
    release_state: ga
```

### 5.4 Error codes and error bodies

**Problem**: LiteLLM maps upstream errors to OpenAI-style exceptions (`AuthenticationError`, `RateLimitError`, `ContextWindowExceededError`, `ServiceUnavailableError`, `Timeout` and others)
and returns them as `{message, type, param, code}`. Used as is, there are four problems:

- `message` may carry raw upstream text, such as intranet addresses or provider error messages;
- `code` is mostly just the HTTP status, so customers can't tell whether the problem is theirs or the platform's;
- the error body has no request ID, so a ticket can't say which request failed;
- some mappings mislead customers: an **upstream credential error** is also an authentication exception, and returning it as 401 makes customers think their own key is wrong.

**Platform error body**: keep the OpenAI-compatible shell so existing SDKs still parse it, and add one platform field:

```json
{
  "error": {
    "message": "The tenant's token quota for this minute is used up; retry after the time given in Retry-After",
    "type": "rate_limit_error",
    "param": null,
    "code": "MAAS_QUOTA_TPM_EXCEEDED",
    "maas": {
      "request_id": "<request ID>",
      "segment": "gateway",
      "retryable": true,
      "doc": "<error-code docs URL>#MAAS_QUOTA_TPM_EXCEEDED"
    }
  }
}
```

Codes take the form `MAAS_<DOMAIN>_<REASON>`, with domains `AUTH`, `QUOTA`, `BUDGET`, `MODEL`, `REQUEST`, `CONTENT`, `UPSTREAM`, `ENGINE`, `GATEWAY`, `CLIENT`.
`segment` is one of `client`, `gateway`, `upstream`, `engine`, matching "find the hop first" in the [operating lessons](operations.md).

**Mapping table** (first version of the catalog `errors/catalog.yaml`):

| LiteLLM exception / case | External status | Platform code | Segment | Retryable | What the customer does |
|---|---|---|---|---|---|
| `AuthenticationError`: caller key invalid | 401 | `MAAS_AUTH_INVALID_KEY` | client | No | Check the key |
| `DeploymentCredentialAuthenticationError`: platform-to-upstream credential error | **503** | `MAAS_UPSTREAM_CREDENTIAL` | upstream | Yes | Nothing; the platform is alerted. **Never return 401** |
| `PermissionDeniedError`: tenant may not use the model | 403 | `MAAS_MODEL_NOT_ALLOWED` | client | No | Request model access |
| `NotFoundError`: logical model does not exist | 404 | `MAAS_MODEL_NOT_FOUND` | client | No | Check the model catalog |
| `RateLimitError`, `category = litellm_rate_limit` | 429 | `MAAS_QUOTA_RPM_EXCEEDED` / `MAAS_QUOTA_TPM_EXCEEDED` | gateway | Yes | Back off per `Retry-After` |
| `BudgetExceededError` | 429 | `MAAS_BUDGET_EXCEEDED` | gateway | No | Contact the tenant admin; the budget does not reset by itself |
| `RateLimitError`, `category = vendor_rate_limit`, all fallbacks failed | 503 | `MAAS_UPSTREAM_SATURATED` | upstream | Yes | Exponential backoff |
| `ContextWindowExceededError`, no long-context fallback | 400 | `MAAS_REQUEST_CONTEXT_TOO_LONG` | client | No | Shorten input or use a long-context model |
| `ContentPolicyViolationError` | 400 | `MAAS_CONTENT_BLOCKED` | client | No | Change the input |
| `BadRequestError` / `UnsupportedParamsError` | 400 | `MAAS_REQUEST_INVALID_PARAM` | client | No | Fix the parameter named in `param` |
| `Timeout` | 504 | `MAAS_UPSTREAM_TIMEOUT` | engine / upstream | Yes | Shorten output or use batch |
| `ServiceUnavailableError` / `InternalServerError` / `APIConnectionError`, fallbacks exhausted | 503 | `MAAS_ENGINE_UNAVAILABLE` | engine | Yes | Exponential backoff |
| Prepaid balance insufficient | 402 or 429 (fix one in external docs) | `MAAS_BALANCE_INSUFFICIENT` | client | No | Top up |
| Off-peak admission refused (internal load rising) | 503 | `MAAS_CAPACITY_PREEMPTED` | gateway | Yes | Retry later per `Retry-After`, or use batch |
| Off-peak plan called outside the off-peak window | 403 | `MAAS_OFFPEAK_WINDOW_CLOSED` | client | No | Call within the window, or switch plans |
| Client disconnected | 499 (logs only) | `MAAS_CLIENT_CLOSED` | client | — | — |
| Any unrecognised exception | 500 | `MAAS_GATEWAY_INTERNAL` | gateway | Yes | File a ticket with the request ID |

**Implementation**

1. Map from LiteLLM's native structured fields first: gateway `error.type` (such as `budget_exceeded`, `throttling_error`, `key_model_access_denied`), `RateLimitError.category` and the status code; never parse error text. Also turn on `include_call_id_in_error_body` and turn off `expose_router_debug_in_errors` (native config). In `async_post_call_failure_hook`, look up the catalog from these fields and return an `HTTPException` to rewrite the error body. Auth failures pass through this hook too, so entry and auth errors are handled the same way.
2. The deployment-level failure hook records "original exception → platform code → hop" for the attribution dashboard. The request-level hook only decides what the customer finally sees.
3. `message` only carries text from the catalog; raw upstream text goes only to logs, linked by request ID.
4. 429 and 503 carry `Retry-After`; the platform code also goes into a response header (step 10 in 5.2), so gateway and client logs can be counted by code.
5. The catalog is a versioned file, and the external error-code docs are generated from it. Codes are only ever added: old codes are never reused and existing meanings never change.
6. Fix the final JSON shape of the error body (how LiteLLM serialises the `HTTPException`) with contract tests on the pinned version.

**Problems solved**: customers act on error codes themselves and tickets go down ([lesson 3](operations.md#lesson-3-tier-error-codes-so-customers-can-self-serve));
the platform assigns responsibility by `segment` ([lesson 2](operations.md#lesson-2-separate-platform-faults-from-client-behaviour)); intranet details never leak.

### 5.5 Tenant classes and isolation: internal, external and off-peak on one platform

**Problem**: one platform serves the group, paying external customers and off-peak discount customers. Without managing the three separately, external traffic squeezes internal business, external customers see internal models, and billing definitions get mixed.

**Tenant model**: LiteLLM's Organization level is **Enterprise**; in OSS the team is the top level. So there are two options:

| Platform concept | OSS (default) | With an enterprise licence |
|---|---|---|
| Contracting entity | Team (one per internal business unit; one per external customer) | Organization |
| Tenant | Team (same; flat hierarchy) | Team (the customer's department or project) |
| Application | Virtual key | Virtual key |

The OSS cost is that external customers have no "customer → department" rollup; the metering pipeline rolls up by contracting entity instead.
LiteLLM's Customer Management targets the case where our application serves end customers, has quantity limits in OSS, and is not used when selling directly to companies.

Every team's metadata carries `tenant_class`: `internal`, `external`, `external-offpeak` or `trial`.
Routing, limits, pricing and error handling all branch on this field. Note that setting `tags` and similar fields on keys through the management API is Enterprise, so our `async_pre_call_hook` writes tier tags into the request by `tenant_class` rather than storing them on keys (extension).

**Isolation**:

| Dimension | Approach | Extension point or config |
|---|---|---|
| Visible models | External customers see and call only models marked sellable | Model access groups; `async_filter_listed_models` filters `/v1/models` |
| Compute | Internal gold tier has a dedicated pool; external and off-peak traffic only reaches shared and off-peak pools | Deployment `tags` plus tier routing |
| Priority | Under pressure, limit off-peak first, then ordinary external, and internal last | `async_pre_call_hook` reads pool load for admission (see 5.7) |
| Network entry | Separate internal and public entries (see L0) | Two L4 load balancers |
| Data | No content stored for any tenant; external usage and audit data kept separately for contracts and reconciliation | `turn_off_message_logging`; the metering pipeline partitions by `tenant_class` |

**Two serving deployments, still one gateway**: internal and external each get a LiteLLM serving deployment, from the same image and config source, sharing PostgreSQL and Redis.
They sit **side by side**, not in series: each request passes through only one. The external one exposes only `/v1/*` and sellable models; admin interfaces are never on the public network.

### 5.6 Billing and pricing: from cost allocation to external charging

**Problem**: internal chargeback tolerates approximation; external billing does not. LiteLLM prices per deployment (`input_cost_per_token` and so on), one price for every caller of a model,
while external sales need pricing by customer, contract and time; usage records must also be never lost, never duplicated, and provable.

**Design**: LiteLLM only **meters** (how many tokens each request used); **pricing** happens in our own metering pipeline.

| Step | Approach | Problem solved |
|---|---|---|
| Metering events | `async_log_success_event` / `async_log_failure_event` emit a standard event: request ID, contracting entity, tenant, application, logical model, deployment ID, input / output tokens, start and end time, status, platform error code, `tenant_class` | The built-in usage table lacks fields for billing and is not suited as external evidence |
| No loss, no duplicates | Events go to a local buffer or message queue first, then to the metering pipeline; the request ID is the idempotency key | Lost charges on gateway restart or pipeline failure; double charges on retry |
| Pricing | Two steps. First use native features: deployment cost price plus a uniform margin via `cost_margin_config` plus off-peak prices via `off_peak_pricing` (native config). Second, only once contract prices differ per customer, add a price book in the metering pipeline: contracting entity × logical model × time window → unit price (outside gateway) | Different prices for the same model by customer and time; avoids building a pricing system up front |
| Prepaid | Balance maps to the team's `max_budget`; on top-up the control plane raises the budget through the management API; turn on `fail_closed_budget_enforcement`; when the balance runs out, map native `budget_exceeded` to `MAAS_BALANCE_INSUFFICIENT` (native config + extension) | Calls continue after the balance runs out |
| Postpaid | Monthly invoices; the tenant budget acts as the credit limit | Postpaid usage runs out of control |
| Interruption rules | When a stream breaks mid-way, bill the tokens generated so far, as written in the contract; empty responses and platform errors are not billed | Billing disputes |
| Reconciliation and evidence | Keep metering detail for the contract period; reconcile monthly with provider bills and GPU cost; customers can look up detail by request ID | No evidence when a customer disputes a bill |

By default LiteLLM **reserves budget for the maximum possible cost of a request** before the call and replaces it with the actual cost afterwards, so concurrent requests cannot overdraw a budget (native config). With `fail_closed_budget_enforcement`, a request is rejected rather than allowed when Redis counters cannot be verified against the database. Batch submissions do not reserve for the whole job, so batch jobs need separate quota control.

### 5.7 Off-peak operation: selling spare capacity without hurting internal business

**Problem**: self-built compute is saturated by internal business during the day and largely idle at night and weekends. Idle capacity should be sold, but it must be recoverable when internal load rises.

| Capability | Approach | Extension point or config |
|---|---|---|
| Off-peak pool | The inference layer marks idle replicas as an off-peak (preemptible) pool; gateway deployments carry the `pool-offpeak` tag | Deployment `tags` |
| Off-peak quota | The control plane adjusts off-peak tenants' TPM and budgets through the management API on a schedule and from live load: up off-peak, down at peak | Management API (`/team/update`, `/key/update`) (outside gateway) |
| Admission | With an enterprise licence, prefer native `dynamic_rate_limiter_v3` with `priority_reservation`: three priorities for internal, external and off-peak; borrowing allowed when the pool is not saturated, guaranteed shares by priority when it is (Enterprise). Without a licence, `async_pre_call_hook` checks the target pool's load signals (queue depth, KV-cache usage); above the watermark it rejects off-peak requests with `MAAS_CAPACITY_PREEMPTED` and `Retry-After` | `async_pre_call_hook` |
| Off-peak price | `model_info.off_peak_pricing` on the deployment sets off-peak unit prices by UTC window (optionally by weekday). LiteLLM prices at request **completion time**, so a request crossing a window boundary is billed entirely at the completion-time price; this goes into the billing rules | Native config |
| Offline batch | Accept offline jobs through the batch API (`/v1/batches`, `/v1/files`), scheduled in off-peak windows and delivered by deadline | Batch API; scheduling in the control plane |
| Taking capacity back | When internal load rises, stop accepting new off-peak requests and let in-flight ones finish; pause batch jobs at checkpoints | Admission control + inference-layer preemption |

**Rule**: internal SLAs always come first. Off-peak error codes and SLAs are agreed separately in contracts and reported apart from internal business.

### 5.8 Security and compliance for external access

| Change | Approach | Problem solved |
|---|---|---|
| Key management | External keys must expire, support rotation and may be bound to source IPs; a key is shown only once | A leaked key is abused for a long time |
| Abuse prevention | The metering pipeline detects usage anomalies (spikes, unusual hours, unusual models) and automatically throttles and notifies | Fraudulent usage causes billing disputes, or the platform is used for attacks |
| Content safety | Guardrails forced on for external tenants, optional for internal; requests that hit a guardrail go to a separate violation evidence store ([compliance architecture C3](compliance.md#c3-content-safety-and-violation-handling)) | The platform is liable for external customers' violating content |
| Customer real name and onboarding | No external key for tenants without company verification ([compliance architecture C2](compliance.md#c2-customer-onboarding-and-real-name-verification)) | Breach of the real-identity requirement |
| Labeling generated content | Implicit-label metadata in responses ([compliance architecture C4](compliance.md#c4-labeling-generated-content)) | Breach of the labeling requirement |
| Log retention | Metadata-only access logs kept at least six months ([compliance architecture C6](compliance.md#c6-log-retention-and-audit)) | Breach of the network-log retention requirement |
| Data commitments | No content stored and no training on customer data, written into contracts and auditable | External customers won't trust the service |
| Audit | Every admin action and key lifecycle event is recorded | Problems cannot be traced |
| Contract SLA reports | Availability, latency and error-code distribution per contracting entity, using the same definitions as [governance](governance.md#slos-and-alerts) | No proof that the contract SLA was met |

### 5.9 Model catalog and self-service

External customers and internal business both need self-service. The gateway domain provides:

- **A catalog filtered per tenant**: `async_filter_listed_models` makes `/v1/models` return only the tenant's models, so external customers never see internal ones.
- **Usage lookup**: customers look up their usage by request ID and date. Data comes from the metering pipeline, never directly from the gateway database.
- **Error self-service**: error bodies carry a docs link (see 5.4).
- **Trials**: `trial` tenants get a small budget and an expiry and lapse automatically.

### 5.10 Other code and configuration changes

| Change | Approach | Problem solved |
|---|---|---|
| Inference-aware replica choice | `async_filter_deployments` reads engine metrics and removes overloaded replicas; the built-in strategy (such as `least-busy` or `latency-based-routing`) picks from the rest. Upstream also has `CustomRoutingStrategyBase`; decide whether to use it after confirming on the pinned version how the proxy registers it | Time to first token jitters under round-robin |
| Cancellation | Turn on `cancel_on_disconnect`, and test that engine-side requests really are cancelled when the client disconnects | The engine keeps generating after the client leaves, wasting compute |
| Removing fingerprints: header allowlist and error backstop | LiteLLM has no setting to drop `x-litellm-*` headers, and hooks can only add headers. Use a custom entrypoint that wraps the app in in-process ASGI middleware to remove internal headers, backstop error bodies and allow only `/v1/*` on the external entry. The full fingerprint list is in [analysis section 7](litellm-analysis.md#7-removing-fingerprints-for-commercial-use-which-litellm-traces-to-hide) | Headers leak version, internal topology and cost price; error text reveals the gateway product |
| Admin audit | Forward `async_log_audit_log_event` to the audit system; some audit features are Enterprise, so confirm the licence first | Admin actions cannot be traced |
| Image build | `FROM` the official image pinned by digest, install the extension package, copy configuration; no fork, no edits to source in the image | No code merges on upgrade |

### 5.11 Tests and upgrade gates

| Test | Checks | A failure means |
|---|---|---|
| Signature check | Every overridden hook still exists on the base class with compatible parameters (compared with `inspect.signature`) | After an upgrade the hook is no longer called, or fails when called |
| Config validation | `model_list` and every section follow 5.3 | Missing price or timeout, or a wildcard |
| Contract tests | Snapshots of northbound error bodies, headers and metering event fields | External behaviour changed |
| Replay and drills | Replay sanitised traffic samples; fault injection: upstream 401, 429, timeouts, broken streams, client disconnects | Mapping and fallback misbehave under real failures |

LiteLLM upgrade flow: read upstream release notes → upgrade in staging → run signature checks, config validation, contract tests and drills → canary one replica → roll out. Any failed step rolls back to the previous version.

## 6. Cross-cutting capabilities

| Capability | What the gateway domain must achieve | Layers |
|---|---|---|
| Observability | Request ID from entry through to the engine; uniform metric definitions (what time to first token means; availability counts only 5xx); three dashboards: gateway business, engine, entry errors | L1, L3, L4 |
| Security | Key custody and rotation, network zoning, admin audit, no content stored | L0, L1, L3, L4 |
| Change | All configuration via GitOps; the gateway itself rolls out by canary (one replica first, then all); every change can be rolled back | L1, L3 |
| Drills | Database failover, Redis failure, external API fallback, long streams during rolling releases; each drill records expected and actual behaviour | L1, L2, L3 |
| Compliance | Licences and model compliance status, customer real name, content safety and violation handling, labeling, data protection, log retention and audit, complaints and emergencies, MLPS. Designed separately in the [compliance architecture](compliance.md) | All layers, plus the control plane and operations |

## 7. Interfaces to out-of-scope parties

| Out-of-scope party | Gateway domain provides | Gateway domain requires |
|---|---|---|
| Business applications | Northbound API, error semantics, request IDs for self-diagnosis | One key per application; back off per `Retry-After` |
| Self-built control plane | Management API, usage events | Converge through the management API; never write to the gateway database directly |
| Inference services | Uniform routing, fallback and metering | Meet the southbound spec |
| Enterprise perimeter security | — | WAF and DDoS protection outside the gateway domain |

## 8. Change priorities

| Phase | Goal | Includes |
|---|---|---|
| P0 | Safe launch: one gateway working, predictable behaviour under failure | Code: error-code catalog and mapping hook, `model_list` conventions and config validation, entry checks, signature checks and contract tests; L0 entry and network, key custody; L1 node pool, spreading, graceful shutdown, probes, collection, GitOps; L2 HA and drills, separate migrations; L3 version pinning, timeouts, routing and fallback, no content stored; L4 entry checks, header filtering; L5 contract tests |
| P1 | Operable: reconcilable, scalable, self-service | Fixed egress, cold archives; connection-based autoscaling, network policy, certificates and secret sync; record partitioning, read replica, connection pooling; Redis split by purpose; serving and management split; enterprise identity, metering pipeline, error attribution |
| P2 | External: billable, isolated, provable | Tenant classes fully in force; separate internal and external entries and serving deployments; billing-grade metering and price book; prepaid / postpaid; external key management, abuse prevention, forced guardrails; contract SLA reports; per-tenant model catalog; cancellation and waste metering |
| P3 | Monetise off-peak capacity | Off-peak pool and prices; admission and take-back; offline batch; inference-aware replica choice |

Note: the tenant-class field, metering event format and error-code catalog are used externally only in P2, but they must be **fixed in P0**, or going external means changing data structures and external interfaces.

The external entry stays closed until the P2 compliance items listed in the [compliance architecture](compliance.md#6-phases) are complete and the relevant licences are in place.

## 9. Open questions

1. **Where TLS terminates**: offloaded at the L4 load balancer, or terminated by LiteLLM? The former is simpler to run; the latter allows end-to-end encryption and mTLS.
2. **Which data is the billing source of truth**: the gateway's built-in usage table, or our own metering pipeline fed by callbacks? Recommended: the latter, with the built-in table only for real-time budgets.
3. **Whether to deploy serving and management separately**: one more deployment, but management traffic is isolated and the admin surface shrinks.
4. **Whether to buy a LiteLLM enterprise licence**: organizations, request size limits, IP allowlists, key rotation, priority reservation, admin UI SSO and audit logs all need it. Without it, the alternatives and effort are in [analysis 5.1](litellm-analysis.md#51-decide-on-the-enterprise-edition-first). Recommended: launch internally on OSS and evaluate formally before external sales.
5. **Managed or self-hosted PostgreSQL and Redis**: recommended managed, so the cloud handles HA and backups and the gateway domain only governs usage.
6. **Shared cluster or dedicated deployments for large external customers**: recommended shared cluster with tenant isolation by default, and dedicated inference pools for large customers by contract, still behind the shared gateway.
7. **External billing mode**: prepaid, postpaid or both? This decides how balance and credit limits are implemented.
8. **Who defines the off-peak window**: a fixed schedule, or opened dynamically by live load? Recommended: both, with the schedule as baseline and live load deciding admission.
9. **402 or 429 for insufficient balance**: 402 is semantically precise; 429 is friendlier to existing SDKs. External docs can pick only one.
