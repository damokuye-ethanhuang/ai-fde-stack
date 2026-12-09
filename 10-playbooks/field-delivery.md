# Field delivery playbook

**English** · [简体中文](field-delivery.zh-CN.md)

What actually happens between "the demo went well" and "the customer is running it". The Chinese
version is the full 260-line playbook used on site; this page is the English operating summary —
same stages, same checklists, fewer war stories.

The full walkthrough: [field-delivery.zh-CN.md](field-delivery.zh-CN.md).

## The four stages

| Stage | Where | Exit condition |
|---|---|---|
| 1. Pack | your laptop / a networked machine | one `.tar.gz` that contains every image and manifest |
| 2. Install | customer network | `curl /` and `curl /v1/models` answer from inside |
| 3. Configure | admin UI or `agents.yaml` | one agent answers a real customer question |
| 4. Hand over | customer's chat client | their client talks to the OpenAI-compatible endpoint |

## Stage 1 — pack (before you travel)

```bash
bash scripts/build-offline-package.sh 2.1.1
# → packages/ai-fde-stack_2.1.1_<date>.tar.gz  (images + helm + k3s + .env.example)
```

Carry it on a USB stick or a customer file share. **Do not plan to `docker pull` on site**; assume
the customer network has no egress, no proxy, and no DNS for registries.

Checklist:

- [ ] app image built and tagged with a version, never `latest`
- [ ] `postgres:16-alpine` saved as well — the customer will not have it
- [ ] `helm template` renders offline (no `--repo` fetches)
- [ ] `.env.example` has no real key in it

## Stage 2 — install

```bash
# every node
for f in images/*.tar; do docker load -i "$f"; done
# k3s nodes: import into containerd instead
for f in images/*.tar; do sudo k3s ctr images import "$f"; done

# then render and apply
helm template ai-fde-stack deploy/helm/ai-fde-stack --namespace ai-fde-stack | kubectl apply -f -
kubectl -n ai-fde-stack rollout status deploy/ai-fde-stack
```

Checklist:

- [ ] `kubectl get pods` shows 2/2 Running on **different nodes** (check `spec.nodeName`, not the manifest)
- [ ] `ADMIN_TOKEN` set, and `/admin` answers 401 without it
- [ ] DNS egress allowed from the pod (NetworkPolicy) — otherwise the model call fails with a timeout
- [ ] no `imagePullPolicy: Always` anywhere, or the pod will try the internet on restart

## Stage 3 — configure

Two ways, both first-class:

1. Admin UI (`/admin`, requires `X-Admin-Token`) — best when the customer is watching.
2. `agents.yaml` — best when you are on a shell and the UI is blocked.

The config is re-read when the file's mtime/hash changes; no restart.

Checklist:

- [ ] one agent answers a question **the customer wrote**, not your demo question
- [ ] the "no search needed" path is tested (ask a trivial question)
- [ ] token spend for that single answer is visible in the gateway dashboard

## Stage 4 — hand over

- [ ] customer's client points at `http://<host>:8000/v1` with any placeholder API key
- [ ] streaming verified in *their* client (many clients buffer SSE and hide TTFT)
- [ ] one-page runbook left behind: how to restart, where the logs are, who to call
- [ ] secrets rotated away from anything you typed during the install

## The five things that go wrong

1. **No egress** and the install script tries to pull. Fix: everything in the bundle, `IfNotPresent`.
2. **NetworkPolicy blocks DNS** (UDP 53) — model calls fail as "timeout", looks like a model problem.
3. **ConfigMap mounted read-only** while the admin API writes `agents.yaml` — the UI reports success
   and the change vanishes on restart. Fix: seed an `emptyDir` from the ConfigMap (this chart does).
4. **Pod Security Admission `restricted`** rejects the pod for a missing `seccompProfile` or a root
   user. Fix: the baseline in `30-deploy/security/` is written to pass it.
5. **Streaming "works" in curl but not in the customer's client** — usually a proxy buffering SSE.
   Fix: `X-Accel-Buffering: no` (already set) plus disabling buffering at their gateway.
