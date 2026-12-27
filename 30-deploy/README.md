# Deploy

**English** · [简体中文](README.zh-CN.md)

Three deployment shapes, one image. Pick by what the customer has, not by what you prefer.

| Shape | Use when | Command |
|---|---|---|
| Docker Compose | demo, dev, single node | `docker compose up -d --build` |
| Helm + K3s | customer wants HA, 2+ nodes | `helm template … \| kubectl apply -f -` |
| Offline bundle | no egress, no registry | `bash scripts/build-offline-package.sh` |

## Before any customer sees it

- [ ] image tagged with a version, `pullPolicy: IfNotPresent`
- [ ] `ADMIN_TOKEN` set (admin API is closed by default — 503, not "open")
- [ ] secrets come from a Secret, not from `values.yaml` in git
- [ ] `CORS_ORIGINS` narrowed to the customer's origin
- [ ] NetworkPolicy allows DNS + Postgres + outbound 443 only
- [ ] `kubectl get pods` → 2/2 on **different nodes**

## Helm

```bash
helm template ai-fde-stack 30-deploy/helm/ai-fde-stack \
  --namespace ai-fde-stack \
  --set secrets.litellmApiKey=… --set secrets.adminToken=… \
  | kubectl apply -f -
```

The chart renders a single manifest: namespace (Pod Security `restricted`), Secret, ConfigMap,
Postgres StatefulSet + PVC + Service, the app Deployment (init container seeds a writable config
volume because the admin API rewrites `agents.yaml`), Service, optional Ingress, and a NetworkPolicy.

Notes that cost people a day:

- **PSP is gone.** Kubernetes ≥ 1.25 has no `PodSecurityPolicy`; this chart relies on Pod Security
  Admission labels instead. If a customer's cluster is older, their problem is different from ours.
- **The config volume must be writable.** A ConfigMap mount is read-only even with
  `readOnly: false` — which is why an `emptyDir` is seeded by an init container.
- **NetworkPolicy `except` blocks break pod-to-pod traffic.** If you copy a policy that excludes
  RFC1918, the app can no longer reach Postgres or the gateway. This chart's policy allows DNS,
  Postgres, and 443 explicitly; for a gateway on another port (LiteLLM defaults to 4000), list it in
  `networkPolicy.gatewayPorts`.

## K3s offline

```bash
# on a networked machine: K3s binary, airgap images, the official install.sh, node installers
bash 30-deploy/k3s/download.sh v1.31.2+k3s1
bash scripts/build-offline-package.sh            # bundle them with the app images

# on site, every node has the whole unpacked bundle
bash deploy/k3s/images/install-k3s-master.sh                 # master
bash deploy/k3s/images/install-k3s-worker.sh MASTER_IP       # worker
```

The installers never go online, and they place the bundle's app images (`images/`) in K3s's auto-import
directory. Full procedure: [field delivery playbook](../10-playbooks/field-delivery.md).

The join token is generated per download and written to `run/k3s-token` — never hard-coded, never
committed.

Deploying onto a customer's internal Kubernetes with no internet: a reusable delivery directory, three options and which to pick, using LiteLLM as the example:
[deploying onto a customer's internal K8s](airgap-delivery/README.md).

## Security baseline

[security/baseline.md](security/baseline.md) · [中文](security/baseline.zh-CN.md)

## Observability

[gateway-metrics/](gateway-metrics/README.md) — the metric set, the SQL, the ways these dashboards
lie, and what breaks when prompts are not stored.

[litellm-instrumentation/](litellm-instrumentation/README.md) — how to get streaming, thinking effort
and phase into `spend_logs_metadata` so those panels keep working with prompt logging off.

## Gateway plans

- [LiteLLM as an internal HA gateway](litellm-ha/README.md) — the private-network design on Huawei
  Cloud: what each piece is for, the configuration that carries meaning, and the limits I accept.
- [Who owns the load balancer](envoy-gateway/README.md) — Ingress vs Envoy Gateway vs a standalone
  ELB, and the response-header allow-list that makes the Envoy path worth its cost.
