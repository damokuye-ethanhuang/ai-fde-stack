# LiteLLM source and docs analysis: know what it already has before changing it

**English** · [简体中文](litellm-analysis.zh-CN.md)

[Back to overview](README.md) · [Gateway-domain change scope](gateway-scope.md) · [Compliance architecture](compliance.md)

> Status: review draft.
> Baseline: LiteLLM upstream main, commit `be0b0c8` (2026-12-10, `pyproject.toml` version 1.114.0), plus the product documentation on docs.litellm.ai.
> Every finding says whether it comes from **source** or **docs**. Where the two disagree or neither is clear, the point is listed in section 6 and must be verified on the pinned version before implementation.

## 1. Conclusions first

1. **LiteLLM is no longer a "thin gateway".** Budget reservation, priority quotas, customer tiers and margins, off-peak pricing, health-check-driven routing, batched usage writes and daily rollups are all native.
   The focus of the work shifts from "we build it" to "**pick the right settings, deal with the enterprise boundary, and write extensions only where there is a gap**". Several items we planned to build can be dropped.
2. **The enterprise boundary is the biggest decision.** Organizations, IP allowlists, request size limits, key rotation, tags on keys, per-key or per-team guardrails, admin UI SSO, audit logs and priority reservation by key
   all need an enterprise licence. A platform that serves internal users and sells externally will use almost all of them. Either buy the licence, fill the gaps in the extension layer, or go without. This is your call (see section 5.1).
3. **The code size confirms "don't fork".** `proxy/proxy_server.py` alone is 24,000 lines, `proxy/` holds more than 1,000 Python files, and `utils.py` is 11,000 lines. A fork could practically never merge upstream again.
4. **A new risk: the Rust front forwarder.** With `LITELLM_RUST_FIRST` on, a Rust gateway listens on the public port and **handles some requests directly, without Python**, so logic in our Python hooks does not apply to them.
   Until our extensions cover the Rust path, this switch must stay off (source: `proxy/rust_forward/AGENTS.md`).
5. **The error system is more complete than expected.** Gateway errors already carry `error.type` (such as `budget_exceeded`, `throttling_error`, `key_model_access_denied`),
   rate-limit errors carry a `category` that separates gateway limits from provider limits, and responses carry `rate_limited_by` and `retry-after` headers. Platform error codes should be **built on these native fields**, not on parsing error text.

## 2. Code layout

| Location | Purpose | Relation to our changes |
|---|---|---|
| `litellm/proxy/proxy_server.py` | Proxy core: route registration, startup, config loading | Read only. Not changed |
| `litellm/proxy/common_request_processing.py` | Request handling shared by all inference endpoints, including streaming and billing after client disconnect | Read only. Understand disconnect billing |
| `litellm/proxy/litellm_pre_call_utils.py` | Writes auth results, metadata, tags and guardrails into the request | Read only. Our `async_pre_call_hook` runs after it |
| `litellm/proxy/auth/` | The whole auth flow: keys, JWT, OAuth2, custom auth, IP allowlist, customer tiers, budget checks | We plug in only through `custom_auth` |
| `litellm/proxy/hooks/` | Built-in hooks: concurrency and rate limits (`parallel_request_limiter_v3`), dynamic limits (`dynamic_rate_limiter_v3`), priority allocation, batch limits, session budgets, sensitive-data routing | Use the built-ins first; don't duplicate |
| `litellm/proxy/spend_tracking/` | Billing core: budget reservation, committed spend, customer margin, cost finalisation, reconciliation, cold-data archiving | Read only. Understand metering semantics |
| `litellm/proxy/db/` | Database access: batched usage writes, daily rollups, connection pool, PgBouncer, read replica, Redis transaction buffer | Tune through configuration |
| `litellm/proxy/guardrails/` | Guardrail framework and more than 60 built-in guardrails | Prefer built-in guardrails for content safety |
| `litellm/proxy/management_endpoints/` | Management API: keys, teams, organizations, customers, models, budgets (50+ modules) | Our control plane drives the gateway through it |
| `litellm/proxy/control_plane/` | Enterprise global control plane (manages several gateway instances) | Our control plane is self-built and does not depend on it |
| `litellm/proxy/rust_forward/` | Rust front forwarder | Risk, see item 4 in section 1 |
| `litellm/router_strategy/` | Routing strategies: `simple-shuffle`, `least-busy`, `lowest-latency`, `lowest-cost`, tag-based and more | Pick a strategy; write no new ones |
| `litellm/integrations/custom_logger.py` | `CustomLogger`, the base class of every hook and callback | All our extensions inherit it |
| `litellm/exceptions.py` | Exception types, including `RateLimitError.category` | Basis for error mapping |

## 3. What one request passes through

Based on the docs *Life of a Request* and *Modify / Reject Incoming Requests*, and the source listed above.

