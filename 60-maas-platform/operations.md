# Operating lessons: how to watch, debug and improve after go-live

**English** · [简体中文](operations.zh-CN.md)

[Back to overview](README.md)

The other documents describe how the platform should be designed; this one records what operating it
taught. The source is a real project: a LiteLLM gateway in front of a managed MaaS, backed by an
inference engine deployed with prefill/decode (PD) disaggregation. Only lessons that transfer to other
platforms are kept; that project's specific numbers and thresholds are not.

## The overriding rule: find the hop first, then fix

A call passes through the client, the load balancer, the model gateway, an inference gateway, a PD
proxy, a prefill node and a decode node. Each hop fails differently and is observed through a different
source. What costs the most time is rarely the fix; it is working out which hop failed. So the first
design requirement is: **every hop can be seen on its own.**

![](diagrams/ops-chain.en.svg)

In this chapter's layering, the inference gateway, PD proxy, P node and D node all belong to the
inference layer (see [architecture](architecture.md)). To the model gateway, inference is not "one
backend" but a multi-hop sub-chain.

## Lesson 1: a hop without logs is where debugging time goes

- **Symptom**: the incidents nobody can explain almost always stall at the hops without logs: the
  client, the managed inference gateway, the PD proxy.
- **Why**: the gateway sees "the request failed", the engine sees "I had no error", and nobody sees the
  hops in between.
- **In the design**:
  - The southbound contract requires a **metadata-only** access log at every hop: request id, model,
    streaming or not, input and output length, status, duration, upstream status.
  - One request id is passed from the gateway entry to the engine and used by every hop.
  - The gateway's own error log is turned on, and someone checks that it actually receives rows.
  - Observability is measured by "how fast can any failure be placed at its hop", not by dashboard count.

## Lesson 2: separate platform faults from client behaviour

- **Symptom**: the largest share of errors is often not a platform fault but clients hanging up, e.g. a
  timeout at a fixed duration, or one session dropping all at once.
- **How to tell**: if disconnect durations are highly consistent while the server successfully handles
  longer requests, the timeout lives in the client or its egress devices, not in the platform.
- **Why it still matters**:
  - If cancellation does not reach the engine, the engine finishes requests nobody wants and burns
    compute (lesson 6);
  - Mixed into availability, these errors distort the platform's numbers.
- **In the design**:
  - "Client closed first" errors such as 499 stay out of the availability SLO; they are tracked as a
    health indicator, with known causes classified and excluded;
  - Long requests are steered to streaming: with data flowing, middlebox idle timeouts rarely fire;
  - Customers get a self-check sheet: SDK timeout, proxy idle timeout, retry policy.

## Lesson 3: tier error codes so customers can self-serve

| Tier | Examples | Who handles it |
|---|---|---|
| Client | Bad parameters, context overflow, invalid or expired key, over limit | Customer, from the handbook |
| Path | Client disconnect, gateway or proxy 5xx | Platform operations |
| Platform | Engine faults, KV transfer failures | Platform and inference team |

Practices learned in operation:

- A request rejected within milliseconds never reached inference: validation of parameters or length
  failed. Payload size only suggests context overflow; the error class decides.
