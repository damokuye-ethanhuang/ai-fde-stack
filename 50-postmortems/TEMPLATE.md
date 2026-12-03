# Postmortem: <title — symptom, not cause>

- **Date**: YYYY-MM-DD (UTC)
- **Duration**: first impact → resolved
- **Detection**: how long until we knew, and who/what noticed
- **Class**: streaming / gateway / deploy / config / data / capacity
- **Environment**: (anonymised) 2-node K3s, offline, gateway vX, model family Y
- **Author**: <name> · **Reviewers**: <names>

## Impact

One paragraph: who was affected, how many requests/sessions, what they saw. Numbers, not adjectives.

## Timeline (UTC)

| Time | Event |
|---|---|
| 10:02 | first error observed by … |
| 10:07 | alert fired / customer reported |
| 10:19 | hypothesis 1 tested: … |
| 10:41 | root cause confirmed |
| 11:05 | mitigation applied, impact ends |

## What happened

The mechanism, in plain language. No blame. Enough detail that a new engineer can reproduce the
failure mode in a lab.

## Root cause

The single sentence. If you need two sentences, you have two root causes — write both.

## Why it was not caught earlier

The detection gap: missing metric, missing alarm, missing test, or a test that asserted the wrong
thing. This section is usually more valuable than the root cause.

## What we changed

| Change | Owner | Date | Verified by |
|---|---|---|---|
| e.g. `X-Accel-Buffering: no` on SSE responses | | | replay of the failing case |

## What we deliberately did not change

Accepted risk, with the reason. This is what makes the document credible.

## Follow-ups

- [ ] eval case added that would have caught this
- [ ] alert added (with the threshold)
- [ ] playbook updated (link)
- [ ] ADR written if a design decision changed