| Step | What happens | Key settings or code | Where we can hook in |
|---|---|---|---|
| 1 Auth | Key check: local cache or Redis first, then the database on a miss. This is the **only** database read on the request path | `auth/user_api_key_auth.py`; `user_api_key_cache_ttl` | `custom_auth` |
| 2 Admission | Budget checks for key, team, user, model and organization; **reserve budget for the maximum possible cost of the request**; IP allowlist; route permissions | `spend_tracking/budget_reservation.py`; `fail_closed_budget_enforcement` | — |
| 3 Enrich | Write metadata, tags, guardrails and team settings | `litellm_pre_call_utils.py` | — |
| 4 Pre-call hooks | Prompt templates, guardrail pipeline, built-in limit hooks, custom `async_pre_call_hook` | `ProxyLogging.pre_call_hook` (`proxy/utils.py`) | `async_pre_call_hook` |
| 5 Routing | Resolve the logical name to deployments, filter by health and cooldown, pick one by strategy; retry within a group, fall back across groups | `router_settings`; `enable_health_check_routing` | `async_filter_deployments`, `async_pre_call_deployment_hook` |
| 6 Provider call | Translate to the provider protocol and send | — | Deployment-level success / failure hooks |
| 7 Return | Rewrite the response on success; rewrite the error on failure; inject headers; streaming chunks pass through one by one | — | `async_post_call_*`, response-header hook |
| 8 Settle (async) | Replace the reservation with the actual cost; update Redis counters; batch-write usage to `LiteLLM_SpendLogs`; daily rollups; fire logging callbacks | `proxy_batch_write_at`; `use_redis_transaction_buffer` | `async_log_success_event` / `async_log_failure_event` |

When the client disconnects mid-stream, dedicated source logic bills what was already generated (`_bill_partial_streamed_spend_on_disconnect` in `common_request_processing.py`);
`cancel_on_disconnect` controls whether a non-streaming request propagates the cancel upstream.

## 4. Capability inventory: native, enterprise, extension needed

The "Licence" column: **OSS** means no licence needed; **Enterprise** means the docs or source contain a licence check; **Unstated** means the docs say nothing and no check was found in the source, so it needs confirming.

### 4.1 Tenants and identity

| Capability | LiteLLM today | Licence | What it means for us |
|---|---|---|---|
| Teams, virtual keys, internal users | Native | OSS | Internally, "business unit = team, application = key" works as is |
| Organizations (a level above teams) | Native; organizations are isolated from each other's data and keys | **Enterprise** (source: `organization_endpoints.py`) | Without a licence, the team is the top level |
| Customer management (customer org → team → member, identified by header) | Native (since v1.111), with per-customer budgets | OSS limited to 5 customer orgs, 5 teams per org, 5 members per team (docs) | Only for B2B2C (our application serves end customers); not needed to sell directly to companies |
| Custom auth | Native; `custom_auth_settings.mode` supports `on` / `off` / `auto` | Basic use is OSS; `auto` falling back to virtual keys is **Enterprise** (docs) | Enterprise identity integration works; `mode: auto` depends on the licence |
| JWT / OAuth2 auth, admin UI SSO, SCIM | Native | **Enterprise** (docs; source: `oauth2_check.py`) | Employee self-service SSO needs a licence or is done on the portal side |
| Per-key IP allowlist | Native (source: `auth_utils.enforce_key_ip_allowlist`) | Docs list it as **Enterprise**; no licence check found in source | To confirm |
| Trusted proxies and real client IP | `trusted_proxy_ranges`, `use_x_forwarded_for` | OSS | Keep the client IP behind the L4 load balancer |

### 4.2 Rate limits, priority and admission

| Capability | LiteLLM today | Licence | What it means for us |
|---|---|---|---|
| RPM / TPM and max concurrency per key, team, user, model | Native, counters in Redis; `token_rate_limit_type` counts input, output or total | OSS | The four layers of limits work as is |
| Multi-instance coordination | `coordination_redis`; `fail_closed_rate_limit_enforcement` returns 503 when Redis is down instead of each instance limiting on its own | OSS | Turn on fail-closed for external traffic so a Redis outage does not multiply the total limit |
| Dynamic quotas (borrow when idle, allocate by priority when saturated) | `dynamic_rate_limiter_v3`; saturation is `max(current RPM / limit, current TPM / limit)` | OSS | Exactly the "open off-peak, take back at peak" mechanism |
| Priority reservation (`priority_reservation`, `metadata.priority` on team or key) | Native; can split evenly among active callers within a priority | Reservation by key priority is **Enterprise** (docs) | Internal, external and off-peak tiers can be configured directly with a licence; without one, use our own admission hook |
| Request priority queue (`priority` parameter, `x-litellm-priority` header) | Native | Docs mark it Beta, "for testing only" | Not used in production |
| Request and response size limits | `max_request_size_mb`, `max_response_size_mb` | **Enterprise**; in OSS the settings are **silently not enforced**, only a log line (source: `auth_utils.py`) | In OSS, check request size ourselves in `custom_auth` |

### 4.3 Budgets, prices and billing

