# Field delivery: getting the agent runtime into a customer network

**English** · [简体中文](field-delivery.zh-CN.md)

> Runtime 2.1.1 · last updated 2026-12-27

Four stages between "the demo went well" and "the customer is running it". Each stage has commands, an
exit condition and a one-screen checklist; a failure appendix, by symptom, closes the page. How the
runtime itself works (architecture, admin UI, cost controls) is in the
[runtime README](../20-runtime/README.md).

Pick the install path before you travel:

| Path | When | Status |
|---|---|---|
| **A. Single-node Docker Compose** | default; POC, pilot, one machine | works as is |
| **B. Two-node K3s** | the customer wants HA and has no Kubernetes of their own | works, with three known gaps patched by the steps below |

If the customer already runs Kubernetes and a registry, use neither; see
[deploying onto a customer's internal K8s](../30-deploy/airgap-delivery/README.md).

## The four stages

| Stage | Where | Exit condition |
|---|---|---|
| 1. Pack | your laptop or any networked machine | one `.tar.gz` holding every image and manifest; nothing is downloaded on site |
| 2. Install | customer servers | `curl /v1/models` returns the agent list from inside the customer network |
| 3. Configure | admin UI or `agents.yaml` | one agent answers **a question the customer wrote**, through the real gateway |
| 4. Hand over | the customer's chat client | their client streams, and the handover document is delivered |

---

## Stage 1 — pack (before you travel)

```bash
git clone https://github.com/damokuye-ethanhuang/ai-fde-stack
cd ai-fde-stack
```

**Path A only**: pack.

```bash
bash scripts/build-offline-package.sh          # defaults to 2.1.1
# → packages/ai-fde-stack_2.1.1_<date>.tar.gz
```

**Path B**: prepare the K3s files and a rendered manifest first. The packer copies the whole
`30-deploy/k3s/` directory, so everything goes there, in this order.

```bash
# 1) K3s binary, airgap images and installers → 30-deploy/k3s/images/
bash 30-deploy/k3s/download.sh

# 2) Gap 1: the generated installers curl get.k3s.io on site, which fails offline. Fetch it now.
curl -sfL https://get.k3s.io -o 30-deploy/k3s/images/install.sh

# 3) Sites rarely have helm: render plain YAML here. Secrets stay out (secrets.create=false) and are
#    created on site; the Postgres password is in the output, so treat the file as a credential.
export PG_PASSWORD="$(openssl rand -hex 16)"     # keep it; stage 2 needs it
export GATEWAY_URL="https://gateway.example.internal"   # customer's OpenAI-compatible gateway; edit on site if unknown
helm template ai-fde-stack 30-deploy/helm/ai-fde-stack --namespace ai-fde-stack \
  --set secrets.create=false \
  --set postgresql.password="$PG_PASSWORD" \
  --set agent.env.LITELLM_API_BASE="$GATEWAY_URL" \
  --set ingress.host=agent.local \
  > 30-deploy/k3s/rendered.yaml

# 4) pack
bash scripts/build-offline-package.sh
```

Checklist:

- [ ] the bundle has `images/ai-fde-stack.tar` and `images/postgres16.tar`
- [ ] `.env.example` holds no real key
- [ ] path B: `deploy/k3s/images/` has `k3s`, the airgap images, `install.sh` and both installers; `deploy/k3s/rendered.yaml` exists
- [ ] you know the gateway address and port, its key, and the hostname or IP users will reach

**Exit condition**: with this one `.tar.gz` and no network, stage 2 can be completed.

---

## Stage 2 — install

Copy and unpack:

```bash
scp packages/ai-fde-stack_*.tar.gz your-user@customer-host:~/
ssh your-user@customer-host
tar xzf ai-fde-stack_*.tar.gz
cd ai-fde-stack_2.1.1_*/
```

### Path A — single-node Docker Compose

```bash
for f in images/*.tar; do docker load -i "$f"; done

cp config/.env.example .env      # docker compose reads .env from the current directory
vi .env
#   LITELLM_API_BASE   customer gateway (required)
#   LITELLM_API_KEY    required if the gateway authenticates
#   ADMIN_TOKEN        required for the admin UI; unset → /admin answers 503
#   POSTGRES_PASSWORD  replace change-me (compose builds DATABASE_URL from it)
#   TAVILY_API_KEY     optional; if empty, turn the agent's search tool off (stage 3)

docker compose up -d
curl -s http://127.0.0.1:8000/              # → {"service":"AI FDE Stack · Agent Runtime","version":"2.1.1",...}
curl -s http://127.0.0.1:8000/v1/models     # → agent list
```

### Path B — two-node K3s

Three known gaps; the commands below already patch them:

1. The installers download get.k3s.io (stage 1 saved `install.sh`; here they are pointed at it).
2. The master installer passes `--disable=traefik`, but the manifest's Ingress uses traefik: without
   the fix nothing outside the cluster can reach the app.
3. The packer exports images with `docker save`; K3s runs containerd, so import on **every node**.

```bash
# —— master ——
cd deploy/k3s/images
sed -i 's#curl -sfL https://get.k3s.io |#cat install.sh |#' install-k3s-*.sh   # gap 1
sed -i '/--disable=traefik/d' install-k3s-master.sh                            # gap 2
bash install-k3s-master.sh
cd ../../..

# —— each worker: copy the unpacked directory over, run the same two sed lines, then ——
#   cd deploy/k3s/images && bash install-k3s-worker.sh MASTER_IP && cd ../../..

# —— every node, master and workers ——                                          gap 3
for f in images/*.tar; do sudo k3s ctr images import "$f"; done

# —— back on the master: apply the manifest, then create the secret ——
sudo k3s kubectl apply -f deploy/k3s/rendered.yaml
export PG_PASSWORD="the password from stage 1"
export ADMIN_TOKEN="$(openssl rand -hex 24)"
export LITELLM_API_KEY="the gateway key"
sudo k3s kubectl -n ai-fde-stack create secret generic ai-fde-stack-secrets \
  --from-literal=LITELLM_API_KEY="$LITELLM_API_KEY" \
  --from-literal=DATABASE_URL="postgresql://agent:${PG_PASSWORD}@ai-fde-stack-postgres:5432/agent" \
  --from-literal=ADMIN_TOKEN="$ADMIN_TOKEN" \
  --from-literal=TAVILY_API_KEY=""
sudo k3s kubectl -n ai-fde-stack rollout status deploy/ai-fde-stack

# verify
export NODE_IP="any node IP"
sudo k3s kubectl -n ai-fde-stack get pods -o wide        # two ai-fde-stack pods on different nodes
curl -s -H 'Host: agent.local' "http://${NODE_IP}/v1/models"
```

Checklist:

- [ ] path A: `docker compose ps` shows both containers healthy
- [ ] path B: both app pods Running with different `NODE` values (check the scheduler's result, not the manifest)
- [ ] `/admin/agents` without a token answers 401 (`ADMIN_TOKEN` set) or 503 (unset)
- [ ] the gateway port is allowed: the manifest's NetworkPolicy permits only DNS, Postgres and **443** by default

**Exit condition**: `curl /v1/models` returns the agent list from another machine inside the customer network.

---

## Stage 3 — configure

The admin UI (`http://host:8000/admin`; it prompts for `ADMIN_TOKEN`) edits prompts, model, temperature
and the search switch, creates and deletes agents, and has a test chat. Saves are picked up through
file-change reload, without a restart.

**Where a save lands decides how long it lives:**

| Environment | The admin UI writes | Lost when | The right way |
|---|---|---|---|
| Path A | `/app/config/agents.yaml` inside the container | the container is recreated (changing `.env` and running `docker compose up -d` does that) | back up right away: `docker compose cp app:/app/config/agents.yaml ./agents.yaml.bak` |
| Path B | the copy in **whichever pod served that request** | the other pod never sees it; any pod restart reverts to the ConfigMap | use the UI to try things; commit the final version to the ConfigMap, below |

```bash
# path B: the durable way to change configuration
sudo k3s kubectl -n ai-fde-stack edit configmap ai-fde-stack-config
sudo k3s kubectl -n ai-fde-stack rollout restart deploy/ai-fde-stack
```

Without a Tavily key, empty the agent's `tools` (untick "Tavily 搜索" in the UI). Otherwise the model still
decides to search, receives a "key not configured" notice as the search result, and the answer can look
researched when it is not.

Checklist:

- [ ] tested with the customer's question, not your demo question
- [ ] one question that needs search and one that does not, both tested (with search on)
- [ ] the token spend for that answer is visible in the gateway dashboard
- [ ] the final configuration is in a durable place (path A backup file, path B ConfigMap)

**Exit condition**: one agent answers a question the customer wrote, through the real gateway.

---

## Stage 4 — hand over

Client settings for the customer's IT:

```
Provider: OpenAI-compatible
Base URL: http://host:8000/v1        (path B: http://agent.local/v1, with DNS or hosts pointing at a node)
API key:  any non-empty string
Model:    web-search (or an agent name from the admin UI)
```

**The API key is not checked today. That is a risk, not a setting.** Anyone who can reach the port can
call it and spend the customer's gateway budget. Record it as a known risk and agree on access control:
open the port to named subnets only, or put it behind the customer's existing authenticating gateway.

Multi-turn: clients such as Chatbox and Cherry Studio resend the full history every turn, and the runtime
uses it. A custom client can send an `X-Session-Id` header with only the latest message; history is then
read from Postgres.

The handover document has at least:

| Item | Content |
|---|---|
| On-site owner | name or staff id |
| On-call channel | group, phone or ticket queue |
| Escalation path | first line → second line → vendor |
| Address and access control | the URL, and who may reach it |
| Where configuration lives | backup file path or ConfigMap name |
| Known risks | unchecked API key, non-resumable streams…, linked to [50-postmortems](../50-postmortems/README.md) |
| Credentials | held in the customer's secret store, never in a document |

Checklist:

- [ ] streaming verified in **their** client (many clients and proxies buffer SSE)
- [ ] access control is in place, not only written down
- [ ] every key you typed during the install has been rotated
- [ ] one-page runbook left behind: how to restart, where the logs are, who to call

**Exit condition**: the customer's client streams, and the handover document is with the customer.

---

## Failure appendix (by symptom)

| Symptom | Cause | Fix |
|---|---|---|
| install hangs on a download, then times out | no egress; path B installers curl get.k3s.io by default | everything in the bundle; apply the stage 2 sed to read the local `install.sh` |
| pod stuck in `ErrImagePull` / `ImagePullBackOff` | the image was not imported into **this node's** containerd | `sudo k3s ctr images import` on that node; never `imagePullPolicy: Always` |
| model calls time out, looks like a slow model | NetworkPolicy blocks DNS or the gateway port (only 443 by default; LiteLLM often listens on 4000) | serve the gateway on 443, or add its port to the egress rule in `rendered.yaml` and re-apply |
| the UI says saved, then the change is gone, or the same question gets two styles of answer | each replica keeps its own copy; or the container or pod was recreated | write it back to a durable place, per the stage 3 table |
| pod rejected for violating PodSecurity `restricted` | securityContext edited, or an image that runs as root | restore it per the [security baseline](../30-deploy/security/baseline.md) |
| Ingress unreachable from outside, or 404 | traefik disabled by the installer; or the wrong Host header | remove `--disable=traefik` as in stage 2; send `-H 'Host: agent.local'` or set up DNS |
| streams in curl, arrives all at once in the customer's client | a proxy in between buffers SSE | the runtime already sends `X-Accel-Buffering: no`; turn buffering off at their proxy or gateway too |
| "latest" questions get answers that look invented | no Tavily key: the notice text reached the model as a search result | set the key, or turn that agent's search tool off |
| `/admin` answers 503 | `ADMIN_TOKEN` unset | set it and restart; a 401 means the token typed into the prompt is wrong |
