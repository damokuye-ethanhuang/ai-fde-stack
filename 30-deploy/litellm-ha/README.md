# Running LiteLLM as an internal HA gateway

**English** · [简体中文](README.zh-CN.md)

LiteLLM in a container is easy. LiteLLM as the thing every team in the company calls, inside a
private network, on a cluster someone else audits — that is where the decisions are. This note is
the design I use on Huawei Cloud: what each piece is for, the configuration that carries the
meaning, and the parts I would not repeat.

The Terraform modules and the Helm chart are not copied here. This is the design and the snippets;
the scaffolding lives in its own repository.

## Shape

```mermaid
flowchart LR
  C["clients inside the VPC"] --> ELB["internal ELB<br/>private IP"]
  ELB --> ING["Ingress path<br/>CCE ELB Ingress"]
  ELB --> EG["Gateway path<br/>Envoy Gateway"]
  ING --> SVC["Service (ClusterIP)"]
  EG --> SVC
  SVC --> P["LiteLLM pods<br/>3 replicas, one per AZ"]
  P --> RDS[("RDS PostgreSQL<br/>primary/standby")]
  P --> DCS[("DCS Redis<br/>primary/standby")]
  P -.->|egress, optional| NAT["NAT gateway"]
  NAT -.-> M["model APIs<br/>or ModelArts endpoint"]
  BAST["bastion<br/>only public IP"] -.->|kubectl / helm| P
```

Everything inside the VPC is private. The bastion is the only host with a public address, and it
exists so that a human can run `helm` and `kubectl`; when the deployment is finished it is sealed
(the EIP is deleted) and re-opened only for maintenance. Clients reach the gateway through an
internal load balancer and nothing else.

| Piece | Why it is there |
|---|---|
| CCE, three workers in three AZs | pods spread across AZs without node anti-affinity tricks |
| RDS PostgreSQL, primary/standby | keys, budgets, spend logs, config — the gateway must survive a pod |
| DCS Redis, primary/standby | rate limiting and caching; losing it degrades, not breaks |
| internal ELB | the only address clients are given |
| NAT gateway | egress to model APIs; there is no public ingress |
| CSMS + random per-deploy secrets | database passwords never sit in a file that gets committed |
| KMS | disk encryption on RDS and the node volumes |
| LTS | ELB access logs, because the gateway's own logs are not the audit trail |

## Three decisions that shaped the deployment

**State lives outside the pod.** LiteLLM pods are stateless: configuration, keys and spend live in
PostgreSQL, rate limits in Redis. That is what lets three replicas sit behind one Service with no
sticky sessions, and it is why losing a pod is a non-event.

**Models are a separate stage.** The first deployment has no upstream models at all. The gateway
comes up, readiness says the database is connected, and `/v1/models` returns `200` with an empty
array. That empty array is the honest signal that the control plane works; adding a model on top of
an unverified base hides the difference between "gateway is broken" and "model is misconfigured".

**The bastion is part of the design, not an accident.** It is the single place with a public IP, it
is created by the same Terraform apply, and it is sealed at the end. Anyone who has not run a
deployment like this will add a jump host later, by hand, with a weaker key.

## Configuration that matters

### The internal ELB, from the Ingress

The CCE ELB Ingress controller creates a dedicated internal ELB from the annotations; nothing
outside Kubernetes owns it.

```yaml
# chart values, rendered from Terraform outputs at deploy time
ingress:
  enabled: true
  className: cce
  annotations:
    kubernetes.io/elb.class: performance       # L7 flavor
    kubernetes.io/elb.port: "443"
    kubernetes.io/elb.autocreate: |
      {"type":"inner","name":"<release>-elb",
       "elb_virsubnet_ids":["<frontend-subnet>"],
       "l7_flavor_name":"<l7-flavor>",
       "available_zone":["<az-a>","<az-b>"]}
```

Two details are easy to get wrong. The subnet in `elb_virsubnet_ids` is the **frontend** subnet, not
the one the pods live in; and the L7 flavor name has to exist in the region, so it is a Terraform
input rather than a constant.

### Readiness is the database, not the process

```yaml
readinessProbe:
  httpGet: { path: /health/readiness, port: http }
  periodSeconds: 10
```

LiteLLM's readiness reports `db: connected`. A pod that cannot reach PostgreSQL leaves the rotation
without anyone touching a deployment — which is the whole reason the readiness endpoint exists.

### Models and fallback

```yaml
model_list:
  - model_name: chat-default
    litellm_params:
      model: openai/<model-id>
      api_base: <private-or-public-endpoint>
      api_key: os.environ/UPSTREAM_KEY
  - model_name: chat-default            # second entry = fallback for the same alias
    litellm_params:
      model: openai/<backup-model-id>
      api_base: <backup-endpoint>
      api_key: os.environ/BACKUP_KEY

router_settings:
  fallbacks: [{"chat-default": ["chat-default"]}]
  num_retries: 1
  timeout: 600
```

The alias is what clients ask for; the two entries under the same `model_name` are what makes a
fallback possible without clients changing anything. `timeout: 600` is deliberate — a 30-second
HTTP timeout on a streaming endpoint kills long answers that would otherwise finish.

## Bringing it up

1. Infrastructure: VPC, subnets, CCE, RDS, Redis, NAT, bastion.
2. Baseline: LiteLLM with no models; verify readiness, `/v1/models`, and one failed completion
   that returns a clean 4xx rather than a stack trace.
3. Models: add `model_list`, run one completion, then break the primary on purpose and watch the
   fallback answer.
4. Seal: delete the bastion EIP.

Step 3 is the one people skip, and it is the only step that proves the fallback configuration is
real rather than plausible.

## Limits I accept

- **One region.** No active/active; the shared-database topology is possible but not built here.
- **One NAT gateway.** If it is in the failing AZ, egress stops even though the pods are healthy.
- **HPA is off by default.** LiteLLM replicas take minutes to become useful, so autoscaling on CPU
  mostly adds churn; scale by hand and by queue metrics.
- **Gateway path has no listener ACL.** If a customer requires source restriction at the load
  balancer, use the Ingress path — the details are in
  [the gateway entry note](../envoy-gateway/README.md).

## Operating it

- **Logs**: ship ELB access logs to LTS. Application logs tell you what LiteLLM thought; access
  logs tell you who actually called it.
- **Secrets**: generated per deployment, stored in CSMS, injected at runtime. There is no
  `values.yaml` with a password in it.
- **Seal and unseal**: sealing removes the public EIP. Unsealing creates a new one, so anything
  that pins the bastion IP has to be updated.
- **Upgrades**: bump the image tag, `helm upgrade`, watch readiness. The database schema is
  migrated by LiteLLM itself; pin the image tag and read the release notes before a jump of more
  than one minor version.
