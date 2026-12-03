# ADR-003: A hand-rolled tool loop instead of LangGraph

**English** · [简体中文](003-runtime-without-langgraph.zh-CN.md)

- **Status**: accepted (revisit at 3+ agent types)
- **Date**: 2026-07
- **Context**: v2 rewrite of the runtime, after a v1 built on an agent framework

## Context

v1 used a framework graph. In the field it failed three ways: the SSE contract (reasoning block, then
answer, then usage) had to be reconstructed from framework events; provider-specific fields did not
survive the framework's message abstraction; and every upgrade changed both the framework and our
code at once, on a customer site, during a delivery window.

The runtime only needs a small loop: call the model with tools → if it asked for tools, run them →
call again → stream the answer.

## Decision

Implement the loop directly (~200 lines in `core/agent.py`): raw HTTP to an OpenAI-compatible gateway,
tool schemas as plain dicts, tool execution as a dispatch table, streaming parsed chunk by chunk.

No LangGraph, no LangChain, no agent SDK. The provider contract is the OpenAI wire format, which every
gateway in this space already speaks.

## Consequences

**Good**

- The SSE output is exactly what we choose to emit — reasoning deltas, content deltas, usage block —
  with no mapping layer to debug at 2 a.m.
- A provider-specific field (e.g. a gateway's `reasoning_content`) can be read the day it appears.
- Upgrades are `requirements.txt` bumps for httpx/fastapi only; nothing rewrites our control flow.
- Anyone who knows the OpenAI API can read the whole runtime in an afternoon.

**Bad**

- **No checkpointing, no time-travel, no graph visualisation.** Multi-step workflows with retries and
  branching would have to be hand-built.
- **No tracing integration.** Observability is our own metrics plus gateway logs (see
  `30-deploy/gateway-metrics/`); an OTel/LangSmith user gets less out of the box.
- Tool orchestration is serial. Parallel tool calls, sub-agents, and human-in-the-loop are future work,
  not configuration.
- The commit history once said "LangGraph tool-calling" while the code had none. That mismatch is the
  reason this ADR exists: the decision must be written down, or the docs drift from the code.

## When to switch back

Switch to a framework (LangGraph or an equivalent) when **≥ 3 distinct agent topologies** are in
production — for example a planner/executor split, a human-approval branch, and a long-running
background job. Below that, framework ceremony exceeds the loop it replaces.

## Alternatives considered

| Option | Why not (yet) |
|---|---|
| LangGraph | Checkpointing and human-in-the-loop are genuinely useful — but only once we have branching workflows |
| LangChain agent executor | Heavier abstraction over the same loop; harder to shape the SSE contract |
| Vendor agent SDK | Ties delivery to one vendor's gateway, which the customer may replace |