| Capability | LiteLLM today | Licence | What it means for us |
|---|---|---|---|
| Global, team, team-member, key and user budgets; multi-window budgets (`budget_limits`) | Native | OSS | Prepaid balance maps directly to a team budget |
| **Budget reservation** | On by default: reserve the maximum possible cost before the call, replace it with the actual cost afterwards; `disable_budget_reservation` turns it off | OSS (docs do not mark it Enterprise) | **Correct the earlier claim "budgets lag and cannot stop bursts"**: concurrent overspend is handled by reservation |
| Strongly consistent budget check | `fail_closed_budget_enforcement`: check the database before admission, return 503 if it cannot | OSS | Recommended for prepaid external customers |
| Status code on budget exceeded | 422 by default; `budget_exceeded_status_code` can make it 429 | OSS | Fix one value in the external docs |
| Per-key model budgets (`model_max_budget`), tag budgets, temporary budget increases, soft budget alerts | Native | **Enterprise** (docs) | Evaluate as needed |
| Deployment cost price (per token, per second, cache, long-context tiers) | Native, in `model_info` | OSS | Cost price configured per deployment |
| **Off-peak pricing** (`model_info.off_peak_pricing`, UTC windows, optionally by weekday) | Native (since v1.101); priced at **request completion time**; affects only the deployment it is set on | Unstated | Off-peak discounts are native; nothing to build |
| Margins and discounts (`cost_margin_config`, `cost_discount_config`, as a percentage globally or per provider, or a fixed amount per request) | Native; the margin amount shows in response headers | Unstated | A uniform margin is native; **per-contract, per-customer pricing is still unsupported** |
| Customer margin per application (`customer_margin`) | Native (part of customer management) | Subject to the customer-management limits | Only useful for B2B2C |
| Billing-system integration (Lago callback) | Native | Unstated | Usable directly if Lago is chosen; otherwise use our own metering callback |
| Usage detail and daily rollups | `LiteLLM_SpendLogs` batch writes; `LiteLLM_Daily*Spend` per entity per day | OSS | Reconciliation and reports read the rollups, not the detail table |
| Usage report API `/spend/report` | Native | **Enterprise** (source) | Report from our own metering pipeline |

### 4.4 Routing and reliability

| Capability | LiteLLM today | Licence | What it means for us |
|---|---|---|---|
| Health-check-driven routing | `background_health_checks` + `enable_health_check_routing`; tolerated failures by type (`allowed_fails_policy`); `cooldown_time` | OSS | Bad deployments are removed before user requests reach them |
| Last-resort behaviour | If every deployment is filtered out, all are returned so traffic keeps flowing | OSS | Worth knowing: the request may still fail then |
| Retries and fallbacks | `retry_policy` sets retries per exception type; `fallbacks`, `context_window_fallbacks`, `content_policy_fallbacks` | OSS | Configure directly |
| Tag-based routing | `enable_tag_filtering`; tags in request metadata | OSS; but **tagging keys through the management API is Enterprise** (source) | Our `async_pre_call_hook` writes tier tags into the request instead of relying on key tags |
| Cancellation propagation | `cancel_on_disconnect` (non-streaming); streaming requests are always cancelled if the client disconnects while waiting upstream | OSS | Turn on |

### 4.5 Errors and observability

| Capability | LiteLLM today | Licence | What it means for us |
|---|---|---|---|
| Gateway error types | `error.type`: `token_not_found_in_db`, `expired_key`, `key_model_access_denied`, `budget_exceeded`, `throttling_error` and more | OSS | Map platform error codes from `error.type` |
| Gateway limit versus provider limit | `RateLimitError.category`; gateway limits carry `retry-after`, `rate_limited_by` and similar headers | OSS | No need to parse error text |
| Call ID in error body | `include_call_id_in_error_body` | OSS | Turn on; customers can quote a request ID in tickets |
| Hiding routing details | `expose_router_debug_in_errors` is on by default and exposes fallback target names in errors | OSS | **Turn off in production** |
| Raw provider messages | Error text carries `<Provider>Exception` and what the provider returned | — | Still needs rewriting in our failure hook |
| Prometheus metrics, logging callbacks | Native | Some callbacks are Enterprise | Use the metrics directly |

### 4.6 Deployment and operations

| Capability | LiteLLM today | Licence | What it means for us |
|---|---|---|---|
| Schema migrations | `prisma migrate deploy` runs at startup by default; `DISABLE_SCHEMA_UPDATE=true` turns it off so a Helm migration job runs it | OSS | Matches our design |
| Separating background jobs from serving | `LITELLM_JOB_ROLE`: `worker` runs background jobs, `serving` only handles requests | OSS | **Part of the planned "business plane / management plane split" is native** |
| Connection pool, read replica, PgBouncer | `database_connection_pool_limit`; `DATABASE_URL_READ_REPLICA`; PgBouncer support in source | OSS | Configure directly |
| Database writes under high concurrency | `use_redis_transaction_buffer` (docs recommend it at very large scale); `disable_pre_routing_error_logs` stops rejected requests from flooding the database | OSS | Configure directly |
| Processes and scaling | One worker per pod on Kubernetes, scale by adding pods; docs recommend requests per second and tokens per second as HPA metrics | OSS | Matches our design |
| Salt key | `LITELLM_SALT_KEY` must **never change** once set, or stored credentials cannot be decrypted | OSS | Keep it in the secret store and write it into the runbook |
| Global control plane | Manages keys, teams, budgets and usage rollups across gateway instances | **Enterprise** | Our control plane is self-built and does not depend on it |

