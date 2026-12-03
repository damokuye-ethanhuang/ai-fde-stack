# Architecture decisions

**English** · [简体中文](README.zh-CN.md)

Code answers *how*. ADRs answer *why not the other way* — and that is the part other engineers can
actually reuse. One decision per file, written when the decision is made, not reconstructed later.

## Index

| ADR | Decision | Status |
|---|---|---|
| [001](adr/001-stateless-runtime.md) | Sessions live in Postgres; the runtime holds no state | accepted |
| [002](adr/002-single-search-cost-cap.md) | One search per turn, three results, model decides | accepted |
| [003](adr/003-runtime-without-langgraph.md) | Hand-rolled tool loop instead of an agent framework | accepted, revisit at 3+ topologies |

## Template

```markdown
# ADR-NNN: <decision in one line>

- Status: proposed | accepted | superseded by ADR-NNN
- Date: YYYY-MM-DD
- Context: <where this runs: customer site, cluster size, who pays>

## Context
What forced a decision? Numbers, not adjectives.

## Decision
What we do, precisely enough that a reviewer could disagree.

## Consequences
Good / Bad — including the cost we knowingly accept.

## Alternatives considered
Table: option → why not.

## How we would know this is wrong
The observation that would reopen this decision.
```

## Rules

- One decision per ADR. If the title needs "and", split it.
- The **Bad** section is mandatory. An ADR without costs is marketing.
- Superseding an ADR: write a new one, link both, never edit history.
