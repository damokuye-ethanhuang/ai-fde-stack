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
| 11 | User requests vs LLM calls | rows ÷ calls per turn (an agent turn is 2 calls) | SpendLogs + app knowledge | reporting calls as requests |
| 12 | Thinking effort / on-off | `metadata->'spend_logs_metadata'` (no column exists) | gateway instrumentation | expecting it in `proxy_server_request` when prompts are off |

> In most deployments the wait before the first token dominates E2E, not generation. An E2E-only
> dashboard sends the whole team to optimise the wrong layer; split TTFT from TPOT before you
> optimise anything.

> This page measures at the gateway. For the client side, the split between queue and decode, and a
> probe that separates the three TTFTs: **[end-to-end TTFT/TPOT](../latency/README.md)**.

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


## When prompts are not stored (the usual enterprise setting)

`store_prompts_in_spend_logs` is `false` in most customer deployments, and once it is, everything that
used to be read out of the request body is gone: `proxy_server_request`, `messages`, `response` are
not written (or written as `{}`). These panels break silently, not loudly:

| Panel / metric | Depends on | Breaks when prompts are off |
|---|---|---|
| Stream completion rate | `proxy_server_request->>'stream'` | stream flag unreadable |
| Streaming vs non-streaming latency split | same | modes become indistinguishable |
| Images processed | `image_stat_metadata` **or** an `image_url` probe in the body | the fallback disappears (metadata path still works) |
| Tools / tool-call counts | request body `tools` | unreadable |
| Thinking effort, thinking on/off | request body parameters | unreadable — there is no column for either |

Keep prompts off and still get the numbers: emit the fields into `spend_logs_metadata`. Only keys in
the `SpendLogsMetadata` allowlist survive, so `metadata.spend_logs_metadata` is the one place custom
keys can live. Full scheme, callback snippet and SQL:
**[LiteLLM instrumentation](../litellm-instrumentation/README.md)**.

Rule of thumb: **columns and `usage_object` survive; the request body does not.** Any panel whose SQL
mentions `proxy_server_request` or `messages` should be treated as "only valid when prompt logging is
on", and labelled that way in the dashboard description.

## What a real dashboard panels

The panel set below is the one running against LiteLLM SpendLogs in production — a single Postgres
datasource, no Prometheus. It is worth copying because it answers business questions, not just
infrastructure ones.

### 1. Attribution: `model_group` is not a client

One `model_group` can serve several clients, and one user request can be two billed calls (planning +
answer). Three rules that took iterations to get right:

- **Business label**, not raw model: map several physical model ids into one product line with a
  `CASE`, plus an explicit override for a dedicated `api_key`.
- **Requests ≠ rows.** For an agent that makes two LLM calls per turn, the request panel divides by
  two — `FLOOR(COUNT(*) / 2.0)`. Reporting rows as "requests" inflates traffic 2×.
- **Client** comes from `request_tags->>0` with `User-Agent:` stripped: that is how you attribute
  traffic when one key serves many callers.

### 2. An error rate operators can act on

A raw `status='failure'` ratio pages people for the customer's own malformed requests. The production
version excludes client-side parameter errors — `BadRequestError`, `UnsupportedParamsError`,
`AuthenticationError`, codes 400/401/403, and a regex over known messages ("invalid model name",
"not a multimodal model", "at most N image", …) — and reports success rate over the remainder.
Client errors still appear in the failure *list*, they just do not move the headline number.

### 3. Latency panels that survive a model change

- **TTFT per input token** (`ms/input token`): normalises away prompt size, so a week-over-week
  comparison means something.
- **TPOT per output token** (`ms/output token`): the decode speed; label the approximation in the
  title, because `(last − first) / (n − 1)` hides the first-token wait.
- **Non-streaming requests have no TTFT.** Panel them separately, normalised per 1k tokens, or the
  two modes silently average into a number that describes neither.
- **E2E only over `prompt_tokens >= 500`** — otherwise thousands of one-line pings drag the mean
  down and hide the load that actually hurts.

### 4. Load and cost

| Panel | Expression | Why |
|---|---|---|
| Tokens in / out | `SUM(prompt_tokens)`, `SUM(completion_tokens)` by business label | the two halves have different prices |
| Max output per request | `MAX(completion_tokens) WHERE status='success'` | failures report 0 tokens and would hide the true max |
| Long-context load | `AVG(prompt_tokens) WHERE prompt_tokens >= 800 AND status='success'` | short requests say nothing about context pressure |
| Cache hit rate | `SUM(cached_tokens) / SUM(prompt_tokens)` | the cheapest lever on the bill |
| Business sheet | totals + avg/max input/output in K tokens | the table finance reads |