## 5. Recommendations for the application layer

### 5.1 Decide on the enterprise edition first

This comes before every other change. The platform will use these capabilities that need an enterprise licence:

| Capability | Used for | Alternative without a licence | Recommendation |
|---|---|---|---|
| Organizations | Multi-level management of external customers | Use the team as the contracting entity, flatten the hierarchy | Flatten first |
| Request and response size limits | Entry protection | Check request size in `custom_auth` (response size is harder to replace) | Build the request size check |
| IP allowlist | Bind external keys to source IPs | Check it ourselves in `custom_auth` | First confirm whether a licence is really needed |
| Key rotation | External key security | Control plane issues a new key and revokes the old one after a grace period | Build |
| Priority reservation by key | Internal, external and off-peak priority tiers | Own admission hook (`async_pre_call_hook` reads pool load) | **Evaluate carefully**: the native one is more mature |
| Admin UI SSO, JWT | Employee self-service login | SSO in the portal; the gateway only trusts keys | Build the portal |
| Audit logs | Compliance | Control plane records every admin action | Build |
| Per-key / per-team guardrails | Forced content safety for external tenants | Decide in `async_pre_call_hook` by `tenant_class` whether to moderate | Build |

**Recommendation**: before selling externally, formally price an enterprise licence and compare it with the effort of the alternatives above. The internal launch can start on OSS plus the alternatives.

### 5.2 Drop what need not be built

| Original plan | What to do now | Source |
|---|---|---|
| Solve "budgets lag and cannot stop bursts" ourselves | Use native budget reservation; turn on `fail_closed_budget_enforcement` for prepaid customers | Docs *Budgets, Rate Limits* |
| Build off-peak pricing | Configure `off_peak_pricing` on deployments | Docs *Off-Peak Pricing* |
| Build a uniform margin | Use `cost_margin_config`; only per-contract, per-customer pricing goes to the metering pipeline | Docs *Fee/Price Margin* |
| Build health checks and ejection | Use health-check-driven routing with `allowed_fails_policy` | Docs *Health Check Driven Routing* |
| Split business plane and management plane | Start by splitting background jobs with `LITELLM_JOB_ROLE`; handle admin API exposure separately | Docs *Production best practices* |
| Off-peak admission | With a licence, `dynamic_rate_limiter_v3` plus priority reservation; without, our own admission hook | Docs *Dynamic TPM/RPM Allocation* |

### 5.3 Extensions still to write

| Extension | Why native is not enough |
|---|---|
| `custom_auth`: request size check, enterprise identity, (possibly) IP allowlist | Size limits are not enforced in OSS; the IP allowlist licence requirement needs confirming |
| `async_pre_call_hook`: request ID, tier tags by `tenant_class`, forced guardrails for external tenants, off-peak admission (without a licence) | Tags on keys and per-key guardrails are Enterprise |
| `async_post_call_failure_hook`: platform error codes | Native `error.type` does not cover provider errors, and error text still carries raw provider messages |
| `async_filter_listed_models`: filter the model catalog by tenant | Native only has permission-based access control; the catalog must be filtered by `tenant_class` |
| Metering callback: billing-grade events to our own pipeline | Per-contract, per-customer pricing is unsupported; reconciliation against provider bills and GPU cost is needed |
| Deployment-level failure hook: hop attribution | No native "which hop, which segment" attribution view |

### 5.4 Source behaviours to watch when writing hooks

| Behaviour | Source | What to do |
|---|---|---|
| `litellm_settings.callbacks` must point to an **instance**; pointing to a class breaks config loading | Docs *Modify / Reject Incoming Requests* | Each module exports an instance |
| When `async_pre_call_hook` returns a string on a chat endpoint, the string is returned **as the model's answer**, not as an error | Same | Always raise `HTTPException` to reject; never return a string |
| `async_moderation_hook` must be registered as a guardrail in `during_call` mode, with the new signature | Same | Use `CustomGuardrail` for content safety |
| When several callbacks implement `async_filter_listed_models`, they run in registration order and a model must pass all of them | Same | Write catalog filtering in one callback |
| Deployment-level failure hooks fire on **every attempt**, including each retry and fallback hop; the exception is a copy, so changing it does not change the error returned | Source `custom_logger.py` | Attribute here; rewrite errors in the request-level failure hook |
| With the Rust front forwarder on, some requests skip Python hooks | Source `rust_forward/AGENTS.md` | Keep `LITELLM_RUST_FIRST` off |
| Some settings (key tags, guardrails, logging and other metadata fields) are rejected by the management API in OSS | Source `LiteLLM_ManagementEndpoint_MetadataFields_Premium` in `_types.py` | The control plane must not depend on these fields |

### 5.5 Native settings to turn on

