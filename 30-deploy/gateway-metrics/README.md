# AI gateway monitoring metrics

**English** · [简体中文](README.zh-CN.md)

The gateway is where an enterprise AI stack actually spends money and loses time. Application-level
metrics lie to you for a simple reason: the app knows when it *asked*, not when the model *started
answering*. This page is the metric set I use, where each number comes from, and the four ways these
dashboards are usually wrong.

## The five layers of truth

```
client ──► gateway (LiteLLM / APISIX / nginx) ──► model runtime (vLLM / vendor) ──► app ──► ...
   ▲            ▲                                   ▲
   │            │  spend, tokens, status, TTFT      │  queue depth, KV cache, prefill/decode
   └── E2E latency as the user feels it ────────────┘
```

A number is only trustworthy when you can name its layer. "Latency p95 = 40s" is not a metric; it is
an argument waiting to happen.

## The metric set

| # | Metric | Definition | Source of truth | Usual mistake |
|---|---|---|---|---|
| 1 | Request rate | requests / minute, split by `model` and `api_key` | gateway logs or SpendLogs | aggregating models together |
| 2 | Error rate | 4xx / 429 / 5xx / timeout, **separately** | gateway logs | one "error rate" hides 429 storms |
| 3 | E2E latency | request start → last token, p50/p95/p99 | client or gateway | using the mean |
| 4 | **TTFT** | request start → first token | gateway (`completionStartTime`) | measuring it after a buffering proxy |
| 5 | **TPOT / ITL** | (last token − first token) / (output tokens − 1) | gateway timestamps + usage | dividing by chunk count when usage exists |
| 6 | Tokens in / out | per request, plus `cache_hit` share | SpendLogs | counting only successful calls |
| 7 | **Spend** | `sum(spend)` by key / team / model / day | SpendLogs | forgetting retries and fallbacks |
| 8 | Saturation | inflight requests, queue depth, KV-cache usage | vLLM `/metrics`, app gauge | watching CPU instead |
| 9 | Retry / fallback rate | retried calls / total calls | gateway metadata | counting a retried 200 as one success |
| 10 | Stream completion | streams that reached `[DONE]` / streams started | gateway + client | invisible in error rate |

> On the deployment I measured, **~90% of E2E was queue wait before the first token**, not generation.
> An E2E-only dashboard would have sent the whole team optimising the wrong layer. Always split TTFT
> from TPOT before you optimise anything.

## Where the numbers come from

**LiteLLM SpendLogs (Postgres)** — the cheapest source, already written by the gateway. Columns are
camelCase, so quote them. Verified columns: `request_id, api_key, spend, total_tokens, prompt_tokens,
completion_tokens, startTime, endTime, completionStartTime, model, model_group, cache_hit, status,
request_duration_ms, metadata`. Note there is no `stream` column — read it from
`proxy_server_request->>'stream'`.

```sql
-- E2E vs generation-only, last 24h (percentiles, not averages)
select model,
       count(*) as reqs,
       round(percentile_cont(0.5) within group (order by request_duration_ms)::numeric) as p50_ms,
       round(percentile_cont(0.95) within group (order by request_duration_ms)::numeric) as p95_ms,
       round(percentile_cont(0.95) within group (
         order by extract(epoch from ("endTime" - "completionStartTime")) * 1000)::numeric) as p95_gen_ms
from "LiteLLM_SpendLogs"
where "startTime" > now() - interval '24 hours'
group by model
order by reqs desc;
```

```sql
-- spend per key per day: the chart the finance team actually reads
select api_key, date_trunc('day', "startTime") as day, sum(spend) as usd, sum(total_tokens) as tokens
from "LiteLLM_SpendLogs"
where "startTime" > now() - interval '7 days'
group by 1, 2
order by usd desc;
```

**LTS / gateway access logs** — needed for status codes, 429s and rejected requests that never reach
SpendLogs (a rejected call has no spend row, so error rate from SpendLogs alone is always optimistic).

**vLLM `/metrics`** — engine-side truth: queued requests, GPU KV-cache usage, prefix-cache hit rate.
Use it to answer "is this slow because of us or because the queue is full?"

**Application metrics** (this repo, `20-runtime`) — TTFT/TPOT histograms and inflight gauge, labelled
by requested model. Useful for the client-visible experience; not a substitute for gateway truth.

## Four ways these dashboards lie

1. **Averages.** LLM latency is bimodal (cached vs uncached, queued vs not). Only percentiles.
2. **Retries counted as success.** One user request can be two billed calls. Join retries by
   `request_id` before summing spend.
3. **TTFT measured behind a buffer.** nginx `proxy_buffering on`, an SSE-inspecting WAF, or a
   load-balancer that aggregates chunks will all inflate TTFT while the model was fine.
4. **Missing usage on streams.** If the gateway does not forward `stream_options.include_usage`,
   completion tokens default to 0 and your cost chart silently under-reports.

## Alerting starting points

Thresholds are per-deployment; these are the shapes to alert on, not gospel.

| Alert | Condition (starting point) | Why |
|---|---|---|
| Gateway 5xx | > 1% over 5m | upstream/model is broken |
| 429 rate | > 5% over 5m | quota or capacity, not a bug |
| TTFT p95 | > 2× 7-day baseline | queue pressure or provider degradation |
| Stream completion | < 99% over 15m | silent truncation, worse than an error |
| Daily spend | > 120% of budget | the only alert the business hears |

## Checklist before trusting a dashboard

- [ ] Every panel names its layer (gateway / engine / app / client).
- [ ] Latency panels show p50 **and** p95, never a mean.
- [ ] Errors are split by 4xx / 429 / 5xx / timeout.
- [ ] Spend charts say whether retries are included.
- [ ] TTFT is measured at the same hop the user experiences.
- [ ] One panel answers "is the model slow, or is the queue long?"

## Reference implementations

- Gateway spend/tokens/streaming dashboard: `litellm-operation-dashboard`
- Engine-side (vLLM) observability over LTS logs: `vllm-om-dashboard-dev`
- Application-side TTFT/TPOT/inflight: [`20-runtime/`](../../20-runtime/README.md)