### 5. Modality and capacity

- **Images**: prefer `metadata->'spend_logs_metadata'->'image_stat_metadata'->>'image_count'`, fall
  back to a JSONPath probe for `{"type":"image_url"}` in the request body, else 0.
- **Peak hour**: requests and tokens grouped by `EXTRACT(hour FROM ...)` in the operator's timezone.
  It is the only panel that tells you when to scale, and the only one that needs local time.

### 6. Triage, not just dashboards

The last 200 failures with `error_class`, `error_code` and `error_message` — plus the last 500 image
requests with client, model and image count. A dashboard without a "show me the bad rows" panel sends
people back to `grep`.

## Queries worth stealing

```sql
-- success rate excluding client parameter errors (headline number)
SELECT 100.0 * COUNT(*) FILTER (WHERE status = 'success')
       / NULLIF(COUNT(*) FILTER (
           WHERE status = 'success'
              OR NOT (metadata->'error_information'->>'error_class'
                      IN ('BadRequestError','UnsupportedParamsError','AuthenticationError')
                      OR metadata->'error_information'->>'error_code' IN ('400','401','403'))
         ), 0) AS success_rate
FROM "LiteLLM_SpendLogs"
WHERE "startTime" > now() - interval '24 hours';
```

```sql
-- user requests for an agent that makes 2 LLM calls per turn
SELECT FLOOR(COUNT(*) / 2.0) AS user_requests
FROM "LiteLLM_SpendLogs"
WHERE "startTime" > now() - interval '24 hours'
  AND model_group = 'model';          -- the agent's model group
```

```sql
-- cache hit rate: the cheapest cost lever
SELECT 100.0 * SUM((metadata->'usage_object'->'prompt_tokens_details'->>'cached_tokens')::numeric)
       / NULLIF(SUM(prompt_tokens), 0) AS cache_hit_pct
FROM "LiteLLM_SpendLogs"
WHERE "startTime" > now() - interval '24 hours'
  AND (metadata->'usage_object'->'prompt_tokens_details'->>'cached_tokens') IS NOT NULL;
```

```sql
-- images per day, with a request-body fallback for rows without metadata
SELECT COALESCE(SUM(COALESCE(
         (metadata->'spend_logs_metadata'->'image_stat_metadata'->>'image_count')::int,
         CASE WHEN proxy_server_request->'messages' @? '$[*].content[*] ? (@.type == "image_url")'
              THEN 1 ELSE 0 END,
         0)), 0) AS images
FROM "LiteLLM_SpendLogs"
WHERE "startTime" > now() - interval '24 hours';
```

**Coverage is per upstream, not global.** `cached_tokens` is filled by the provider; one model in a
merged group can report it for every row while another never does. A rate computed over a merged group
then divides by only the rows that carry the field and reads as a cache collapse. Check the fill rate
per physical `model_group` first, and write it in the panel description.

## Two rules for time

1. **Bucket in the operator's timezone, not UTC.** A dashboard whose "today" ends at 03:00 local is
   always being read wrong. Align the bucket expression and the day boundary to the site's zone.
2. **Say which timestamp you group by.** `startTime` groups by when the request started (right for
   traffic), not when it finished (right for latency-weighted cost).

## Five ways these dashboards lie


1. **Averages.** LLM latency is bimodal (cached vs uncached, queued vs not). Only percentiles.
2. **Retries counted as success.** One user request can be two billed calls. Join retries by
   `request_id` before summing spend.
3. **TTFT measured behind a buffer.** nginx `proxy_buffering on`, an SSE-inspecting WAF, or a
   load-balancer that aggregates chunks will all inflate TTFT while the model was fine.
4. **Missing usage on streams.** If the gateway does not forward `stream_options.include_usage`,
   completion tokens default to 0 and your cost chart silently under-reports.
5. **Counting calls as requests.** An agent turn is two LLM calls; a dashboard that reports rows as
   requests doubles the traffic and halves the apparent cost per request — both wrong, both plausible.

## Alerting starting points

These are the signals worth alerting on. The numbers belong to your SLO, not to this page.

| Alert | Signal | Why |
|---|---|---|
| Gateway 5xx | error rate on completions | upstream or model is broken |
| 429s | share of rate-limited requests | quota or capacity, not a bug |
| TTFT p95 | against your own latency SLO | queue pressure or provider degradation |
| Stream completion | share of streams that never reach `[DONE]` | silent truncation, worse than an error |
| Daily spend | against the budget finance agreed | the only alert the business hears |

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
