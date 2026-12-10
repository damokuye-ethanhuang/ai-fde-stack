# Inference and capacity planning

**English** · [简体中文](inference.zh-CN.md)

[Back to overview](README.md)

## Three workloads, three profiles

For the same model, interactive, long-context and offline batch want contradictory things. Put them on
the same replicas and none of them is served well.

| | Interactive | Long-context | Offline batch |
|---|---|---|---|
| Typical use | Coding assistant, Q&A | Contracts, process documents, codebase Q&A | Reports, bulk extraction, forecast explanations |
| First metric | TTFT P95, TPOT | Does it fit; TTFT | Throughput (tokens/s/GPU), unit cost |
| Typical SLO | TTFT P95 ≤ 1.5 s, TPOT P95 ≤ 50 ms | TTFT P95 ≤ 8 s (32k input) | Done by the deadline; per-request latency ignored |
| `max_num_seqs` | Small (e.g. 32–64): little queueing | Small (e.g. 8–16): each sequence takes a lot of memory | Large (e.g. 256+): keep the GPU full |
| `max_model_len` | 8k–16k | 32k–128k | Per task |
| Prefix caching | On: system prompts and chat history hit often | On: many questions on one document | On: batch jobs share templates |
| Chunked prefill | On, smaller chunks: long inputs do not stall others' decoding | On | On, larger chunks: throughput first |
| Quantisation | FP8 weights (on FP8-capable GPUs); measure quality first | FP8 KV cache to buy context length | Aggressive: INT4/FP8, stricter quality gate |
| Autoscaling | Queue depth; scale up fast, down slowly | Queue depth; min replicas ≥ 1 | Backlog; can scale to 0, can use pre-emptible GPUs |
| API | Sync / streaming | Sync / streaming | Batch API or async queue |

The numbers are starting points, not conclusions: re-measure for every model and GPU with the
benchmark definitions below.

## How engine settings move the three numbers

| Mechanism | Latency (TTFT / TPOT) | Throughput | Memory |
|---|---|---|---|
| **Continuous batching** (`max_num_seqs` ↑) | TPOT worsens (more sequences per step); TTFT first improves (less queueing), then worsens past the knee | ↑ until compute or memory saturates | Each sequence needs KV cache, ↑ |
| **KV-cache capacity** (`gpu_memory_utilization` ↑) | More concurrent sequences, less queueing | ↑ | It is the memory split itself; too high starves activations and OOMs |
| **Prefix caching** | On a hit TTFT drops sharply (prefill skipped) | ↑ | Cached blocks use KV space but are reclaimable |
| **Chunked prefill** | Others' TPOT steadier under long inputs; that request's own TTFT slightly ↑ | Flat or ↑ | Unchanged |
| **Weight quantisation** (FP8 / INT4) | Decode usually ↓ (less weight bandwidth) | ↑ | Weight memory ↓, freed memory goes to KV cache |
| **KV-cache quantisation** (FP8) | Small effect | ↑ (more sequences fit) | KV memory roughly halved |
| **Tensor parallelism** (TP ↑) | Single-request latency ↓ (less work per GPU) | Per-GPU throughput usually ↓ (communication) | Weights per GPU ↓, KV space ↑ |
| **Data parallelism** (more replicas) | Unchanged | Linear ↑ | A full copy of the weights per replica |

Rule of thumb: **if the model fits on one GPU, prefer more replicas over TP**. TP is for fitting a big
model or buying context length, not for throughput.

### KV-cache memory, worked example

KV-cache bytes per token = 2 (K and V) × layers × KV heads × head dim × bytes per element.

Qwen3-8B (36 layers, 8 KV heads, head dim 128) with an FP16 KV cache:

```
2 × 36 × 8 × 128 × 2 B = 147,456 B ≈ 144 KiB / token
one 32k-token sequence ≈ 32,768 × 144 KiB ≈ 4.5 GiB
```

On an 80 GB GPU, weights take about 16 GB (BF16); with `gpu_memory_utilization=0.9` a little over
50 GB is left for KV after activations and CUDA graphs, so **only about 11 full 32k sequences fit at
once**. That is why long-context gets its own pool and a small `max_num_seqs`; an FP8 KV cache roughly
doubles the figure.

## Prefill/decode disaggregation

Prefill (P) is compute-bound; decode (D) is memory-bandwidth-bound. Splitting them onto different instances lets each scale and be tuned on its own, at the cost of KV transfer and one more proxy.

