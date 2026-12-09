# Deploying containerised apps onto a customer's internal K8s: options, trade-offs, recommendation

**English** · [简体中文](README.zh-CN.md)

When the customer network cannot reach the internet, there are four common ways to deploy a
containerised application onto the customer's Kubernetes cluster: import images on each node, an
internal registry plus Helm, GitOps inside the network, or the customer's own CI/CD. Using
**deploying the LiteLLM gateway** as the example, this note covers what to prepare beforehand, how
each option works, what it costs, and which one to pick.

## Assumptions

- **The customer already runs Kubernetes** (1.28 or later, CCE or self-built); neither the cluster nor
  the rest of the internal network can reach the internet.
- **The internal network has an image registry** (**Harbor**, or **SWR** in a private cloud). Options 1
  and 2 cover what to do when it does not.
- **The engineer's laptop can join the customer network** (a cable on site or a customer VPN) and reach
  both the cluster API server and the registry. If the customer requires every operation to run on a
  **bastion**, copy the same delivery directory there; the steps do not change.
- **The workload is LiteLLM**: one LiteLLM image, one Helm chart (with a database migration Job), and
  PostgreSQL and Redis provided by the customer. The chart comes from the
  [LiteLLM deployment project](https://github.com/damokuye-ethanhuang/huaweicloud-ha-litellm-deploy);
  the architecture is described in [LiteLLM as an internal HA gateway](../litellm-ha/README.md).

Terms are in bold the first time they appear and explained in the [glossary](#glossary).

## The picture

![Overview: prepare beforehand, the engineer's laptop joins the customer network, push images and install onto K8s](diagrams/overview.en.svg)

The work has two parts:

1. **Preparation** (on the company network): collect everything the LiteLLM deployment needs into one
   **delivery directory**, verify it, and copy it to the engineer's laptop.
2. **On site** (inside the customer network): the laptop joins the customer network, pushes the images
   into the internal registry, installs with Helm, and runs a smoke test.

Nine times out of ten, how the site visit goes is decided by part one. The next chapter is a reusable
preparation that all four options share.

## Preparation

### What to collect from the customer

Send this table a week before the visit and get every answer. Any missing item can stop the work on
site.

| Item | Why | Example |
|---|---|---|
| K8s version and node CPU architecture | The chart needs ≥ 1.28; arm64 nodes need arm64 images | 1.29, amd64 |
| Registry address and project | Decides the image references in values | `harbor.example.internal/litellm` |
| Push and pull accounts | Push to load images on site; pull becomes the imagePullSecret. Prefer **robot accounts** | `robot$litellm-push` / `robot$litellm-pull` |
| Registry certificate | With a self-signed certificate, both the laptop and the nodes must trust it | `harbor-ca.crt` |
| Namespace and permissions | Can you create the namespace, Secrets and Jobs? | `litellm`, namespace admin |
| PostgreSQL and Redis endpoints | LiteLLM keeps keys, spend and rate limits there | host, port, database; passwords entered on site |
| Model endpoint | The internal model service LiteLLM forwards to | `http://model.example.internal/v1` |
| Entry point | Ingress class, load balancer, hostname and certificate | `nginx`, `llm-gw.example.internal` |
| How the laptop connects | Cable or VPN; can it reach the API server and the registry? | VPN, 6443 and 443 open |
| Media and approval rules | USB allowed? file-size cap? antivirus scan? change window? | USB allowed, ≤ 4 GB per file |

### The delivery directory

Everything goes in one directory whose name carries the version. On site, this directory is all you
need.

![Delivery directory layout](diagrams/bundle.en.svg)

```text
litellm-delivery-1.106.3/
├── README.md                 # on-site steps: run the scripts in order
├── images.txt                # image list: internal reference + digest
├── SHA256SUMS                # checksums of every file in the directory
├── images/
│   └── litellm-1.106.3.tar   # docker-archive format
├── charts/
│   └── litellm-0.1.0.tgz     # output of helm package
├── values/
│   ├── values-base.yaml      # shared defaults: replicas, resources, probes
│   └── values-site.yaml      # this customer: registry, entry point, model endpoint (no passwords)
├── tools/                    # binaries for the laptop: helm, kubectl, skopeo
├── certs/                    # the customer's registry CA
└── scripts/
    ├── 00-preflight.sh       # verify SHA256SUMS; check cluster, registry, database reachability
    ├── 10-push-images.sh     # push per images.txt, read digests back and compare
    ├── 20-create-secrets.sh  # prompt for passwords; create imagePullSecret and app Secret
    ├── 30-install.sh         # helm upgrade --install
    ├── 40-verify.sh          # smoke test
    └── 90-rollback.sh        # helm rollback to the previous revision
```

Rules:

- **No passwords in the directory.** `values-site.yaml` holds addresses only; the database password and
  `LITELLM_MASTER_KEY` are entered at the prompt of `20-create-secrets.sh` and go straight into a
  Kubernetes Secret.
- **The image list is the single source.** `images.txt` drives packaging, pushing and reconciliation;
  no script names an image on its own.
- **Scripts run in numbered order and are safe to re-run.** If one fails, fix the cause and re-run from
  that number.
- **A new customer changes only `values-site.yaml` and `certs/`.** Everything else is identical across
  customers, which is what makes the directory reusable.

### Checks before you leave

| Check | How | Pass |
|---|---|---|
| Image list complete | Render the chart, extract every image, reconcile with `images.txt` | Empty difference |
| Image architecture | `skopeo inspect docker-archive:images/litellm-1.106.3.tar`, read `Architecture` | Matches the customer's nodes |
| Checksums | `sha256sum -c SHA256SUMS` | All OK |
| Chart renders | `helm template` with both values files | No errors; images point at the customer registry |
| Full rehearsal | On a test cluster with no internet access, run `00` through `40` | Smoke test passes |
| Tools work | Run every binary in `tools/` on the laptop you will take | Prints a version |

Image reconciliation:

```bash
helm template litellm charts/litellm-0.1.0.tgz \
  -f values/values-base.yaml -f values/values-site.yaml \
  | grep -E '^\s*image:' | awk '{print $2}' | tr -d '"' | sort -u > /tmp/rendered.txt
awk '{print $1}' images.txt | sort -u > /tmp/listed.txt
comm -23 /tmp/rendered.txt /tmp/listed.txt   # must print nothing
```

In the LiteLLM chart the migration Job and the Deployment share one image, so the list has one entry.
Init containers, sidecars and hook Jobs in other applications are exactly what this step catches.

## Option 1: import images on each node

No registry: the image tar is imported straight into each node's container runtime, and Pods find the
image locally.

**How:**

1. Get SSH access to every node and copy `images/litellm-1.106.3.tar` to each.
2. Import on every node. Kubernetes nodes usually run **containerd**, and the image must go into the
   `k8s.io` namespace for the kubelet to see it:

   ```bash
   for node in $(cat nodes.txt); do
     scp images/litellm-1.106.3.tar "$node":/tmp/
     ssh "$node" sudo ctr -n k8s.io images import /tmp/litellm-1.106.3.tar
   done
   ```

3. In values, use the imported image name, set `pullPolicy` to `IfNotPresent` or `Never`, and set no
   `imagePullSecrets`.
4. The rest matches option 2: `20-create-secrets.sh`, `30-install.sh`, `40-verify.sh`.

**Where it breaks:**

- **The kubelet garbage-collects images.** When node disk usage passes `imageGCHighThresholdPercent`
  (85% by default), the kubelet deletes images no running container uses. Once a LiteLLM Pod is
  evicted or recreated, its image may be gone and the Pod sits in `ErrImageNeverPull` or
  `ImagePullBackOff`.
- **New nodes have nothing.** After a scale-out or node replacement (managed node pools do this on
  their own), the new node has no image.
- **It needs SSH on every node.** Many customers grant Kubernetes access but no node login, which rules
  this option out.
- **Every upgrade repeats the import on every node.** Miss one and it is a latent failure.

| Pros | Cons |
|---|---|
| No registry needed | Needs SSH on every node |
| Fastest first run; fine for a POC | Images get garbage-collected; a recreated Pod may not start |
| Easy to debug: the image is on the node | Scale-out and node replacement need a re-import |
| | Upgrades repeat node by node and are easy to miss |

**Fits**: no registry and none allowed, a short POC, few fixed nodes. A `nodeSelector` that pins
LiteLLM to the imported nodes reduces surprises. For anything long-lived, move to option 2.

## Option 2: internal registry + Helm

Images go into the customer's internal registry, nodes pull from it, and the laptop installs and
upgrades with Helm. This is the most common way to deploy on premises.

![Option 2 step by step: verify, push images, create Secrets, install, verify](diagrams/seq.en.svg)

**How** (each step is a script in the delivery directory):

1. **`00-preflight.sh`**: verify `SHA256SUMS`; `kubectl version` to reach the cluster; `skopeo login`
   to reach the registry; confirm the namespace exists or can be created; test PostgreSQL, Redis and
   the model endpoint.
2. **`10-push-images.sh`**: push each entry of `images.txt` with **skopeo**, then read the digest back
   from the registry and compare:

   ```bash
   skopeo copy --dest-cert-dir certs/ \
     docker-archive:images/litellm-1.106.3.tar \
     docker://harbor.example.internal/litellm/litellm:1.106.3
   skopeo inspect --cert-dir certs/ \
     docker://harbor.example.internal/litellm/litellm:1.106.3 | jq -r .Digest
   ```

3. **`20-create-secrets.sh`**: create the pull credential `regcred` and the app Secret `litellm-env`
   LiteLLM needs (`DATABASE_URL`, `LITELLM_MASTER_KEY`, `LITELLM_SALT_KEY`, `REDIS_PASSWORD`).
   Passwords are typed at the prompt and never written to disk.
4. **`30-install.sh`**:

   ```bash
   helm upgrade --install litellm charts/litellm-0.1.0.tgz -n litellm \
     -f values/values-base.yaml -f values/values-site.yaml \
     --set existingSecret=litellm-env --set 'imagePullSecrets[0].name=regcred' \
     --wait --timeout 15m
   ```

   LiteLLM's database migration is a **Helm hook** Job (`pre-install` / `pre-upgrade`) that runs before
   the Deployment. If it fails, the install stops there, so new Pods never run against an old schema.
5. **`40-verify.sh`**: from inside the customer network, call `/health/readiness` and one
   `/v1/chat/completions`, proving LiteLLM reaches the database, Redis and the model endpoint.

Several practices from the LiteLLM deployment project go straight into these scripts:

| Practice | Source | Why |
|---|---|---|
| Read the manifest back after a push and compare digests | `push-image.sh` | `docker push … \| tail` swallows the exit status, so a failed push looks like success |
| Run from one directory holding rendered values, chart and smoke test | `remote-deploy.sh bundle` | The machine that runs it needs no source tree and no extra credentials |
| Pass secrets through a tmpfs directory (`/dev/shm`) removed on exit | `remote-deploy.sh` | The machine may be shared, e.g. a bastion, and should keep no credential |
| Smoke-test from inside after the install | `remote-deploy.sh verify` | "helm returned 0" is not "the service works" |

| Pros | Cons |
|---|---|
| Scale-out, node replacement and image GC do not matter; nodes pull for themselves | Needs a registry plus push and pull accounts |
| No node SSH; Kubernetes and registry access are enough | Pull credentials to maintain; an expired account stops pulls |
| Helm keeps revisions; upgrade and rollback are one command each | Self-signed certificates must be trusted on both the laptop and the nodes |
| Fully scripted; a new customer changes only `values-site.yaml` | |

**Fits**: nearly every customer with a Kubernetes cluster and an internal registry.

If the internal network has **no** registry and the deployment is long-lived, bring one with you:

- **Zarf**: packages images and charts into one artifact; `zarf init` starts a registry inside the
  cluster and deploys rewrite image references automatically. Reached 1.0 under the OpenSSF in
  November 2026.
- **Hauler** (Rancher Government): collects images and charts into a local store; `hauler store serve`
  stands up a temporary registry on site. It only moves things; you still deploy with Helm.

## Option 3: GitOps inside the network

The customer runs a git server (Gitea / GitLab) and **Argo CD**. Images still go into the internal
registry, but nobody runs `helm upgrade`: the chart and per-environment values are committed to
internal git, Argo CD syncs the change and keeps checking that the cluster matches git.

![Option 3: GitOps inside the customer network](diagrams/gitops.en.svg)

With LiteLLM: the customer has dev, test and prod gateways, one values file each. Upgrading LiteLLM
means pushing the new image, changing the tag in values and committing; Argo CD syncs the environments
in turn. A hand edit in the cluster is detected and alerted.

| Pros | Cons |
|---|---|
| Cheapest way to keep many environments identical | Git and Argo CD to run inside |
| Every change is a commit; audit and rollback are the git log | Needs a customer platform team, or nobody uses it after six months |
| Hand edits in the cluster are detected | High setup cost; not worth it for one environment |

**Fits**: many environments for one customer, frequent upgrades, and a platform team that already
uses or will adopt GitOps.

## Option 4: plug into the customer's CI/CD

The customer has a central release platform (Jenkins, KubeSphere DevOps, ...) and every app must ship
through it. You deliver images (into their registry) + a chart + deployment instructions, and their
pipeline deploys. The delivery directory still applies; their release job replaces `30-install.sh`.

| Pros | Cons |
|---|---|
| Fits the customer's change management and audit | The customer runs the deploy; debugging needs their help |
| Routine upgrades can be handed over | Every platform differs; adaptation effort is unpredictable |
| No long-term access to their environment | Some platforms take YAML, not Helm; render with `helm template` first |

**Fits**: large state-owned enterprises, banks and others with a central release platform and change
process.

## The four options side by side

| | 1 Import on nodes | 2 Registry + Helm | 3 In-network GitOps | 4 Customer CI/CD |
|---|---|---|---|---|
| Customer provides | Node SSH | Registry accounts + K8s access | Registry + git + Argo CD | Their release platform |
| First deployment effort | Low | Medium | High | Medium, depends on their platform |
| Effort per upgrade | High (per node) | Low (one command) | Lowest (one commit) | Low (they run it) |
| Scale-out / node replacement | Re-import | Unaffected | Unaffected | Unaffected |
| Rollback | Manual | `helm rollback` | Revert the commit | Depends on their platform |
| Consistency across environments | Poor | Medium | Good | Depends on their platform |
| Demands on the customer team | Low | Basic operations | A platform team | A platform team |
| Typical site | Short POC | Most on-premises deployments | Many environments, frequent upgrades | Central release platform |

## Recommendation

**Default to option 2: internal registry + Helm, with the delivery directory above.** Because:

- It asks little of the customer: a registry account and access to one namespace, which nearly every
  customer with Kubernetes can grant.
- It does not depend on nodes; scale-out, replacement and image GC do not affect it.
- It grows into option 3 (swap `helm upgrade` for Argo CD), and the delivery directory is already what
  option 4 needs.

Pick another option only when the conditions are clear: option 1 for a POC with no registry; option 3
when there are many environments and a platform team; option 4 when the customer requires their
platform.

![Choosing an option by what the customer already has](diagrams/decision.en.svg)

Rule of thumb: **choose by what the customer already has, not by what you would like to use.** Bring
Argo CD to a customer with one environment and no platform team and you become its only operator.

### Deployment tool: why Helm

In all four options the "describe and install the app" step is almost always **Helm**: LiteLLM's
Deployment, Service, Ingress, ConfigMap, migration Job and the rest are one chart; each customer gets
one `values-site.yaml`; revisions and rollback are built in; Argo CD and most customer platforms take
charts directly.

Helm only installs. Getting images into the registry, making sure the cluster can pull them, and
proving the files were not tampered with are the job of `images.txt`, `10-push-images.sh`,
`20-create-secrets.sh` and `SHA256SUMS` in the delivery directory.

## How to measure it

| Metric | How | Bar (reference) |
|---|---|---|
| Completeness | Reconcile the images the chart renders with `images.txt` | Difference = 0, on every build |
| Image integrity | Read digests back after the push and compare with `images.txt` | 100% |
| Time on site | From joining the customer network to a passing smoke test | ≤ 1 hour |
| Manual work on site | Commands typed outside the numbered scripts | 0; fold any into a script |
| Upgrade and rollback time | From start to a passing smoke test; same for rollback | Rollback ≤ upgrade |
| Reusability | Files changed for a new customer | Only `values-site.yaml` and `certs/` |

## Common failures

Listed by symptom, because that is what you search for on site.

| Symptom | Usual cause | Prevention |
|---|---|---|
| Some Pods `ImagePullBackOff` | Missing image: init containers, sidecars, hook Jobs not in the list | Reconcile the image list and rehearse on a test cluster with no internet access |
| All Pods `ImagePullBackOff` with 401 / `unauthorized` | No pull credential in the namespace, or the account expired | Use a non-expiring robot account; create the Secret before installing |
| Option 1: a recreated Pod cannot find its image | The kubelet garbage-collected it, or the Pod landed on a new node | Move to option 2; pin nodes with `nodeSelector` meanwhile |
| `exec format error` | amd64 image on arm64 nodes (common in domestic-substitution sites: Kunpeng, Phytium) | Confirm node architecture beforehand; prepare matching images |
| `x509: certificate signed by unknown authority` | Self-signed registry certificate not trusted by the laptop or the nodes | Get the CA beforehand; the customer adds it to containerd's trust on the nodes |
| Migration Job fails, install times out | Wrong database address or password, or a network policy blocks the database | `00-preflight.sh` tests database and Redis reachability first |
| LiteLLM starts but calls fail | Wrong or unreachable model endpoint | The smoke test must include one real model call |
| Checksums fail after copying in | Damaged media, antivirus deleting binaries | Ship `SHA256SUMS`; ask the customer about media and file-type rules beforehand |

## Glossary

| Term | Meaning |
|---|---|
| **Air-gap / isolated network** | A network physically or logically cut off from the internet. |
| **Data diode (光闸)** | A one-way isolation device that physically lets data flow in only one direction; common in government, power and defence networks. |
| **Bastion (jump host)** | The machine inside the customer network used to log in and operate the cluster, with every action audited. Some customers require deployments to run there. |
| **Container image** | A read-only package of an app and its runtime, named `registry/name:tag`, e.g. `harbor.example.internal/litellm/litellm:1.106.3`. |
| **Image registry** | The service that stores and serves images; nodes pull from it when Pods start. |
| **Harbor** | The most common self-hosted registry, with RBAC, vulnerability scanning, robot accounts and immutable tags. |
| **SWR** | Huawei Cloud's container image service, commonly used with CCE. |
| **Robot account** | A registry account for programs, scoped to push or pull only, that does not disappear when an employee leaves. |
| **imagePullSecret** | A Kubernetes Secret with registry credentials that Pods reference to pull images; per namespace. |
| **Tag vs digest** | A tag is a human name that can be moved; a digest is the content's sha256 and changes if the content does. |
| **docker-archive** | The tar format `docker save` produces; both `skopeo` and `ctr` read it. |
| **containerd / ctr** | The component that actually runs containers on a node, and its CLI; Kubernetes images live in the `k8s.io` namespace. |
| **Image GC** | The kubelet deleting unused images under disk pressure, controlled by `imageGCHighThresholdPercent`. |
| **skopeo** | A tool that copies and inspects images without a Docker daemon; handy for pushing tars from a laptop. |
| **Helm / chart** | The Kubernetes package manager; a chart is templates plus defaults, `helm upgrade --install` installs or upgrades, `helm rollback` rolls back. |
| **Values file** | The chart's parameters. Here split into shared `values-base.yaml` and one `values-site.yaml` per customer. |
| **Helm hook** | A task a chart runs automatically before or after install and upgrade; LiteLLM's migration Job is one. |
| **Delivery directory** | Everything one deployment needs: images, chart, values, tools, scripts, checksums, instructions. |
| **GitOps** | Declaring the desired cluster state in git and letting an in-cluster tool keep converging to it. |
| **Argo CD** | The mainstream GitOps tool; deploys Helm charts directly. |
| **SBOM** | Software bill of materials: which components and versions an image contains; security teams use it to find vulnerabilities. |
| **Image signing** | Signing an image digest with a private key so the site can verify origin and integrity with the public key; tool: cosign. |
| **Checksum** | A file's sha256. If `sha256sum -c` fails, stop. |
| **Zarf / Hauler** | Two open-source air-gap delivery tools. Zarf packages, hosts and deploys; Hauler only collects and moves. |
| **Xinchuang (信创)** | China's domestic hardware and software substitution: typically arm64 CPUs (Kunpeng, Phytium) and Kylin or UOS; deployments need matching images. |

## References

- The diagrams are generated with [Archify](https://github.com/tt-a1i/archify); the sources are the
  `*.json` files in [`diagrams/`](diagrams/). Edit the JSON, then re-run `archify finalize` and
  `export-svg` to regenerate the SVGs.
- [The LiteLLM internal HA gateway deployment project](https://github.com/damokuye-ethanhuang/huaweicloud-ha-litellm-deploy)
- [Kubernetes: Garbage collection of unused containers and images](https://kubernetes.io/docs/concepts/architecture/garbage-collection/)
- [Helm: Chart Hooks](https://helm.sh/docs/topics/charts_hooks/)
- [Zarf 1.0 release (Cloud Native Now)](https://cloudnativenow.com/uncategorized/openssf-releases-zarf-1-0-for-air-gapped-kubernetes-software-delivery/)
- [Hauler (Rancher Government)](https://ranchergovernment.com/blog/simplifying-the-airgap-experience-with-rancher-government-hauler)
