# ADR-001: Stateless runtime, sessions in Postgres

**English** · [简体中文](001-stateless-runtime.zh-CN.md)

- **Status**: accepted
- **Date**: 2026-07
- **Context**: field delivery, customer-managed K8s, 2–3 replicas behind one Service

## Context

An agent conversation is long (tens of seconds) and stateful by nature: the next turn needs the
previous messages. The naive design keeps that state in the process, which forces sticky sessions and
makes "scale to 2 replicas" either impossible or subtly wrong — a user's second turn lands on the
other pod and the conversation "forgets".

Sticky sessions are the usual answer. In a customer environment they are the *worst* answer: the
ingress is often a black box, the LB may be replaced by the customer's own, and a pod restart silently
drops every conversation on it.

## Decision

Keep **no session state in the process**. Every message is persisted to Postgres
(`agent-platform/core/db.py`), keyed by `session_id`; a request loads what it needs, answers, writes
back. No sticky sessions, no in-memory affinity, no shared cache required.

The DB layer degrades to in-memory when `DATABASE_URL` is unset, which is what makes the demo run
without a database — explicitly a single-replica mode, documented as such.

## Consequences

**Good**

- Replicas are interchangeable: rolling updates, scale-out, and node drains do not break conversations.
- The Helm chart can set `replicaCount: 2` with a plain Service; no session affinity annotation to
  explain to a customer's platform team.
- Conversation history is queryable with SQL, which is how the `/v1/agent/history` style endpoints and
  most incident investigations work.

**Bad**

- Every turn costs at least one DB read and one write; p95 now includes Postgres latency.
- **Streaming cannot be resumed**: if the pod dies mid-stream, the client gets a truncated answer and
  there is no resumable cursor. Accepting this is the price of the simple design.
- The DB becomes a dependency of correctness, not just of history: if Postgres is down, cross-turn
  conversations degrade to single-turn.

## Alternatives considered

| Option | Why not |
|---|---|
| Sticky sessions + in-memory state | Customer ingress is not under our control; pod restarts lose conversations |
| Redis session store | One more stateful component to deliver, back up and explain on site |
| Client-side history (send full transcript each turn) | Every turn re-pays the prompt cost; token spend grows quadratically |

## How we would know this is wrong

If a customer requires < 100 ms inter-turn latency with a cold DB, or needs resumable streams after a
pod failure, this decision has to be revisited (a resumable-stream layer on top of the same DB is the
likely successor).