| Setting | Value | Problem solved |
|---|---|---|
| `general_settings.include_call_id_in_error_body` | `true` | Request ID in error bodies |
| `litellm.expose_router_debug_in_errors` | `false` | Fallback target names not exposed in errors |
| `litellm_settings.budget_exceeded_status_code` | One value, as in the external docs | Consistent status on budget exceeded |
| `general_settings.fail_closed_rate_limit_enforcement` | On for external traffic | A Redis outage does not multiply total limits |
| `general_settings.fail_closed_budget_enforcement` | On for prepaid customers | Balances cannot be overdrawn |
| `general_settings.disable_pre_routing_error_logs` | `true` | Rejected retry storms do not flood the database |
| `general_settings.enable_health_check_routing` | `true`, with `allowed_fails_policy` | Bad deployments removed early |
| `general_settings.cancel_on_disconnect` | `true` | No compute wasted after the client leaves |
| `DISABLE_SCHEMA_UPDATE` | `true` on serving pods | Migrations run in a separate job |
| `LITELLM_JOB_ROLE` | `worker` and `serving` deployed separately | Background jobs don't affect request handling |
| `LITELLM_RUST_FIRST` | Off | Every request passes through our hooks |
| `turn_off_message_logging`, and check `store_prompts_in_spend_logs` | No content stored | Compliance |

## 6. Points to verify on the pinned version

1. Whether the per-key IP allowlist needs a licence: docs list it as Enterprise, but no licence check was found in source.
2. Whether `off_peak_pricing`, `cost_margin_config` and the Lago billing callback need a licence: the docs don't say.
3. The licence scope of priority reservation by key: the docs only say reservation by key is Enterprise, not whether borrowing and even splitting are too.
4. How budget reservation actually behaves for streaming and batch requests, especially the batch API (the docs say a batch submission does not reserve for the whole job).
5. Off-peak pricing is based on request **completion time**, so a long request crossing a window boundary is billed entirely at the completion-time price; this must go into the external billing rules.
6. Removing the internal `x-litellm-*` response headers: there is no switch in source and hooks can only add headers. Section 7.2 proposes a custom entrypoint with ASGI middleware; streaming behaviour through the middleware must be verified.
7. The final JSON shape of an `HTTPException` returned by the failure hook, which should be fixed with contract tests.

## 7. Removing fingerprints for commercial use: which LiteLLM traces to hide

**Goal**: external customers cannot tell from the API which gateway, which version, or what internal topology the platform uses.
This is a branding question and a security question: a version number and internal addresses let an attacker look up known vulnerabilities directly.

**Licence boundary**: the bulk of LiteLLM is MIT, and MIT does not require any marker in runtime API responses, so removing runtime fingerprints is allowed.
MIT does require keeping the copyright and licence notice **in copies of the software**: the `LICENSE` in images and deliverables stays, and on-premises deliveries to customers must include it in the third-party notices (see section 8).

### 7.1 Fingerprint list (from source)

| Category | Fingerprint | Source | Risk | Handling |
|---|---|---|---|---|
| Response header | `x-litellm-version` | `get_custom_headers` in `common_request_processing.py` | **High**: exposes the version | Remove |
| Response header | `x-litellm-model-api-base`, `x-litellm-model-region`, `x-litellm-model-id`, `x-litellm-model-name` | Same | **High**: exposes backend addresses and internal deployment names | Remove |
| Response header | `x-litellm-key-spend`, `x-litellm-key-max-budget`, `x-litellm-key-rpm-limit`, `x-litellm-key-tpm-limit` | Same | Medium: exposes billing and quota | Remove; replace with platform headers if needed |
| Response header | `x-litellm-response-cost*` (cost, margin and discount amounts) | Same | **High**: exposes cost price and margin when selling | Remove |
| Response header | `x-litellm-response-duration-ms`, `x-litellm-overhead-duration-ms`, `x-litellm-timing-*`, `x-litellm-attempted-fallbacks`, `x-litellm-cache-key` and others | Same | Medium: exposes internal timing and fallbacks | Remove |
| Response header | `x-litellm-call-id` | Same | Low: only a request ID, but branded | Rename to the platform's `x-request-id` |
| Error text | Prefixes such as `litellm.RateLimitError:`, `litellm.BadRequestError:`, `litellm.Timeout:` | `exceptions.py`: every exception class prepends `litellm.<ClassName>:` | Medium | Replace the message wholesale from the error-code catalog in the failure hook |
| Error text | `LiteLLM Retried: N times`, fallback target names | Router; `expose_router_debug_in_errors` is on by default | Medium: exposes retry and fallback strategy | Turn off `expose_router_debug_in_errors`, then replace the message |
| Error text | `<Provider>Exception`, raw provider messages, internal addresses | Provider adapters | **High** | Replace the message; raw messages go only to logs |
| Error text | Auth hints such as `No LiteLLM Virtual Key pass` and `docs.litellm.ai` links | `auth/` | Medium | Replace the message |
| Error fields | `error.type` values (such as `token_not_found_in_db`), `litellm_error_type` on Anthropic routes, `provider_specific_fields` | Error body | Medium: the values themselves are LiteLLM-specific | Map to platform error codes; drop these fields |
| Endpoint | `/docs`, `/redoc`, `/openapi.json` (titled "LiteLLM API"), the root `/` | `proxy_server.py`; a custom docs title (`DOCS_TITLE`) is an **Enterprise** feature | Medium: exposes the product directly | The external entry allows only `/v1/*`; set `NO_DOCS` to disable docs pages |
| Endpoint | Admin UI `/ui`, management API (`/key/*`, `/team/*`, `/model/info` and more) | `proxy_server.py`, `management_endpoints/` | **High** | Not allowed on the external entry; internally only on the management network; `DISABLE_ADMIN_UI` is available |
| Endpoint | `/health/*` (readiness returns `litellm_version`), `/metrics` (metric names start with `litellm_`) | `health_endpoints/`, Prometheus | Medium | Cluster-internal only |
| Endpoint | `/v1/models` contents | Model list | Low | Return only logical names via `async_filter_listed_models` |
| Request header | Client-sendable headers such as `x-litellm-api-key`, `x-litellm-trace-id`, `x-litellm-priority` | Auth and routing | Low: don't mention them in external docs | External docs describe only the standard `Authorization` |
| Key format | Virtual keys start with `sk-` by default | Key generation | Low: same as many platforms | The control plane may issue keys with a platform prefix |

