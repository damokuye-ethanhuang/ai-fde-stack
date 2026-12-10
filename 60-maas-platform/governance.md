# Governance and reliability

**English** · [简体中文](governance.zh-CN.md)

[Back to overview](README.md)

## Tenant model

| Platform concept | LiteLLM object | Granularity | Example |
|---|---|---|---|
| Tenant | Team | One billing entity (business unit / line) | R&D, manufacturing, supply chain |
| Application | Virtual Key | One calling service | Coding assistant, QC report generator |
| Person | Internal User (via SSO) | Admin UI and self-service; never used for business calls | Business-unit admin |
| Model access | Team `models` / model access groups | Per tenant | Manufacturing may use internal models only |

Why one key per application: a leaked key revokes one service, not a whole business unit; usage traces
back to a specific service; limits are per app, so one runaway script cannot eat the tenant's quota.

Example declaration: [`examples/tenants.yaml`](examples/tenants.yaml).

## Four layers of limits and quotas

Each layer stops something different; drop one and a class of incident gets through:

| Layer | Where | Dimension | Stops | Over the limit |
|---|---|---|---|---|
| 1 Global | LiteLLM entry + L4 load balancer connection cap | Source IP, path, global concurrency | Scans, DDoS, misconfigured clients in a loop | 429 |
| 2 Tenant | LiteLLM Team | RPM, TPM, budget (per period) | One business unit crowding out the platform; monthly overspend | 429 (budget breach does not recover by itself) |
| 3 App | LiteLLM Key | RPM, TPM, optional budget | One service crowding out others in the same tenant | 429 |
| 4 Deployment | LiteLLM deployment `rpm` / `tpm` + engine `max_num_seqs` | Per backend | Overrunning a backend; vendor rate limits on external APIs | Routed elsewhere; 429 if all are full |

Setting quotas:

- **TPM matters more than RPM.** A 32k-token request and a 200-token one are both 1 in RPM. TPM is the
  main limit; RPM only stops floods.
- **Tenant quotas may be oversold**, but the gold reservation is not: the sum of gold tenants' TPM ≤ the
  interactive pool's SLO capacity.
- **Budgets control cost, not traffic.** They are periodic and lagging (usage is written
  asynchronously) and cannot stop a one-minute burst.

## SLA tiers and routing

| Tier | Promise | Routed to | Under throttling | Fallback |
|---|---|---|---|---|
| gold | TTFT P95 ≤ 1.5 s, 99.9% availability | Interactive pool | Kept; throttled last | Other deployments of the model → external API |
| silver | TTFT P95 ≤ 3 s, 99.5% availability | Shared pool | Normal limits | Other deployments of the model |
| batch | Done by the deadline | Batch pool / async queue | Throttled first; may queue | Deferred; never falls back to a paid external API |

How it lands:

- The tier is in the Team's metadata and inherited by keys; a request can **lower** its tier with
  `metadata.request_class` (a gold tenant submitting a batch job), never raise it.
- Tier → pool uses LiteLLM tag routing: deployments are tagged `gold` / `silver` / `batch` and requests
  carry their tier's tag.
