# ADR-003: SLA-tiered pools, not one big pool

**English** · [简体中文](003-sla-tiered-pools.zh-CN.md)

- **Status**: proposed
- **Date**: 2026-12
- **Context**: many business units share limited GPUs; interactive and batch traffic coexist

## Context

One big pool sounds right: every replica shared, highest utilisation. In practice:

- With continuous batching, one batch job fills `max_num_seqs`; interactive TPOT degrades at once and
  TTFT degrades through queueing;
- Long-context requests take large amounts of KV cache, so other requests on the replica are
  pre-empted or queued;
- One set of replicas cannot run "small batches, low latency" and "large batches, high throughput"
  settings at the same time.

In-engine request priorities help, but cannot change the fact that a replica has one `max_num_seqs`
and one memory split.

## Decision

Three pools by SLA tier: **interactive, shared, batch** (defined in
[inference](../inference.md#gpu-pools-and-sharing)).

- Isolation between pools: K8s node pools + PriorityClass. Interactive is high priority and never
  pre-empted; batch is low priority and pre-emptible.
- Elasticity between pools comes from scheduling: interactive scale-up may pre-empt batch nodes; at
  night the batch pool grows into nodes interactive has released.
- The gateway routes by tier tag to the matching pool ([governance](../governance.md#sla-tiers-and-routing)).

## Consequences

**Benefits**

- Interactive latency is unaffected by batch jobs, so the SLO can be promised.
- Each pool is tuned for its own load; benchmarks and capacity plans are per pool and clear.
- Batch naturally fills the troughs, raising overall load factor and directly lowering unit cost.

**Costs**

- Fragmentation: a small model placed in several pools needs more replicas than in one big pool.
  Mitigation: low-traffic models live in the shared pool only.
- Cold starts from pre-emption: batch nodes taken back for interactive must reload weights. Mitigation:
  interactive keeps minimum replicas; pre-emption is for bursts only.
- More to operate: three sets of settings and three sets of alert thresholds.

**Revisit when**

- The inference layer adopts mature KV-cache-aware scheduling and prefill/decode disaggregation
  (e.g. llm-d); some isolation can then happen in the scheduler and the number of pools may shrink.
