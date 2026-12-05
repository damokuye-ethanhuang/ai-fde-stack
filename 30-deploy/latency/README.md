# The first token is three different numbers

**English** · [简体中文](README.zh-CN.md)

Somebody puts a first-token number on a slide. The customer says users wait far longer than that.
Both sides are telling the truth, because they measured from different places: one at the gateway,
one at the browser. Until you say which place you measured from, the argument has no answer.

This post is about measuring the same request in three places, and about the cases where the thing
you call the first token is not the first thing the user sees.

![Request timeline split into queue, prefill, decode and network, with three vantage points marked](diagram.svg)

## Three places to stand

| Where | How it is measured | What it tells you |
|---|---|---|
| Engine | the serving engine's own metrics | queueing and prefill inside the box |
| Gateway | `completionStartTime − startTime` in `LiteLLM_SpendLogs` | everything the gateway can see, including upstream time |
| Client | first byte, or first visible delta, minus request start | what the person at the keyboard waits for |

A gateway number compared against a client number describes the network and the proxy. That is a
useful comparison, but it is not a model comparison, and it should not be reported as one.

One more thing before going further: **a buffered response has no first-token time.** LiteLLM writes
`completionStartTime` when a non-streamed response completes, so `completionStartTime − startTime` is
the whole request. Run the same SQL over buffered rows and you will get a number that looks like a
first-token time and is not one. Filter to `stream = 'true'` before you trust either TTFT or TPOT.

## Splitting one request

For a streaming request, `completionStartTime` cuts the timeline in two:

```
wait       = completionStartTime − startTime     -- queue, prefill, first token
generation = endTime − completionStartTime       -- decode
```

That split is usually the most useful thing on the whole dashboard, because the two halves have
different fixes. If `wait` dominates, more replicas or a shorter queue helps; a faster model barely
moves it. If `generation` dominates, it is decode speed and output length, and the fix is on the
model or the prompt side.

I have seen teams optimise the model for weeks on an end-to-end number that was almost entirely
queueing. Splitting it first would have pointed at capacity in an afternoon.

`endTime − startTime` is also stored as `request_duration_ms`, equal within a millisecond. Report one
or the other, not both as if they were different metrics.

## Three things that get called "first token"

**Reasoning models.** The first delta is reasoning content, not an answer. The user watches a blank
screen while the model thinks. If you measure TTFT on such a model, define a second number, the first
delta that is actual content, and report it alongside. The gap between the two is the wait the user
actually feels, and no gateway dashboard shows it.

**Tool calls.** The first delta can be a `tool_calls` fragment with no text at all. A chat UI renders
nothing; an agent loop starts working. The bytes are the same, the meaning is not. Decide which one
you are measuring and write it down.

**Buffered proxies.** The gateway finishes sending, the client sees the first bytes seconds later.
Nothing in the spend logs knows about this gap. It only shows up in a client-side measurement, which
is the next section.

## Measuring it yourself

Two commands cover most arguments. First, the gateway side:

```bash
curl -sN -o /dev/null -w 'ttfb=%{time_starttransfer}s total=%{time_total}s\n' \
  -H "Authorization: Bearer $KEY" -H 'Content-Type: application/json' \
  -d '{"model":"my-agent","stream":true,"messages":[{"role":"user","content":"hi"}]}' \
  "$BASE/v1/chat/completions"
```

Then the client side, event by event. [`probe_sse.py`](probe_sse.py) is a small stdlib-only script
that streams a request and records six timestamps: request sent, first byte off the wire, first
complete SSE event, first reasoning delta, first content delta, and end of stream.

```bash
python probe_sse.py --url "$BASE/v1/chat/completions" --key "$KEY" \
       --model my-agent --runs 5
```

One run is a coin flip, so it runs the request several times and prints the median. The first-byte
column is the one that catches proxy buffering: if it arrives much later than the request, you are
looking at a proxy problem, not a model problem.

When the gap turns out to be buffering, the usual suspects are nginx (`proxy_buffering off`, or
`X-Accel-Buffering: no` from the app), gzip on `text/event-stream`, a load balancer that coalesces
small chunks, and an application that does not flush after every event. Rule them out one at a time;
each has a different owner.

## TPOT, and the rows you should not average

TPOT is decode speed per sequence: how long each token after the first one took. The formula is

```
TPOT = (endTime − completionStartTime) / completion_tokens
```

The tricky part is not the formula, it is the rows you leave out. Four filters do most of the work:

- `stream = 'true'` — buffered rows have one generation window and will produce absurd TPOT values.
- `completionStartTime > startTime` — some providers do not report a first-token time, and the
  subtraction then goes to zero or negative.
- the generation window is at least a second — shorter windows amplify timestamp jitter.
- `status = 'success'` and `completion_tokens > 0` — failed rows report zero tokens and drag every
  average down.

Even with clean rows, TPOT is a per-sequence number. A shift toward shorter answers raises the
average with an unchanged engine, so compare it within output-length buckets before calling a
regression. And TPOT deliberately excludes the first token, which makes it a bad proxy for how fast
the answer appears on screen.

## What to alert on

I would not put a threshold on gateway TTFT alone; it moves with queueing that can be perfectly
normal at peak. The signals I would alert on, with thresholds taken from your own SLO rather than
from a blog post:

- client TTFT p95 — the only latency number a user experiences;
- TPOT p95 per model group, for answers above some minimum length — catches engine and load
  regressions that TTFT misses;
- the difference between client and gateway p95 — makes the network and proxy tax visible;
- the share of requests whose TTFT exceeds the point where clients start timing out.

## Before quoting a TTFT

- Which of the three places was this measured from?
- Is the row streamed? Buffered rows have no TTFT.
- Is `status = 'success'` applied?
- For TPOT, is the generation window at least a second?
- Does the model emit reasoning first? Then what is the first-content time?
- Was the first delta content, or a tool call?
- Was the proxy checked with `curl -N` and the probe?
- Is this p50, p95 or a mean, and over what mix of output lengths?
