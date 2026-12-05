# End-to-end TTFT/TPOT: one number hides four problems

**English** · [简体中文](README.zh-CN.md)

Every latency argument in an AI delivery starts the same way: someone puts "TTFT: 0.8s" on a slide,
the customer says "our users see 3 seconds", and the next two weeks go into defending a number
nobody can reproduce. The number is not wrong. It was measured at one of three points and reported
as if it came from all three.

This page defines the three, gives the formulas that survive contact with real rows, and ships a
probe you can run against any OpenAI-compatible endpoint.

![hand-drawn: request timeline split into queue, prefill, decode, network, with the three vantage points marked](diagram.svg)

## The request, in five stages

```
t0 ── queue ──▶ t_prefill ──▶ t_first_token ──▶ t_last_token ──▶ t_client_done
     └── gateway in-flight ┘  └──── decode ────┘  └ network/render ┘
```

| Stage | Owner | What it looks like when it is the problem |
|---|---|---|
| Queue | gateway / serving stack | TTFT grows with concurrency, TPOT stays flat |
| Prefill | engine | TTFT grows with input length, TPOT flat, GPU busy |
| Decode | engine | TPOT grows, TTFT normal, output looks "slow" |
| Network / buffering | proxy, client | gateway says 0.8s, client says 3s |
| Render | client app | bytes arrive on time, screen updates late |

**One measurement cannot separate these.** That is the whole page.

## Three TTFTs, three owners

| Name | Measured where | Formula (streaming rows) |
|---|---|---|
| Engine TTFT | vLLM / SGLang metrics | first-token timestamp − engine receive time |
| Gateway TTFT | `LiteLLM_SpendLogs` | `completionStartTime − startTime` |
| Client TTFT | the caller | first byte or first visible delta − request start |

Rules that are not negotiable:

- **Non-streaming rows have no TTFT.** `completionStartTime` is written at completion for a buffered
  response, so `completionStartTime − startTime` is the whole request, not a first-token time.
  Reporting it as TTFT understates nothing and misleads everything.
- **`E2E ≡ request_duration_ms`** (`endTime − startTime`, equal within 1 ms). Never show both and
  call them different things.
- **Only compare like vantage points.** A gateway TTFT against a client TTFT is a network story, not
  a model story.

## TPOT, and the guards that make it honest

TPOT is per-sequence decode speed: how long each *additional* output token took after the first.

```sql
-- TPOT per model group, with every guard that matters
SELECT model_group,
       percentile_cont(0.50) WITHIN GROUP (ORDER BY tpot_ms) AS p50,
       percentile_cont(0.95) WITHIN GROUP (ORDER BY tpot_ms) AS p95
FROM (
  SELECT model_group,
         (EXTRACT(EPOCH FROM ("endTime" - "completionStartTime")) * 1000)
           / NULLIF(completion_tokens, 0) AS tpot_ms
  FROM "LiteLLM_SpendLogs"
  WHERE "startTime" > now() - interval '24 hours'
    AND status = 'success'                              -- failed rows carry 0 tokens
    AND proxy_server_request->>'stream' = 'true'        -- buffered rows are not TTFT
    AND "completionStartTime" > "startTime"
    AND EXTRACT(EPOCH FROM ("endTime" - "completionStartTime")) >= 1  -- ≥1s window
    AND completion_tokens > 0
) t;
```

Each guard exists because of a real failure:

- **`stream = 'true'`** — a buffered response has a single generation window; without this filter,
  TPOT reaches 10⁴–10⁵ tokens/s and the mean becomes nonsense.
- **`completionStartTime > startTime`** — some providers do not report a first-token time; the
  subtraction then yields zero or negative.
- **window ≥ 1 s** — short windows amplify timestamp jitter by orders of magnitude.
- **`status = 'success'`** — failed rows report `prompt_tokens = completion_tokens = 0`; averaging
  them in drags every token metric down.
- **short outputs** — a 20-token answer's TPOT is dominated by the first token; bucket by output
  length before comparing periods, or the mix shift will look like a regression.

Gateway TTFT, same discipline:

```sql
SELECT model_group,
       percentile_cont(0.50) WITHIN GROUP (ORDER BY ttft_ms) AS p50_ms,
       percentile_cont(0.95) WITHIN GROUP (ORDER BY ttft_ms) AS p95_ms
FROM (
  SELECT model_group,
         EXTRACT(EPOCH FROM ("completionStartTime" - "startTime")) * 1000 AS ttft_ms
  FROM "LiteLLM_SpendLogs"
  WHERE "startTime" > now() - interval '24 hours'
    AND status = 'success'
    AND proxy_server_request->>'stream' = 'true'
    AND "completionStartTime" > "startTime"
) t;
```

> With prompt logging off, both filters on `proxy_server_request` stop working — see
> [LiteLLM instrumentation](../litellm-instrumentation/README.md) for putting the stream flag into
> `spend_logs_metadata`.

## Splitting E2E: where the time actually goes

`completionStartTime` cuts every streaming request into **wait** and **generation**:

```
wait       = completionStartTime − startTime      (queue + prefill + first token)
generation = endTime − completionStartTime        (decode)
```

In one production gateway, the split looked like this — anonymised magnitudes, 7-day window:

| Share | Stage | Reading |
|---|---|---|
| ~90% | wait before the first token | queue-dominated; adding GPUs helps, a faster model does not |
| ~10% | generation | the part users perceive as "typing" |