- Within a tier, replicas are picked by `simple-shuffle` (weighted) or `latency-based-routing`. Until the
  inference layer takes over load balancing (see [architecture](architecture.md#roadmap)), the gateway
  does nothing fancier.

## Metering and chargeback

1. The gateway writes one usage record per request: time, tenant, app, logical model, deployment,
   input / output tokens, cost, latency, status, trace_id.
2. Cost = input tokens × input price + output tokens × output price. Prices live in the model registry:
   internal transfer prices from the [unit cost](inference.md#unit-cost) formula for self-hosted models,
   vendor prices for external ones.
3. The control plane aggregates daily into tenant × app × model × day and bills monthly.
4. **Reconciliation**: external models against the vendor's bill monthly (investigate > 2% difference);
   self-hosted models against actual GPU cost. The gap is the platform's idle cost, reported separately
   and not charged to tenants (otherwise tenants pay for the platform's poor autoscaling).

## Observability

| Layer | Key metrics | Source |
|---|---|---|
| Gateway | Requests, error rate by status, P50/P95/P99 latency, TTFT, throttles, fallbacks, deployments in cooldown | LiteLLM Prometheus metrics + usage table |
| Engine | Waiting, running, KV-cache usage, TTFT / TPOT histograms, pre-emptions, prefix-cache hit rate | vLLM / SGLang `/metrics` |
| GPU | Utilisation, memory, temperature, XID errors, NVLink errors | DCGM Exporter |
| Business | Tokens and cost per tenant, budget burn rate | Usage table |

Aggregation rules (when gauges can be summed, how to weight percentages, time zones) and hop-by-hop isolation: [operating lessons](operations.md).

Metric definitions and common traps: [gateway metrics](../30-deploy/gateway-metrics/README.md);
gateway instrumentation: [LiteLLM instrumentation](../30-deploy/litellm-instrumentation/README.md).

## SLOs and alerts

Alerts are only for things a person must act on now; everything else goes on a dashboard.

| SLO / alert | Condition | Severity | First action |
|---|---|---|---|
| Gold availability | 1-hour error-budget burn rate > 14.4 | Page | Is it one deployment / one vendor? Remove it by hand |
| Gold TTFT | P95 > 1.5 s for 10 min | Page | Check queue depth; is scale-up stuck in cold start? |
| All deployments cooling down | Every deployment of a logical model in cooldown | Page | Is fallback working? Is the backend down as a whole? |
| Budget burn anomaly | Tenant's daily spend > 3× its 7-day mean | Ticket | Contact the tenant: runaway script or leaked key |
| GPU XID errors | Any | Ticket | Drain the node, report hardware |
| Unexpected 499 | 499 share clearly above baseline after excluding known client fixed timeouts | Ticket | Concentrated in one tenant or egress? 499 never counts against the availability SLO |
| KV cache full | > 95% for 15 min | Ticket | Tune `max_num_seqs` or scale; long-context traffic may have leaked into the interactive pool |

## Fallback and failover

| Failure | Detection | Automatic action | What the business sees |
|---|---|---|---|
| One replica down | Engine health check / consecutive failures | Gateway cools the deployment down; K8s recreates the pod | A few requests succeed on retry |
| Whole self-hosted pool down | All deployments in cooldown | Fallback chain to external API (only tenants authorised for external models) | Higher latency, higher cost |
| External vendor down | Error rate / timeouts | Switch to another vendor or the self-hosted pool | As above |
| Context too long | Request tokens > model window | Context-window fallback to a sibling model in the long-context pool | Nothing (or slightly slower) |
| One gateway replica down | K8s probes | Remaining replicas take over (PDB keeps ≥ 2) | In-flight streams break and need a retry |
| PostgreSQL failover | Connection errors | Cached keys keep working (see [architecture](architecture.md#ha-topology)) | Nothing; new keys briefly unusable |
| Platform-wide overload | Interactive queue high for long | Throttle batch first, then silver; protect gold | Batch and silver get 429 |

The fallback chain **never** crosses a compliance boundary: a tenant without external-model
authorisation gets a 503 when the self-hosted pool is down, not a silent hand-off to a vendor.

## Go-live checklist

Before a new business goes live or a new model goes GA:

- [ ] Tenant, apps and model access issued as declared; keys delivered over a secure channel
- [ ] Tenant and app TPM / RPM / budget set from a capacity estimate, not defaults
- [ ] Peak RPS and mean input / output lengths recorded; [capacity plan](inference.md#capacity-planning) updated
- [ ] SLA tier decided; routing tags correct
- [ ] Fallback chain confirmed: external models allowed or not; if not, the business knows how to handle 503
- [ ] Dashboard has a view for the tenant; budget-alert recipients configured
- [ ] Error semantics (401 / 403 / 429 / 503 / 504) communicated; retry policy reviewed
- [ ] One drill done: remove a deployment, hit a limit once; behaviour as expected
- [ ] Compliance: no prompts or answers in logs; written approval for cross-border / external model use
