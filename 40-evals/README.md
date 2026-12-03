# Evals

**English** · [简体中文](README.zh-CN.md)

The only part of this repo that can change someone's mind. Opinions about agent quality are free;
a reproducible number is not.

Design constraint: **zero dependencies, stdlib only**. An eval suite that needs a Python environment
will not be run on the machine where the problem happens.

## Run it

```bash
python 40-evals/run_evals.py 40-evals/cases/web-search.json \
  --endpoint http://localhost:8000 --out 40-evals/results/baseline.json
```

Output: per-case PASS/FAIL with the reason, then pass rate, p50/p95 latency, total tokens.
Exit code is non-zero if any case fails — usable in CI as-is.

## Self-test without a model

The runner has its own smoke test, so CI can prove the scorer works while you have no gateway:

```bash
python 40-evals/tests/mock_openai_server.py &
python 40-evals/run_evals.py 40-evals/cases/web-search.json --endpoint http://127.0.0.1:8100
```

It returns a canned answer; 5/5 passing means the runner, not the model, is healthy.

## What to measure

| Metric | Why it matters | Gotcha |
|---|---|---|
| Pass rate | the headline number | a suite you can pass by accident is worthless |
| p50 / p95 latency | user experience | report p95; means hide the tail |
| Tokens per answer | cost proxy | count the *whole* turn, planning + answer |
| Search rate | cost driver | "how often did it decide to search" is a first-class metric |
| Citation rate | trust | an answer without a URL is not verifiable |

## The experiment this suite exists for

[ADR-002](../00-architecture/adr/002-single-search-cost-cap.md) caps search at one per turn. That cap
is a trade: cheaper, but worse on multi-hop questions. Make the trade visible:

```bash
# baseline (cap = 1)
python 40-evals/run_evals.py 40-evals/cases/web-search.json --out results/cap1.json

# cap = 3: set max_search_rounds: 3 in agents.yaml, restart-free (hot reload)
python 40-evals/run_evals.py 40-evals/cases/web-search.json --out results/cap3.json
```

Then compare `pass_rate`, `p95`, and `total_tokens`. Publish all three — a cost number without a
quality number is an argument, not evidence.

## Writing cases

A case is a JSON object:

```json
{
  "id": "search-with-citation",
  "query": "…",
  "must_include": ["http"],
  "must_not_include": ["I searched"],
  "min_length": 80
}
```

Rules that keep suites honest:

1. **Assertions must be falsifiable.** `must_include` on a phrase the model always emits is decoration.
2. **Never assert on wording.** Assert on facts, URLs, or the presence of a refusal.
3. **Re-baseline time-sensitive cases** (current version, prices) monthly, or they become false alarms.
4. **Keep a prompt-injection case.** It will fail eventually; that is the point.
5. **10–30 cases beat 300.** A suite you actually run every commit beats a benchmark you admire.

## Results directory

`results/` is git-ignored. Publish selected runs as a table in a topic page — numbers in a blog post
beat numbers in a private folder.