### 7.2 How to remove them

Response headers and error bodies are the main sources of fingerprints, but LiteLLM has no setting to turn those headers off, and hooks can only **add** headers, not remove them.
Without changing source and without adding a second gateway, the recommended approach is:

**Start from our own entrypoint and wrap the app in in-process ASGI middleware.** The platform image does not start with the `litellm` command but with `uvicorn maas_ext.entry:app`.
`maas_ext.entry` imports LiteLLM's `app`, wraps it in middleware, and does three things:

1. Remove every `x-litellm-*` response header and emit the platform's allowlisted headers instead (`x-request-id`, remaining rate limit and so on);
2. Backstop error bodies: if the failure hook missed an error, this layer ensures no external error contains `litellm` or raw provider messages;
3. Allow only `/v1/*` on the external entry.

This layer runs in the same process as LiteLLM, so requests take no extra hop and the single-gateway rule holds. LiteLLM can load configuration through the `CONFIG_FILE_PATH` environment variable, so a custom entrypoint is workable.
The cost is giving up LiteLLM's own launcher (including the Rust front forwarder, which has to stay off anyway), and verifying on the pinned version that streaming responses behave correctly through this layer.

**Error messages are handled in two layers**: the failure hook builds the formal error body from the error-code catalog (section 5.4 of the change scope); the middleware is only a backstop that replaces any leaked fingerprint with a generic error and raises an alert.

## 8. License compliance and enterprise pricing

> The following is an engineering reading of the licence text and **not legal advice**. Have legal counsel review it before selling externally or delivering on premises.

**Business premise**: the platform itself is not sold or delivered; only tokens are sold (as an API service). So no copy of LiteLLM reaches customers,
and MIT's "keep the notice in copies" applies only to internal images and repositories. The enterprise licence question becomes whether it may be used to **provide a service** to external customers.

### 8.1 What the license says

The `LICENSE` at the repository root splits the code in two:

| Part | Licence | Allowed | Restrictions |
|---|---|---|---|
| All code outside `litellm/enterprise/` | MIT | Commercial use, modification, redistribution, sale | Keep the copyright and licence notice in copies |
| `litellm/enterprise/` | BerriAI Enterprise License | Copy and modify for development and testing | **Production use requires a valid licence**; modifications belong to BerriAI and cannot be used without a licence; copying, merging, publishing, distributing, sublicensing or selling is prohibited |

### 8.2 Is rewriting enterprise features a violation

Three cases:

| Approach | Assessment | Reason |
|---|---|---|
| **Independently** implement the same features from the public product docs, such as our own organizations, request size check, key rotation, audit log | Generally not a violation | Copyright protects the expression of code, not features or ideas. The condition is independent implementation: implementers do not read the `litellm/enterprise/` source, requirements come only from public docs, and design and development records are kept as evidence |
| Write it by referring to or translating `litellm/enterprise/` source | **Violation** | This copies or adapts code protected by the enterprise licence |
| Change licence checks in MIT code (for example remove the `premium_user` check) so enterprise features work in OSS | Legally contested; not recommended in engineering terms | If the feature's code itself is in the MIT part, MIT allows modification; but if the feature actually calls code in `enterprise/`, that is production use of enterprise code without a licence, which is a violation. It also conflicts with "don't change source", needs re-patching on every upgrade, and is an obvious red flag in customer technical due diligence |

**Recommendations**:

1. Either buy the licence for enterprise features or **independently implement** them in the extension layer; never take the "patch the licence check" route.
2. Without a licence, platform images do not install or enable the code in `litellm/enterprise/` (it ships on pip as the separate `litellm-enterprise` package), and the build pipeline checks this.
3. Engineers implementing alternatives do not read `litellm/enterprise/` source. This analysis read only MIT code and public docs.
4. Product names and external marketing do not use the "LiteLLM" trademark; internal images and repositories keep LiteLLM's MIT notice. The platform is not delivered externally, so no third-party notices go to customers.
5. If software copyright is registered, register only the self-built parts (control plane, extension layer), never LiteLLM code (see 8.4).

