# ADR-002: Hard cost cap — one search per turn, three results

**English** · [简体中文](002-single-search-cost-cap.zh-CN.md)

- **Status**: accepted
- **Date**: 2026-07
- **Context**: a customer paying per token and per search, asking for a monthly number they can defend

## Context

Agentic search is the classic cost trap: the model decides to search, gets results, decides to search
again with a better query, and repeats. Each round is an extra LLM call plus a paid search API call.
Cost per conversation becomes unpredictable — and unpredictable cost is the fastest way to get a
pilot cancelled.

Two designs were on the table: let the model iterate until it is satisfied (better answers, unbounded
spend), or bound the loop and accept slightly worse answers on hard questions.

## Decision

1. **The model decides whether to search** — a rule-based trigger ("contains a date", "has a question
   mark") was tried and produced more false positives than the model did.
2. **At most one search per turn.** Once performed, the flag is set and the tool is removed from the
   tool list for the rest of that turn.
3. **At most three results** are kept, and only their title/url/content excerpt enters the prompt.

## Consequences

**Good**

- Worst-case cost per turn is arithmetic: 1 planning call + 1 search + 1 answer call. A customer can
  budget on it without trusting the model's mood.
- Latency ceiling is also bounded: the search path adds one round trip, not a loop.
- Explaining the cap to a procurement team takes one sentence.

**Bad**

- Multi-hop questions ("compare A's Q3 revenue with B's") answer worse than an unbounded agent.
- A bad first query cannot be repaired by a second one; the quality ceiling is set by the rewrite prompt.
- Three results may be insufficient for long-form synthesis.

## How we would know this is wrong

Track the share of turns that hit the cap **and** get a thumbs-down. If that ratio is material, the cap
is costing more in quality than it saves in spend — the next step is a second search budgeted per
*conversation* rather than per *turn*, not an unbounded loop.
