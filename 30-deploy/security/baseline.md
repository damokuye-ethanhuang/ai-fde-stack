# Security baseline

**English** · [简体中文](baseline.zh-CN.md) (extended version, more detail)

The short list that decides whether an enterprise security review passes. Written against a
`restricted` Pod Security Admission profile, which is the default in most customer clusters now.

## Image

- Official slim base (`python:3.12-slim`), pinned by tag; rebuild on a schedule — CVEs do not wait.
- Non-root user (`uid 1000`), no shell tooling needed at runtime.
- `readOnlyRootFilesystem: true`; writable paths are `emptyDir` mounts only (`/tmp`, `/app/config`).
- No credentials in layers. `docker history` must not show keys, and `.env` must be git-ignored.

## Pod

- `runAsNonRoot: true`, `allowPrivilegeEscalation: false`, `capabilities.drop: [ALL]`,
  `seccompProfile: RuntimeDefault`.
- One process per container; no sidecars with `NET_ADMIN`.
- Resource **requests** set (limits alone do not schedule reliably and break QoS).

## Network

- Default-deny ingress; only same-namespace and the ingress controller reach the app.
- Egress allowed for: DNS (UDP/TCP 53), Postgres (5432), the model gateway (443).
- **Do not** write `except: [10/8, 172.16/12, 192.168/16]` in egress rules — it silently blocks
  in-cluster traffic and surfaces as a model timeout.

## Secrets

- From a `Secret` or an external secret manager; never `stringData` committed to git.
- `ADMIN_TOKEN` set in every environment. Unset means the admin API answers 503 (closed), not open.
- Gateway and search keys are per-deployment, not shared across customers; rotate on handover.
- Admin API responses expose `has_tavily_key: true|false`, never the key itself.

## Admin surface

- `/admin` and `/admin/*` require `X-Admin-Token`; the UI prompts once and keeps it in localStorage.
- Treat admin as an **operator** endpoint: never expose it through the same Ingress as `/v1`.
  Keep it on a VPN or a separate port.

## Supply chain

- Every image digest recorded in the delivery bundle (`docker save` keeps the digest).
- Offline bundle contains images + manifests + the exact `.env.example`; no `curl | sh` on site.
- K3s join token generated per download, stored `0600`, never committed.

## What this baseline does NOT cover

- Model-side safety (prompt injection, output filtering) — that is application policy, not deployment.
- Multi-tenant isolation at the gateway (separate workstream, see `TOPICS.md` backlog).
- Backup/restore of Postgres — necessary, but it is a data-operations runbook, not a pod setting.

## Verification commands

```bash
kubectl -n ai-fde-stack get pod -o jsonpath='{.items[*].spec.containers[*].securityContext}' | jq
kubectl -n ai-fde-stack get deploy ai-fde-stack -o jsonpath='{.spec.template.spec.securityContext}'
kubectl -n ai-fde-stack auth can-i --list   # what the workload's SA can actually do
curl -s -o /dev/null -w '%{http_code}\n' http://<host>:8000/admin/agents   # expect 401/503
```