### 8.3 What the enterprise edition costs

**No official price is published.** The official pricing page says: annual contracts, priced by **yearly gateway request volume, deployment architecture and support requirements**, never per token, with volume discounts;
a 30-day trial licence is available; purchase directly or through a private offer on AWS or Azure Marketplace (the AWS list price is a $0.01 placeholder).

Third-party estimates, for reference only:

| Source | Claim | Date |
|---|---|---|
| Forgebench | Standard "starts at $30,000 per year"; Scale is custom-quoted by request volume, architecture and support | 2026-10 |
| TrueFoundry | Premium about $30,000 per year ($2,500 per month); Basic $250 per month; the author notes these are "publicly cited estimates" and LiteLLM has no standard price | Updated 2026-10 |

**For a platform of our scale**: heavy internal use plus external sales most likely lands in the custom-quote tier: high request volume, possibly multiple regions, and 24×7 support with an SLA.
Treat $30,000 a year only as a **floor**; the real price is known only after a quote.

**What to ask when requesting a quote**:

1. Pricing basis: how yearly request volume is counted, and what overage costs.
2. **Whether the licence permits using it to provide token services to external customers.** The platform is not sold, but external requests pass through it, so this must be in the contract.
3. Deployment shape: whether multiple clusters, multiple regions or isolated intranet deployments cost extra.
4. Limits on users and teams (the licence check in source includes user and team limits).
5. Support level and response times.

**How to decide**: estimate the build effort of each enterprise feature in section 5.1 and compare it with the quote. Building costs more than development: every LiteLLM upgrade adds regression cost.

### 8.4 Does an internal system need software copyright registration

Under China's Regulations on Computer Software Protection:

- Software copyright **arises automatically on completion**, published or not (Articles 5 and 14). **Registration is voluntary**; unregistered software is still protected (Article 7).
- A registration certificate is **prima facie evidence** of ownership, which makes proof much easier in an infringement or ownership dispute.
- Software developed by employees to complete their work belongs to the employer (Article 13). Outsourced or jointly developed parts follow the contract, so contracts need clear ownership clauses.

So **an internally used system does not have to be registered**. Registration is worth it when:

| Situation | Why |
|---|---|
| The company applies for high-tech enterprise status or software enterprise recognition | IP is scored, and software copyright is the most common kind |
| Tax incentives such as the VAT refund on software products | Need registration and a test report (applies to software products sold externally; a token-only service usually does not qualify) |
| Government project applications and tenders | Often listed as qualification material |
| Concern that core modules leave with former employees or partners | The certificate is evidence; combine it with trade-secret protection |

Notes:

1. Register only **self-built** parts. LiteLLM is third-party open source and cannot be registered as our work.
2. Registration requires submitting part of the source. Where trade secrets are involved, the rules allow an exceptional deposit that discloses less source.
3. Internal systems are more often protected as **trade secrets**: access control, NDAs, repository audits. Copyright and trade-secret protection can be used together.

### 8.5 Qualifications for selling tokens in China (to be confirmed by legal)

> Based on: the Interim Measures for Generative AI Services, the Provisions on Deep Synthesis, the Measures for Labeling AI-Generated Content and the Measures on Internet Information Services,
> plus public 2026 commentary by law firms and compliance advisers. Part of it comes from compliance consultancies and reflects industry practice, **not formal answers from regulators**.
> The local cyberspace administration and communications administration have the final word; have legal counsel or a specialist confirm before applying.

**Three questions decide what is needed:**

1. **Is the service offered to the public in China?** Selling only to contracted companies differs from letting anyone register and buy online.
2. **Whose model is it, and was it substantively trained?** Self-developed or fine-tuned models follow a different procedure from deploying open-source models as is or reselling someone else's.
3. **What is being sold?** Selling tokens (API calls) and renting GPU capacity need different telecom licences.

**Qualification list**

