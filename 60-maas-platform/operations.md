# Operations and fault isolation: the seven hops of one call

**English** · [简体中文](operations.zh-CN.md)

[Back to overview](README.md)

The other documents say how the platform should be designed; this one says how to watch it and how to
debug it once it is live. It comes from a real project's operations review: a LiteLLM gateway in front of
a cloud MaaS, backed by vLLM (vllm-ascend) running prefill/decode-disaggregated on Ascend. Every number is
that project's measurement and must be re-measured elsewhere; customers, IPs and keys are removed.

## The one-line summary

> A call crosses seven hops: client → ELB → LiteLLM → MaaS gateway → PD proxy → P node → D node. Each hop
> fails differently and is observed through a different source. Operations is not "fixing the model"; it
> is **first deciding which hop failed**.

In this chapter's layering, the ELB is the edge, LiteLLM is the model gateway, and the MaaS gateway, PD
proxy, P node and D node all sit inside the inference layer (see [architecture](architecture.md)). So to
the gateway, the inference layer is not "one backend" but a four-hop sub-chain. That is why the
southbound contract asks every hop to pass the request id through and to propagate client disconnects.

## 1. Seven hops and their sources

![](diagrams/ops-chain.en.svg)

| Hop | Source | Key signals | Typical failure |
|---|---|---|---|
| Client | No direct logs; inferred from ELB `request_time`, UA and disconnect time | Wall-clock timeout, UA | Disconnect at a fixed duration (390 s here), very long requests |
| ELB | Access log: `status` / `request_time` / `upstream_status` / `bytes_sent` | 499, 4xx, 5xx, `bytes_sent=0` | 499 (client hung up first) |
| LiteLLM | SpendLogs (PostgreSQL), error log | Status, error class, requested vs served model, fallback | 400 / 401 / 500, fallback |
| MaaS gateway | **Gap: no logs** | — | Empty response, 502 |
| PD proxy | **Gap: no logs** | — | Dispatch failure, cancellation not propagated |
| P node | Engine's periodic stats log lines | Prompt throughput, prefix-cache hit rate, queue | Queueing, prefill saturation |
| D node | Engine stats lines + stdout | Running, KV-cache usage, KV transfer state | Hangs, KV dead-wait |

**The three black boxes (client, MaaS gateway, PD proxy) cause most "we can't tell" incidents.** Closing
them is priority one (section 3.1).

## 2. Eight classes of problem

Each class states the symptom (with numbers), how to judge it, what to do, and what the original outline
got wrong.

### 2.1 Client behaviour (the largest class)

| Symptom | Data |
|---|---|
| Fixed wall-clock 499 | 25.2 a day, 252 over 10 days; disconnect-time σ = 0.19 s, 94 at exactly 390.0 s |
| Scattered disconnects | Between 136 and 364 s; 68% are one session dropping in the same second |
| Very long success | Longest SpendLogs entry 752.7 s, returned successfully |

**Judgement**: a 752.7 s request succeeded, so nothing on the server path enforces 390 s; a duration this
consistent means **a fixed timeout on the client or its egress** (SDK setting, client-side proxy or
firewall idle timeout). It is not a platform fault, but it cannot just be ignored:

- After the client hangs up, the engine often keeps computing (see 3.3, "wasted compute"), and the
  platform pays for it;
- Non-streaming requests that send no bytes for a long time are the ones that hit middlebox idle
  timeouts. With streaming, data keeps flowing and those timeouts usually stop firing.

**Action**: give the customer a script and checklist (3.5); move long requests to streaming; find out on
the customer side which hop sets 390 s.

> Correction: the outline said "not a fault". Now: "**not a platform fault, but counted separately and
> managed**", because it wastes compute and gets miscounted into availability.

### 2.2 Invalid requests

| Status | Data (3 days) | Judgement |
|---|---|---|
| 400 | 42, all `POST /v1/chat/completions`, rejected within 0.02–1.1 s, 38 from the customer's egress; some payloads > 1 MB | Immediate rejection means validation failed before inference. Large payloads are **suspected** context overflow; confirm with the error message |
| 401 | 14, of which 11 from an internal tool still on an old key | Key rotated but not propagated to the caller |
| 404 | 9, of which 7 internet scanners (`/xmldata`, `/vimService`, `/sanproject`) | Scan traffic; block at the edge |