- Rather than failing a too-long request, configure context-window fallback to a long-context model
  (see [governance](governance.md#fallback-and-failover)).
- After key rotation, the usual casualty is an internal tool still on the old key. Rotation includes
  "notify every caller".
- Internet scanners are blocked at the gateway entry with a path allow-list; they never reach model routing or metering.

## Lesson 4: an unrehearsed fallback does not exist

- **Symptom**: the fallback chain is configured, but when it fires the target fails too, and a primary
  failure becomes a user-facing error.
- **Why**: the fallback target carries no traffic day to day, so a broken address, credential or
  capacity problem goes unnoticed.
- **In the design**:
  - Regular fallback drills: inject failure into the primary and prove the fallback succeeds. Until a
    drill passes, fallback does not count as availability protection;
  - Fallback targets get health checks and a minimum of steady traffic;
  - Count two things separately: **re-pointing a group** (a logical name moved to another model, a
    config change) and **fallback** (runtime switching after the primary fails). The first goes through
    change records;
  - Do not detect fallbacks from one field only. Log fields can change meaning across gateway versions;
    also record the fallback response header or callback flag, cross-check, and re-validate after every
    gateway upgrade.

## Lesson 5: an empty response in zero time never reached the engine

- **Symptom**: the gateway reports "upstream response could not be parsed", duration near 0, 0 tokens,
  and the engine shows nothing unusual.
- **Judgement**: the request most likely never reached the engine; some hop in between answered empty
  at once, or the target's address or credentials are wrong.
- **In the design**: bypass the fallback chain and call the target deployment directly to prove it
  works; then add metadata logs to the middle hops (lesson 1). Stability figures for customers report
  the primary path and the fallback path separately; the primary path's numbers must not hide the
  fallback path's problems.

## Lesson 6: cancellation must reach the engine, hop by hop

- **Symptom**: the client left long ago and the engine is still generating.
- **Why**: an engine usually notices a disconnect and aborts when the client is directly connected. Every
  proxy in between is another place where the cancellation can be swallowed.
- **In the design**:
  - The southbound contract makes "propagate client disconnects" mandatory (see
    [architecture](architecture.md#southbound-what-a-backend-must-provide));
  - Verify hop by hop with a controlled experiment: a control group plus forced disconnects, checking
    that each hop stops the request;
  - Count long requests separately and decide whether to limit them or move them to the long-context
    pool (see [ADR-003](adr/003-sla-tiered-pools.md)).

## Lesson 7: PD disaggregation adds new failure modes

- **Role identification**: tell P from D by throughput profile (P: high prompt throughput, near-zero
  generation; D: the reverse), not by instance names.
- **Granularity**: prefill spikes are short; dashboard buckets should match the engine's stats interval,
  or coarse buckets flatten the spikes.
- **New failure types**: waiting on KV transfer, remote KV that never arrives, decode nodes hanging.
  These often log no ERROR and show only as requests stuck too long in one state.
- **Plan capacity separately**: P by prompt-throughput ceiling, D by concurrency and KV watermark. The
  utilisation denominator is the benchmarked knee, not a business assumption (see
  [capacity planning](inference.md#capacity-planning)).
- **Track the open-source engine's known issues**: keep an "issue → affected versions → fixed in → did we
  re-test" table. A closed issue is not a solved problem until you know the fix release and have re-tested
  on your own model and hardware.

## Lesson 8: metric definitions matter more than metric count

| Trap | Do this instead |
|---|---|
| Summing a gauge over time | Summing across instances at one instant is fine (e.g. requests running across a pool); over time use max, average or last |
| Averaging ratios | Ratios such as KV usage or cache hit rate are weighted across instances or time: hit rate = total hits ÷ total lookups |
| Mixed time zones | Sources may use different time bases (UTC vs local); normalise before joining |
| Full-text search on request id | The log platform's tokeniser may split ids so they are not found; pull the raw time window and filter locally |
| Dashboards hiding problems | Bucket size, denominator choice and max-style functions can hide real variation; every panel states its definition |

## Lesson 9: changes outnumber failures

- Dashboards are code: back up before editing, check with a fixed set of queries afterwards, keep a
  version history. Bulk renames are what most often break aggregate queries.
- Retiring a group, a model and a key are three different things with different blast radius and
  audiences; each has its own procedure (see [model lifecycle](model-lifecycle.md)).
- Operational groupings and config are maintained through variables and scripts, never by writing to
  the database.

## Lesson 10: compliance shapes metering

- Not storing prompts and answers is a privacy red line.
- Completed requests get token counts from the backend's `usage`, unaffected. **Only requests cut off
  before `usage` arrives need estimating**, e.g. from payload bytes or KV block counts. Such formulas are
  calibrated per model, block size and language and never carried across environments as-is.
- Keys are shown truncated in UIs; operations accounts have read-only database access; credentials live
  in files with restricted permissions; no document contains internal addresses or secrets.

## From lessons to an operating system

| Area | What to do | Design reference |
|---|---|---|
| Observability | Metadata logs at every hop; one request id end to end; measured by time-to-locate | [Architecture](architecture.md#southbound-what-a-backend-must-provide) |
| Error handling and SLOs | Three error tiers; availability measured at the gateway entry, 5xx only; 499 as a health indicator; automated daily and weekly reports | [Governance](governance.md#slos-and-alerts) |
| Capacity and cost | Long requests managed separately; hop-by-hop cancellation; streaming by default; cache hit rate as a first-class metric; P, D and KV capacity read together | [Inference](inference.md) |
| Reliability | Regular fallback drills; a version matrix for engine known issues; changes through checklists | [Model lifecycle](model-lifecycle.md), [go-live checklist](governance.md#go-live-checklist) |
| Customer success | Timeout guidance, long-context practice, error-code self-check sheet | [Architecture](architecture.md#northbound-what-the-business-calls) |

Reusable tooling shapes: three kinds of dashboard (gateway business, engine metrics, entry errors), a
single-request end-to-end trace script, the controlled-experiment method (control group plus forced
disconnect), and all of the above written up as skills so the next project can reuse them.

How these lessons become default platform capabilities, and in which phase: [from operating lessons to product capabilities](README.md#from-operating-lessons-to-product-capabilities) in the overview.