| Qualification or procedure | When it is needed | Authority | For us |
|---|---|---|---|
| Value-added telecom business licence (B25 information services, commonly the ICP operating licence) | **Charging** for information services over the internet; prepaid and pay-as-you-go both count. ICP filing alone is not enough | Provincial communications administration | **Almost certainly required**. Foreign ownership is restricted, so the operating entity matters |
| Generative AI service **filing** | Self-developed models, or open-source models with substantive training such as fine-tuning or continued training, offered to the public | Local cyberspace administration first review, national CAC final review | **Likely required** if fine-tuned open-source models are sold; the heaviest materials (training data sources, security assessment, test question banks and more) |
| Generative AI service **registration** | Calling already-filed models to offer an application or feature, without substantive training | Provincial cyberspace administration | For reselling filed models (including domestic models accessed by API) |
| Algorithm filing (deep synthesis) | Deep synthesis service providers and **technical supporters**. Providing model APIs to companies is usually treated as technical support | CAC filing system | **Almost certainly required**. Since 9 November 2026, generative AI, algorithm and deep synthesis filings share one entry, the "Internet New Technology and New Application Information Service Filing System" |
| Security assessment | Services with public-opinion attributes or social-mobilisation capability | CAC | A pure enterprise API usually not; legal counsel decides |
| Multi-Level Protection Scheme (MLPS) | Information systems that serve external users | Local public-security cyber department | **Required**. Level 3 recommended for core systems |
| Labeling of generated content | The Measures for Labeling AI-Generated Content in force since 1 September 2025, and the supporting national standard | — | Not a licence but an ongoing duty. How to apply it to a pure API (for example metadata labels in responses, and a contract clause making customers apply explicit labels) is settled with legal counsel |
| Cross-border data security assessment or standard contract | Sending domestic data abroad, for example routing to overseas models | CAC | Not applicable if no overseas models are used |
| Internet data centre licence (B11, including internet resource collaboration) | **Renting GPU bare metal or cloud hosts** to others | Communications administration | Not needed for selling tokens only; needed if compute is sold later |
| Online data processing and transaction processing licence (B21) | A platform matching third-party buyers and sellers with automatic settlement | Communications administration | Not needed when selling our own tokens |

**Three model sources and their paths**

| Model source | Generative AI procedure | Other |
|---|---|---|
| Self-hosted open-source model, fine-tuned | Filing | ICP operating licence, algorithm filing, MLPS, content labeling |
| Self-hosted open-source model, used as is | **No consistent answer**: public commentary is split between filing and registration. **Confirm with the local cyberspace administration** | Same |
| Reselling filed domestic models accessed by API | Registration | Same |

**Is selling only to companies exempt?** The Interim Measures apply to services "offered to the public in China"; services used only inside a company and not offered externally can fall outside them.
But public commentary generally treats an enterprise service sold openly as public-facing. So if the platform sells tokens openly online, **do not count on a business-customer exemption**;
whether offering only to a few contracted customers is exempt must be confirmed by legal counsel and the local cyberspace administration.

**Suggested order**

1. Decide the operating entity first (the group itself, or a new or existing subsidiary), because the telecom licence and all filings must sit with the same entity.
2. Start MLPS assessment and the ICP operating licence in parallel; both take long and are common prerequisites for other procedures.
3. Settle the model strategy (fine-tune or not, which open-source models, resell or not), confirm filing versus registration with the local cyberspace administration, and do the algorithm filing at the same time.
4. Put content labeling, the user agreement, the acceptable use policy and the violation-handling process into the platform and contracts before sales open.

In the platform design, these requirements land as: content-safety guardrails forced on for external tenants (section 5.8 of the change scope), no content stored and defined retention periods, audit logs, and per-customer usage evidence. See the [compliance architecture](compliance.md).

## 9. References

- Source: <https://github.com/BerriAI/litellm> (commit `be0b0c8`)
- Life of a Request: <https://docs.litellm.ai/docs/proxy/architecture>
- Modify / Reject Incoming Requests: <https://docs.litellm.ai/docs/proxy/call_hooks>
- Custom Auth: <https://docs.litellm.ai/docs/proxy/custom_auth>
- Budgets, Rate Limits: <https://docs.litellm.ai/docs/proxy/users>
- Dynamic TPM/RPM Allocation: <https://docs.litellm.ai/docs/proxy/dynamic_rate_limit>
- Multi-Tenant Architecture: <https://docs.litellm.ai/docs/proxy/multi_tenant_architecture>
- Customer Management: <https://docs.litellm.ai/docs/proxy/customers>
- Off-Peak Pricing: <https://docs.litellm.ai/docs/proxy/off_peak_pricing>
- Fee/Price Margin: <https://docs.litellm.ai/docs/proxy/provider_margins>
- Custom LLM Pricing: <https://docs.litellm.ai/docs/proxy/custom_pricing>
- Error Reference: <https://docs.litellm.ai/docs/proxy/error_reference>
- Health Check Driven Routing: <https://docs.litellm.ai/docs/proxy/health_check_routing>
- Production best practices: <https://docs.litellm.ai/docs/proxy/prod>
- What is stored in the DB: <https://docs.litellm.ai/docs/proxy/db_info>
- Enterprise: <https://docs.litellm.ai/docs/enterprise>
- Official pricing page: <https://www.litellm.ai/pricing>
- Licence text: repository root `LICENSE`, `litellm/enterprise/LICENSE.md`
- Compliance references: <https://jianshenlaw.com/articles/generative-ai-filing-data-2026-jul-aug/>, <https://zhongsenqifu.com/posts/damoxing-juhe-maas-pingtai-hegui>, <https://cloud.tencent.com/developer/article/2670337>, <https://www.cac.gov.cn/2025-03/14/c_1743654685899683.htm>
- Third-party price estimates: <https://forgebench.ai/blog/litellm-enterprise-in-production-architecture-cost-and-governance>, <https://www.truefoundry.com/blog/litellm-enterprise-pricing-tco-vs-truefoundry>