**Action**: a standard error-code handbook customers can self-serve from; configure context-window
fallback (`context_window_fallbacks`, see [governance](governance.md#fallback-and-failover)) instead of a
bare 400; block scanners at Envoy / ELB with a path allow-list so they never reach the gateway.

> Correction: the outline equated "> 1 MB payload" with context overflow. Size only raises suspicion; the
> error class confirms it. Bytes per token vary a lot between Chinese, English and JSON structure (see the
> calibration note in section 4).

### 2.3 Routing and fallback

- **Fallback chains**: `v41 → glm53`, `0731 → v41`, `glm53-flash → glm53`.
- **Frequency**: 15 in 24 hours, 80 in 7 days.
- **Outcome**: all 6 observed fallbacks **failed** (500, 0 ms, empty response).
- **Two things easily confused**: re-pointing a group (e.g. sending group 0731 to v41) is a config
  change; a fallback is runtime switching after the primary fails. Count them separately.

**How fallbacks were detected**: the project used "requested model ≠ served model group" in SpendLogs,
not `model_map_information`. It works, but it also counts group re-pointing, and field meanings change
across LiteLLM versions. So:

1. After every LiteLLM upgrade, re-validate the rule with one injected fallback;
2. Also record LiteLLM's fallback response header (`x-litellm-attempted-fallbacks`) or the fallback flag
   in callbacks, and cross-check the two sources;
3. Re-pointing always goes through change records; exclude change windows when counting fallbacks.

> Correction: the outline filed "all 6 fallbacks failed" under "gaps". It is actually **the top reliability
> issue**: the fallback chain does not work, so a primary failure becomes a user-facing error. Until a
> fallback drill passes, fallback cannot be counted as availability protection (3.4).

### 2.4 Upstream and gateway

- **Symptom**: 500 with `Expecting value: line 1 column 1 (char 0)`: LiteLLM got an empty upstream body
  and JSON parsing failed.
- All 6 were on the fallback path, 0 ms, 0 tokens; nothing abnormal in vLLM logs.
- **Judgement**: 0 ms plus an empty body means the request most likely **never reached the engine**:
  either the MaaS gateway answered empty at once, or the fallback target's address or auth is wrong.
  The MaaS gateway has no logs, so we cannot tell which.
- **Action**: call the fallback target's deployment directly (bypassing the chain) to prove it works;
  then turn on LiteLLM's error log and add gateway metadata logs (3.1).

> Correction: the outline said "steady-state 5xx = 0 (3-day window), usable as stability evidence" and
> also "6 fallback 500s"; the two contradict. Precisely: **primary-path 5xx was 0 over 3 days; the fallback
> path had 6 5xx in 7 days and a 0% success rate.** Stability evidence for customers must state both.

### 2.5 Engine and PD disaggregation

- **Telling P from D**: use the throughput profile (P: high prompt throughput, near-zero generation; D:
  the reverse), not the `role-N` suffix in instance names, which need not match the actual role.
- **Granularity**: look at P nodes in 10 s buckets. The engine prints stats about every 10 s by default;
  5-minute buckets flatten prefill spikes by one to two orders of magnitude.
- **Known issues (vllm-ascend, numbers verified)**:

  | Number | Type / state | Content | Relevance |
  |---|---|---|---|
  | [#19562](https://github.com/vllm-project/vllm-ascend/issues/19562) | Issue, **closed** | Requests hitting the KV pool wait forever in `WAITING_FOR_REMOTE_KVS`, no ERROR log (reported on kimi-k3) | Same symptom; confirm the fix release and re-test on this project's model |
  | [#21486](https://github.com/vllm-project/vllm-ascend/issues/21486) | Issue, **closed** | Intermittent, low-probability D-node hang under GLM-5.3-Flash W8A8 stress | Same symptom; confirm the fix release, upgrade, re-test |
  | [#25169](https://github.com/vllm-project/vllm-ascend/pull/25169) | **PR, not merged** | Ignore unselected MultiConnector requests in AscendStore async load | A fix, not a crash report; track its merge and release |

- **Capacity**: one P instance ≈ 92k tokens/s of prompt throughput.

> Corrections:
> 1. The outline called #25169 a "MultiConnector crash". It is an **unmerged fix PR** for KV-pool async-load filtering.
> 2. #19562 and #21486 are both closed. Tracking should move from "waiting for a fix" to **"confirm the fix release, upgrade, re-test"**.
> 3. "Utilisation denominator 96/200 is a business assumption" should be the benchmarked knee capacity
>    (definition in [inference](inference.md#benchmark-definitions)); business assumptions are for planning,
>    not for computing utilisation.

### 2.6 Observability semantics (the easiest traps)

| Trap | Do this instead |
|---|---|
| Summing a gauge over time | A gauge is an instantaneous value. Summing **across instances at one instant** is right (total running across a pool); summing **over time** is meaningless. Over time use max / avg / last |
| Averaging percentages | Ratios such as KV usage and prefix hit rate must be **weighted** across instances or time: hit rate = Σhits / Σlookups, not the mean of per-instance rates. Max is fine for one instance's trend |
| Mixed time zones | ELB `__time` is UTC; message bodies are UTC+8. Normalise before joining |
| Full-text search on request id | The log platform's tokeniser may split request ids, so full-text search misses them. Pull the raw time window and filter locally |
| Dashboard traps | Bucket size, choice of denominator, `greatest()` and similar functions hide real variation. Every panel states its definition |

> Correction: "never sum a gauge" was too broad; it is "never sum a gauge over time". "Percentages only
> max/avg" becomes "weight them across instances".

### 2.7 Changes and configuration

- A bulk dashboard rename broke an aggregate query: deleting 0731 cut an `or` clause. Export a backup
  before editing dashboards and check with a fixed set of regression queries afterwards.
- Retiring a group, a model and a key are three different things with three procedures (see retirement in
  [model lifecycle](model-lifecycle.md)).
- Key groups are maintained through the Grafana variable `key_group` plus a script, never by writing to
  the database.
- Dashboards are versioned: every change keeps a vN backup.

### 2.8 Security and compliance

- **No prompts on disk** is a privacy red line.
- Keys are shown with only the first 12 characters in UIs and reports.
- Read-only database access; credentials in files with mode 600; no private IPs or secrets in skill docs.

> Correction: the outline said "no prompts on disk means tokens can only be estimated". For completed
> requests, token counts come from the backend's `usage`, regardless of prompt storage; **only requests
> that were cut off or failed without `usage`** need estimating (the formulas in section 4 exist for them).

## 3. Five lines of work

### 3.1 Close the observability gaps (top priority)

- Add **metadata-only logs** to the MaaS gateway and PD proxy: `request_id / model / stream / max_tokens / prompt_tokens / status / duration / upstream_status`.
- Turn on LiteLLM's error log (`LiteLLM_ErrorLogs` is currently empty).
- One trace id end to end: client → ELB → LiteLLM → MaaS gateway → PD proxy → engine, passed through by every hop.
- **Goal**: any failure located to its hop within 3 minutes.

### 3.2 Error-handling SOP and SLOs

- Three error tiers: client-side (400 / 401 / 403 / 429), path-side (499 / 5xx), platform-side (engine).
- SLOs (aligned with [governance](governance.md#slos-and-alerts)):
  - **Availability**, measured at the ELB: 1 − 5xx / all requests, target ≥ 99.9%; 4xx excluded.
  - **Latency**: P99 TTFT and end-to-end duration, per SLA tier.
  - **499 is a health indicator, not an SLO**: classify the known fixed wall-clock cluster (390 s)
    separately, and alert when the remaining "unexpected 499" exceeds 2%.
- Daily and weekly reports are already generated by a scheduled job.

> Correction: the outline made "499 rate < 2%" an SLO. 499s are mostly the client's decision; as an SLO
> the platform would carry the blame for customers' timeout settings. It is now a health indicator with
> known causes excluded.

### 3.3 Capacity and cost

- **Long requests**: count requests over 300 s separately and decide whether to limit them or move them
  to the long-context pool (see [ADR-003](adr/003-sla-tiered-pools.md)).
- **Wasted compute**: the engine finishes requests the client already abandoned. Measured: client gone
  at 30 s, engine ran another 69 s. Cause: cancellation is not propagated hop by hop (vLLM aborts a
  request when a directly connected client disconnects, but every proxy in between is another place
  where the cancellation can be swallowed). **Action**: verify propagation hop by hop with the controlled
  experiment in section 4.
- **Promote streaming**: it is a cost issue as much as an experience one (2.1 and 3.3 both benefit).
- **Prefix caching**: hit rate is a first-class metric; p50 here was 88–89%.
- **Three capacity lines together**: P throughput ceiling, D concurrency, KV watermark. With PD
  disaggregation, P and D are planned separately (P on prompt tokens/s, D on concurrency and KV), using
  the formula in [capacity planning](inference.md#capacity-planning).

### 3.4 Reliability and known-issue tracking

- Track vllm-ascend PD / KV-pool / decode-hang issues (table in 2.5), focusing on fix releases and re-tests.
- **Fallback drills**: inject primary-model failures regularly and prove the chain works. Every observed
  fallback has failed so far, so the first drill should happen soon.
- Model and group changes go through checklists ([model lifecycle](model-lifecycle.md),
  [go-live checklist](governance.md#go-live-checklist)).

### 3.5 Customer success

- **The 390 s script**: the platform supports longer requests (752.7 s succeeded); ask customers to check
  their SDK timeout and egress-proxy idle timeout. Mainstream SDK defaults are a useful reference, e.g.
  the Anthropic and OpenAI Python SDKs both default to a 10-minute timeout.
- **Long-context practice**: stream, set timeouts explicitly, retry with backoff.
- **Integration pattern**: give customers a "499 / 400 / 5xx self-check" sheet.

## 4. Reusable assets

| Asset | Use | Precondition |
|---|---|---|
| Three dashboards (LiteLLM business / engine metrics / ELB errors) | Day-to-day operations | Panel definitions per 2.6 |
| `vllm_req_trace.py` | Full lifecycle of a single request | Hops must share a joinable id (3.1) |
| KV blocks to tokens: `128N − 2950` | Estimate input length with neither prompt nor `usage` | 128 is the block size; 2950 was fitted in this project. Refit for a new model, `block_size` or system prompt |
| 3.88 bytes/token | Estimate tokens from payload size | Depends on language and JSON structure; calibrate per tenant and language |
| Controlled experiment (control + forced disconnect) | Verify cancellation and timeout behaviour | Run on a test tenant, never on production traffic |
| Skills `vllm-lts-ops-dashboard` / `litellm-operation-dashboard` | Captured method | No private IPs or secrets in skill docs |

## Corrections log

Changes against the original outline:

| # | Where | Original | Corrected | Why |
|---|---|---|---|---|
| 1 | 2.1 | 390 s disconnects "not a fault" | Not a platform fault, but counted separately and managed | The engine keeps computing after disconnect; it also pollutes availability |
| 2 | 2.2 | > 1 MB payload = context overflow | Only suspected; confirm with the error class | Bytes per token vary with language and JSON |
| 3 | 2.3 | Fallback rule `request_model ≠ model_group` | Kept, but cross-checked with the fallback header, excluding re-pointing | The rule also counts config changes; fields change across versions |
| 4 | 2.3 / 2.4 | 6 failed fallbacks filed as a "gap" | Raised to top reliability issue | 0% fallback success means no fallback |
| 5 | 2.4 | "Steady-state 5xx = 0" as stability evidence | Primary path 0 5xx in 3 days; fallback path 6 5xx in 7 days | The two original statements contradicted each other |
| 6 | 2.5 | #25169 is a "MultiConnector crash" | #25169 is an unmerged fix PR (KV-pool async-load filtering) | Checked in the vllm-ascend repository |
| 7 | 2.5 | Track #19562 / #21486 | Both closed; confirm fix release, upgrade, re-test | State verified; #19562 was reported on kimi-k3 |
| 8 | 2.5 | Utilisation denominator 96/200 (business assumption) | Benchmarked knee capacity | Assumptions are for planning only |
| 9 | 2.6 | Never sum a gauge | Never sum over time; summing across instances at one instant is fine | Original was too broad |
| 10 | 2.6 | Percentages only max/avg | Weight across instances and time | Plain averages are skewed by low-traffic instances |
| 11 | 2.8 | No prompts stored, so tokens can only be estimated | Only cut-off or failed requests without `usage` need estimating | Completed requests carry backend `usage` |
| 12 | 3.2 | 499 rate < 2% as an SLO | Health indicator with known causes excluded | 499s are mostly the client's decision |
| 13 | 3.3 | Wasted compute described as a symptom only | Cause (no hop-by-hop cancellation) and a verification method added | So it can be fixed |
| 14 | 4 | `128N − 2950` and 3.88 B/token reused as-is | Marked as project-fitted; refit per environment | Constants depend on model, block size and language |