Two consequences worth internalising:

1. **E2E is a queue metric, not a typing speed.** Sizing capacity from E2E overestimates the time
   text is on screen by roughly an order of magnitude.
2. **Typing time should be computed from decode only**: `completion_tokens × TPOT`, never from E2E.
   Measured decode on the same deployment averaged ≈34 ms per output token.

And when the top-line E2E changes, check the filter before the model: excluding prompts under 500
tokens moved the same day's average from 12.2 s to 17.3 s while nothing about the service changed —
the metric had simply stopped counting the small, fast half of the traffic.

## The three ways a "first token" lies

**1. Reasoning models.** The first token is reasoning, not an answer. Your user stares at a blank
screen until the reasoning block ends. Report **TTFT-Visible** — first delta that is actual content —
alongside TTFT:

```
TTFT-Visible = first content delta − request start
```

On a streaming endpoint that emits a reasoning block first, the gap between TTFT and TTFT-Visible is
the entire perceived wait, and it is invisible in every gateway dashboard.

**2. Tool calls.** The first delta can be `tool_calls`, with no text at all. A chat UI renders
nothing; an agent loop starts working. Same bytes, different meaning — decide which one you are
measuring and say so.

**3. Buffered proxies.** Bytes leave the gateway, the client sees them seconds later. That gap is
not visible in `LiteLLM_SpendLogs` at all; only a client-side probe finds it.

## Proxy buffering checklist

The classic symptom: gateway TTFT 0.8 s, user-perceived 3 s, both "correct".

- **nginx**: `proxy_buffering off;` for the SSE location, and `proxy_read_timeout` longer than the
  answer. Alternatively send `X-Accel-Buffering: no` from the app.
- **gzip**: compressing a stream delays flushes; either disable it for `text/event-stream` or accept
  the buffering.
- **HTTP/2 through a load balancer**: some LBs coalesce small chunks; test with and without.
- **App**: flush after every event, no intermediary `StringIO`; `Cache-Control: no-cache`,
  `Connection: keep-alive`, and no `Content-Length` on a stream.
- **Client**: `curl -N` (no buffer), SDKs that do not accumulate the full body before yielding.

A two-command check that settles it:

```bash
# gateway-side timing (what the dashboard sees)
curl -sN -o /dev/null -w 'ttfb=%{time_starttransfer}s total=%{time_total}s\n' \
  -H "Authorization: Bearer $KEY" -H 'Content-Type: application/json' \
  -d '{"model":"web-search","stream":true,"messages":[{"role":"user","content":"hi"}]}' \
  "$BASE/v1/chat/completions"

# client-side first content, per event (what the user feels)
python probe_sse.py --url "$BASE/v1/chat/completions" --key "$KEY" --model web-search
```

## The probe: `probe_sse.py`

A stdlib-only script (no SDK, no dependencies) that streams a request and records five timestamps:

| Timestamp | What it means |
|---|---|
| `t_sent` | request written to the socket |
| `t_first_byte` | first bytes off the wire — catches proxy buffering |
| `t_first_event` | first complete SSE event — catches framing delays |
| `t_first_reasoning` | first `reasoning_content` delta (reasoning models) |
| `t_first_content` | first real `content` delta — **TTFT-Visible** |
| `t_done` | `[DONE]` or connection close |

```bash
python probe_sse.py --url http://localhost:8000/v1/chat/completions \
       --key "$KEY" --model web-search --runs 5
```

It prints one table per run plus the median across runs, because a single run is a coin flip. Use it
to answer the only question that matters in a latency dispute: *at which stage did the time go?*

## TPOT caveats that change conclusions

1. **TPOT is per sequence, not per deployment.** A mix shift toward short answers raises the mean
   with an unchanged engine. Bucket by output length first.
2. **The first token is excluded by construction.** `(last − first) / (n − 1)` hides the wait; that
   is correct for decode, wrong for "user-perceived speed".
3. **Aggregates cannot prove a regression.** A TPOT alert is a prompt to look at engine `running` /
   `waiting` / `kv_cache` and at output-length buckets — not a verdict.
4. **Long context slows prefill, not decode.** If TPOT is flat and TTFT rises with input size, you
   are paying for prefill; caching and chunking are the levers, not the model.

## What to alert on

| Signal | Threshold starting point | Why this one |
|---|---|---|
| Client TTFT p95 | your SLO, per product | the only number a user experiences |
| TPOT p95, per model group, output ≥ 100 tokens | 2× 7-day baseline | catches engine and load regressions |
| Gateway TTFT p95 minus client TTFT p95 | > 500 ms | the network/buffering tax, made explicit |
| Share of requests where TTFT > 30 s | any sustained rise | timeouts and client retries start here |

Do not page on gateway TTFT alone: it moves with queueing that may be entirely normal at peak.

## Checklist before you quote a TTFT

- [ ] Which vantage point is this — engine, gateway, or client?
- [ ] Is this a streaming row? (non-stream has no TTFT)
- [ ] Is `status = 'success'` applied?
- [ ] Is the window ≥ 1 s for TPOT?
- [ ] Does the model emit reasoning first? If so, what is TTFT-Visible?
- [ ] Is the first delta content, or a tool call?
- [ ] Was the proxy buffering tested with `curl -N` and the probe?
- [ ] Is it p50, p95, or a mean — and over what output-length mix?