| | P node | D node |
|---|---|---|
| Capacity measured by | Prompt tokens/s (peaks at the engine's stats interval) | Concurrency and KV watermark |
| Typical risk | Long inputs queue, TTFT jitter | KV-transfer waits, hangs |
| How to tell | By throughput profile: high prompt, near-zero generation; never by instance-name suffix | The reverse |

The cost: two more hops (PD proxy, KV transfer), and any hop without logs becomes a black box. Lessons from operation: [operating lessons](operations.md#lesson-7-pd-disaggregation-adds-new-failure-modes).

## Autoscaling

| Signal | Use it? | Why |
|---|---|---|
| GPU utilisation | Not for scaling up | With continuous batching the GPU is almost always "busy"; high utilisation does not mean users wait |
| CPU / memory | No | Unrelated to inference load |
| **Waiting requests** (vLLM `num_requests_waiting`) | **Primary** | Directly measures "users are waiting" |
| KV-cache usage | Secondary | Near 100%, new requests queue or get pre-empted |
| Gateway P95 TTFT | For alerts, not scaling | Lags, and mixes in factors besides queueing |

Policy (KEDA or HPA on external metrics):

- Interactive: mean waiting per replica > 2 for 30 s → scale up; 0 for 10 min → scale down. Min replicas ≥ 2.
- Batch: target replicas from backlog tokens / time to deadline; can scale to 0.
- **Cold start is real**: pulling the image and loading weights takes minutes, sometimes a quarter of
  an hour. Pre-warm images and weights onto node-local disk; keep minimum replicas for interactive; set
  scale-up thresholds early rather than late.

## GPU pools and sharing

| Pool | Serves | Priority (PriorityClass) | Pre-emptible |
|---|---|---|---|
| Interactive | Gold tenants' interactive requests | High | No |
| Shared | Silver tenants, long-context | Medium | Only by interactive scale-up |
| Batch | Batch requests, offline jobs, evals | Low | Yes; yields by day, grows at night |

Choosing a sharing mode:

| Mode | Fits | Does not fit |
|---|---|---|
| Whole GPU | Online models 7B and up | — |
| MIG slices | Small online models (embedding, rerank, 1–3B) needing hard memory and compute isolation | Models that need a whole GPU's memory |
| Time-slicing | Dev, test, low-traffic models | Online SLOs: no isolation, one busy model slows them all |

Why pools rather than one big pool with priorities: [ADR-003](adr/003-sla-tiered-pools.md).

## Heterogeneous compute

- **Principle**: heterogeneity is visible only in the inference layer. One logical model name can have
  NVIDIA and domestic-accelerator deployments side by side; the gateway splits by weight and health,
  and the business does not notice.
- **Precondition**: each accelerator type passes gate 3 (quality and performance) on its own. The same
  model does not produce identical output across hardware and engine versions; evals are recorded per
  accelerator.
- **Domestic accelerators**: prefer routes with an upstream vLLM plugin (e.g. vLLM-Ascend), so engine
  settings and metric names match the NVIDIA pool and autoscaling and alert rules carry over. Whatever
  does not carry over is written explicitly into the registry entry.

## Benchmark definitions

The whole platform uses one set of definitions. Inconsistent definitions are worse than bad numbers.

| Metric | Definition | Measured at |
|---|---|---|
| TTFT | Request sent → first token **with content** received | Client (end-to-end) and engine (server-side), both recorded; see [end-to-end TTFT/TPOT](../30-deploy/latency/README.md) |
| TPOT | (last token time − first token time) / (output tokens − 1) | Same |
| Output speed | 1 / TPOT (tokens/s, one request's view) | Same |
| Throughput | Output tokens completed per second at steady state (per replica or per GPU) | Engine metrics |
| Goodput | Throughput from requests that **met the SLO** | Benchmark report |

Method:

1. Use the **real** input / output length distribution (sampled from gateway usage logs), not a fixed 128/128.
2. Step up concurrency (or Poisson arrival rate); hold each step at steady state for at least 3 minutes.
3. Record TTFT / TPOT P50 / P95 / P99, throughput, error rate and KV-cache usage per step.
4. **The knee**: the first step where P95 TTFT or P95 TPOT breaks the SLO. Throughput at the step before
   the knee is "this configuration's per-replica capacity at this SLO". Capacity planning uses that
   number, never peak throughput.
5. Change one setting at a time; reports list engine version, GPU, driver and the full settings.

Tools: vLLM's benchmark scripts, GuideLLM and others all work; consistent definitions matter more than
the tool.

## Capacity planning

```
replicas = ⌈ peak output token rate × headroom ÷ per-replica SLO capacity ⌉
peak output token rate = peak requests per second × mean output tokens
```

Worked example (illustrative; per-replica capacity must come from your own benchmark):

| Item | Value |
|---|---|
| Coding-assistant peak | 20 RPS |
| Mean output | 400 tokens |
| Peak output token rate | 8,000 tokens/s |
| Per-replica SLO capacity (step before the knee) | assume 2,500 tokens/s |
| Headroom | 1.3 (bursts and one replica failing) |
| Replicas | ⌈ 8,000 × 1.3 ÷ 2,500 ⌉ = ⌈ 4.16 ⌉ = **5** |

N+1 check: lose 1 of 5 and 4 × 2,500 = 10,000 ≥ 8,000, so the peak is still served.

Long inputs need prefill checked separately: prefill cost grows with input tokens and pushes TTFT up,
so per-replica capacity must be measured under the **real input length distribution**, not measured
on short inputs and reused.

## Unit cost

```
cost per 1M output tokens = cost per replica-hour ÷ (actual tokens/s per replica × 3600) × 1,000,000
actual tokens/s per replica = per-replica SLO capacity × mean load factor
```

- **Mean load factor** dominates: a pool sized at 5 replicas for the peak but running at 30% on average
  costs 3.3× its full-load unit cost. Cost reduction is first about load factor (autoscaling, batch
  filling the troughs) and only then engine tuning.
- Input tokens cost money too: for long inputs prefill GPU time is not negligible, so input and output
  are priced separately (see the price fields in [`examples/litellm-config.yaml`](examples/litellm-config.yaml)).
- Compare self-hosted with external APIs on **one** basis: self-hosted by the formula above (idle time
  included), external by the bill. Comparing self-hosted full-load cost with a vendor's list price is
  fooling yourself.
