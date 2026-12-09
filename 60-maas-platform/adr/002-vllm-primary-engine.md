# ADR-002: vLLM as the primary engine, SGLang as the comparison

**English** · [简体中文](002-vllm-primary-engine.zh-CN.md)

- **Status**: proposed
- **Date**: 2026-12
- **Context**: the self-hosted pool needs a default engine; operations, monitoring and autoscaling rules should be maintained once

## Context

| Engine | Strengths | Weaknesses |
|---|---|---|
| vLLM | Widest model coverage, largest community, mature OpenAI-compatible API, good metrics; plugin route for domestic accelerators (e.g. vLLM-Ascend) | Not always the fastest in some scenarios (structured output, complex prefix sharing) |
| SGLang | Strong prefix caching (RadixAttention) and structured output; often ahead for multi-turn and agent workloads | Different metrics and settings from vLLM; needs its own operating rules |
| TensorRT-LLM | Top performance on NVIDIA GPUs | Models must be compiled; slow to change models or hardware; only for a few long-lived, high-traffic models |

## Decision

- **vLLM by default.** Every model launches on vLLM; autoscaling (`num_requests_waiting`), alerts and
  benchmark definitions are based on vLLM metrics.
- **SGLang as the comparison**: for models dominated by multi-turn chat, agents or structured output,
  benchmark SGLang with the same definitions; if goodput at the target SLO is **more than 20% higher**,
  the model may switch, recorded in the registry.
- **No TensorRT-LLM for now**, unless one model takes more than 30% of all GPUs and will not change
  version for six months.

## Consequences

**Benefits**

- One set of operating rules covers almost every model; newcomers ramp up fast.
- Switching engines has a clear bar, avoiding "two systems for 5% speed".

**Costs**

- Some models run on vLLM longer than ideal, even if SGLang would be better, until the comparison is done.
- The engine is a registry field the gateway never sees, but operators must read two sets of metric
  names, and alert rules are written per engine.
