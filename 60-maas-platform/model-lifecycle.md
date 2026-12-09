# Model onboarding and release

**English** · [简体中文](model-lifecycle.zh-CN.md)

[Back to overview](README.md)

Goal: no more than 3 working days from "the algorithm team says it works" to "the business can call
it", and any release can be rolled back within 5 minutes.

## State machine

```
registered ──▶ validated ──▶ canary ──▶ ga ──▶ deprecated ──▶ retired
                  │             │        │
                  └─ failure ───┴────────┴──▶ rolled-back (to the previous ga version)
```

| State | Who can call it | Entry condition |
|---|---|---|
| registered | Nobody | A valid registry entry exists |
| validated | Platform test tenant | Gates 1–3 passed |
| canary | Named tenants, or a small share of all traffic | Gate 4 passed |
| ga | Every authorised tenant | Gate 5 passed |
| deprecated | Existing callers (new tenants cannot request it) | A replacement is ga; 30 days' notice given |
| retired | Nobody; calls return 404 naming the replacement | Zero usage for 14 days, or the announced date |

## Registry: one entry per model

```yaml
# models/qwen3-8b.yaml — design example
name: qwen3-8b                 # logical name = the contract; never changes after release
version: 2026-11-30            # deployment version: weights + engine + settings
owner: ai-infra
source: self-hosted            # self-hosted | external
capabilities: {mode: chat, context_window: 32768, max_output: 8192, tools: true}
serving:                       # self-hosted only
  engine: vllm
  image: vllm/vllm-openai:<pinned-tag>
  weights: obs://models/qwen3-8b/2026-11-30/   # internal object storage, never the internet
  profile: interactive         # interactive | long-context | batch, see inference.md
  gpus_per_replica: 1
  replicas: {min: 2, max: 8}
pricing:                       # internal transfer price, same unit as the gateway
  input_per_1m: 0.2
  output_per_1m: 0.8
access: {default: deny, tenants: [rd, mfg, scm]}
release:
  canary: {strategy: weighted, steps: [5, 25, 50, 100], hold_minutes: 30}
```

Two hard rules:

1. **Changing `name` means releasing a new model.** The registry check rejects renames of a released
   model; add a new entry and deprecate the old one.
2. **`version` is immutable.** New weights, a new engine version or a different `max_num_seqs` is a
   new version. No "tweak in place", or rollback has nowhere to go back to.

External APIs use the same schema with `source: external`, and `serving` replaced by `endpoint` and a
secret reference; gates 2 and 3 apply to them as well.

## Five gates

![](diagrams/release.en.svg)

| # | Gate | Checks | On failure |
|---|---|---|---|
| 1 | Static | Schema valid; name free; image and weight locations internal; prices set | Merge rejected |
| 2 | Smoke | Deployed to a validation namespace; visible in `/v1/models`; one chat, one stream, one tool call (if declared); `usage` present | Stays registered |
| 3 | Quality and performance | Eval pass rate ≥ previous ga version − tolerance (see [evals](../40-evals/README.md)); TTFT / TPOT / throughput meet the profile under benchmark (definitions in [inference](inference.md#benchmark-definitions)) | Stays registered, report attached |
| 4 | Capacity | Replicas from [capacity planning](inference.md#capacity-planning) fit in the GPU pool without eating the gold tier's reservation | Wait for capacity or move to a lower tier |
| 5 | Canary | Each step holds for `hold_minutes`; error rate, P95 TTFT and sampled eval score are no worse than baseline | Automatic rollback |

## How canary works

At the gateway, canary is several deployments under one logical name with LiteLLM weights:

```yaml
model_list:
  - model_name: qwen3-8b
    litellm_params: {model: openai/qwen3-8b, api_base: http://qwen3-8b-v20261101.inference.svc:8000/v1, weight: 95}
  - model_name: qwen3-8b
    litellm_params: {model: openai/qwen3-8b, api_base: http://qwen3-8b-v20261130.inference.svc:8000/v1, weight: 5}
```

Two kinds of canary, chosen by risk:

| Kind | Fits | Cost |
|---|---|---|
| By traffic share (weights above) | Small changes: quantisation, engine settings | One business sees both versions at once; answer style may differ |
| By tenant (canary published under a temporary logical name, granted to pilot tenants only) | Large changes: a new base model | Pilot tenants change their `model` name, or the gateway aliases per tenant |

## Rollback

**Automatic rollback** when any of these holds within one `hold_minutes` window:

- The new version's 5xx rate > 2× the old version's and > 1% absolute;
- The new version's P95 TTFT > 1.2× the SLO;
- The sampled eval score drops below baseline − tolerance.

**Rollback action**: set the new version's weight to 0 and roll the gateway config. Only config
changes, nothing is deleted, so rollback is a config release (minutes), not a redeploy (image pull +
weight loading, which can take a quarter of an hour for large models). The new deployment is kept for
24 hours for investigation.

## Self-hosted and external models behind one API

| | Self-hosted | External |
|---|---|---|
| For the business | Same: logical name + the same key | Same |
| Metering | Backend `usage` | Backend `usage`; reconciled with the vendor's bill monthly |
| Health | Engine health check + engine metrics | Only gateway-side errors and latency |
| Data compliance | Data stays inside | Per-tenant authorisation needed (`mfg` in [`examples/tenants.yaml`](examples/tenants.yaml) has no external models for this reason) |
| Place in the fallback chain | Primary | Fallback or overflow |

## Measuring the pipeline itself

| Metric | Definition | Target |
|---|---|---|
| Lead time | Median time from registry merge to ga | ≤ 3 working days |
| Gate catch rate | Share of versions stopped at gates 2–5 | Recorded; a long run of 0 means the gates are decorative |
| Rollback time | Trigger → old version serving 100% | ≤ 5 minutes |
| Canary escapes | Quality rollbacks within 7 days of ga | 0 |
