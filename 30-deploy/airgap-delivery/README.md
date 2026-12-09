# Shipping containerised apps into a network with no internet

**English** · [简体中文](README.zh-CN.md)

The customer says "we are an internal network, nothing goes out". A new delivery engineer usually asks
two things next: is Helm the standard answer, or do we need a pipeline that pushes the app in? This
note answers both: what the industry usually does, how to choose between the options, and where each
one breaks.

The customer side is assumed to be **CCE or a standard Kubernetes cluster** (a managed cluster in the
customer's private cloud, or one they built themselves), using the stack from the
[LiteLLM internal HA gateway](../litellm-ha/README.md) as the worked example. When the customer only
gives you a few machines you install **K3s**; [a separate section](#k3s-compatibility) covers the
differences and how one chart serves both.

The readers are junior delivery engineers and junior SAs. Terms are in bold the first time they
appear and explained in the [glossary](#glossary). Install commands are not repeated here; see the
[field delivery playbook](../../10-playbooks/field-delivery.md) and the
[deploy overview](../README.md).

## The short answer

**Helm is the de facto standard for describing and installing an application. It is not an offline
delivery method.** Offline delivery has to answer three questions, and Helm answers only the last:

1. **How do the artifacts get in?** Images, charts and binaries have to cross the **air-gap**.
2. **Where do they live inside?** In the customer's **image registry** (on CCE, usually **SWR** or
   **Harbor**).
3. **How are they installed and upgraded?** This is where Helm comes in, or a **GitOps** tool
   running inside the customer network.

The pipeline question has its answer in the same picture: **your pipeline cannot reach into the
customer network. It ends at "produce a bundle we can trust".** Once the bundle is across, a
**bastion** inside the network (or the customer's own tooling) runs the install and the cluster
*pulls*. Nothing is pushed from outside.

## The picture: three segments

```mermaid
flowchart LR
  subgraph A["① Build side (online, yours)"]
    direction TB
    SRC["Source repo"] --> CI["CI pipeline<br/>build · scan · SBOM · sign"]
    CI --> REG1[("Company registry<br/>images + charts")]
    REG1 --> PKG["Offline bundle<br/>image tars + chart + values<br/>+ smoke test + checksums"]
  end
  subgraph B["② Crossing the gap (manual / one-way)"]
    direction TB
    MEDIA["USB disk<br/>transfer host / data diode"]
    SCAN["Customer security check<br/>AV · checksum · approval"]
    MEDIA --> SCAN
  end
  subgraph C["③ Customer side (no internet)"]
    direction TB
    BAST["Bastion<br/>kubectl · helm · skopeo"]
    REG2[("Internal registry<br/>SWR / Harbor")]
    K8S["CCE / K8s cluster<br/>(small sites: K3s)"]
    BAST -->|"push images"| REG2
    BAST -->|"helm upgrade --install"| K8S
    K8S -. "pull (imagePullSecret)" .-> REG2
  end
  PKG --> MEDIA
  SCAN --> BAST
```

Each segment has an owner: ① is your engineering and CI, ② is the customer's security and operations
process, ③ is the delivery engineer plus the customer's operators. The classic beginner mistake is to
think only about ③ ("just `helm install` it") and then get stuck in ②: the bundle is too large for the
transfer, the antivirus deletes a binary, the approval takes three days.

## What Helm does and does not do

A **Helm chart** is a template directory: `values.yaml` holds the parameters, `templates/` holds the
Kubernetes manifests. Helm renders them, applies the result, and records a release revision so that
upgrade and rollback work.

| Helm does | Helm does not |
|---|---|
| Package the dozen Kubernetes objects one app needs | Carry the images (a chart names an image, it does not contain it) |
| Parameterise: one values file per customer or platform | Get the images into the customer's registry |
| Record revisions; `helm upgrade`, `helm rollback` | Make sure the cluster can pull from that registry (credentials, CA) |
| Store the chart itself as an **OCI artifact** in a registry | Tell you whether the bundle was tampered with (signatures and checksums do) |

Rows two and three are most of the work. The LiteLLM chart says `repository: ghcr.io/berriai/litellm`
and `imagePullSecrets: swr-cred`. On delivery the repository must point at the internal registry and
the `swr-cred` Secret must exist in the namespace, otherwise Helm reports success and every Pod sits
in `ImagePullBackOff`.

Hence the usual way to put it: **Helm is the standard packaging format, not the standard delivery
process.** Kustomize, plain YAML and Operators all have users, but when you ship to a third party and
need parameters and revisions, Helm is the default.

## The baseline: CCE / K8s + internal registry + bastion

This is the most common shape among vendors doing on-premises delivery, and it is what the LiteLLM
project already does. The customer side has three things:

- **A Kubernetes cluster**: managed (CCE) or self-built. The API server is reachable only from inside.
- **An image registry**: SWR in the same private cloud, or the customer's Harbor. Nodes pull from it.
- **A bastion**: the only machine people log in to, with `kubectl` and `helm`. Everything that
  touches the cluster runs here.

```mermaid
sequenceDiagram
  autonumber
  participant E as Delivery engineer
  participant J as Bastion (customer network)
  participant R as Internal registry (SWR / Harbor)
  participant K as CCE / K8s cluster
  E->>J: Copy bundle in, sha256sum -c
  J->>R: Push image tars, confirm digests match
  J->>J: Reconcile: images the chart renders ⊆ images in the registry
  J->>K: Create namespace and pull credential (imagePullSecret)
  J->>K: helm upgrade --install -f values-cce.yaml
  K->>R: Nodes pull images on demand
  J->>K: Smoke test: call the service from inside the customer network
```

The LiteLLM project has this scripted, and several pieces are worth copying:

| Step | What the LiteLLM project does | Why |
|---|---|---|
| Image into registry | `push-image.sh`: check network, auth and disk first; after the push, read the manifest back from the destination and compare digests | `docker push … \| tail` swallows the exit status, so a failed push looks like success |
| Bundle | `remote-deploy.sh bundle`: rendered values + chart + smoke test in one directory | The bastion needs no Terraform, no cloud credentials, no repo clone |
| Execute | `remote-deploy.sh deploy-app`: `helm upgrade --install` on the bastion | The cluster API has no public endpoint; only the bastion reaches it |
| Secrets | Never at rest: each command streams them over SSH into a tmpfs (`/dev/shm`) directory that is removed on exit | The bastion is shared; it should not keep a cluster-admin credential |
| Verify | `remote-deploy.sh verify`: smoke test on the bastion | "helm returned 0" is not "the service works" |

The only difference from a truly offline site is step 1. In the cloud the bastion can pull from a
public mirror and push to SWR (`mirror-image.sh`). Offline, the bastion has no egress, so images
arrive as tars in the bundle and go into the registry with `docker load` + `docker push`, or
`skopeo copy docker-archive:… docker://…`. **From step 2 onward the two cases are identical.** That is
the argument for using the bastion-and-bundle flow even in the cloud: one set of scripts, and offline
only swaps where the images come from.

## The three tiers the industry uses

The baseline above is the middle of three tiers. Ordered from most to least manual work per delivery:

### Tier 1: a hand-carried bundle, imported on every node

`docker save` the images to tars, then on **every node** at the site `docker load` or
`k3s ctr images import`, then `helm template | kubectl apply`. No registry; images live on the nodes.

This repo's [`build-offline-package.sh`](../../scripts/build-offline-package.sh) is tier 1. It works
because the values set `pullPolicy: IfNotPresent` and the image name carries no registry prefix, so
Pods only look locally.

- **Fits**: one machine or two or three nodes, a few upgrades a year. In practice, K3s.
- **Costs**: every new node needs another import; a Pod scheduled onto a node that was missed goes
  `ImagePullBackOff`. On CCE, where nodes autoscale and get replaced, this tier does not hold.

### Tier 2: internal registry + bastion scripts (the baseline)

See the previous section. Most on-premises vendors live here. Besides your own scripts there are
off-the-shelf tools:

- **Zarf**: packages images, charts and git repos into one artifact; `zarf init` starts a registry
  inside the cluster and deploys rewrite image references automatically. Reached 1.0 under the
  OpenSSF in November 2026. Useful when the customer network has **no** registry.
- **Hauler** (Rancher Government): collects images, charts and files into a local store;
  `hauler store serve` stands up a temporary registry on site. Moves things, does not deploy them.
- Cluster installers such as KubeSphere's KubeKey and Sealos follow the same "offline bundle +
  installer" pattern.

- **Fits**: many nodes, nodes that change, a customer who has or will run a registry. On CCE it is
  essentially the only sensible option.
- **Costs**: you maintain image rewrites and pull credentials; the registry is one more thing to run
  (certificates, disk, backup).

### Tier 3: GitOps inside the customer network

The customer runs a git server (Gitea / GitLab) and **Argo CD** or Flux. Delivery means getting the
new version in: images into SWR / Harbor, chart and values into internal git. Argo CD sees the desired
state change and converges the cluster.

```mermaid
flowchart LR
  PKG["Offline bundle<br/>(across the gap)"] --> R[("Internal registry<br/>SWR / Harbor")]
  PKG --> G[("Internal git<br/>chart + values per environment")]
  G -->|"watch"| ARGO["Argo CD"]
  ARGO -->|"render Helm, apply"| K8S["CCE / K8s cluster"]
  K8S -. "pull" .-> R
  ARGO -->|"drift: cluster ≠ git, alert"| OPS["Customer operators"]
```

Argo CD usually still runs Helm underneath. GitOps does not replace Helm; it replaces a person typing
`helm upgrade` on the bastion.

- **Fits**: one customer with many environments (dev, test, prod, several regions) that must stay
  identical, frequent upgrades, and a platform team on the customer side.
- **Costs**: git and Argo CD to run inside; without a platform team, nobody will know how to use it
  six months later.

### So what is "a pipeline that pushes the app"?

If the customer network **already** has CI/CD (Jenkins, KubeSphere DevOps, the DevOps platform of
their private cloud), the request is often "plug your app into our pipeline". Then you deliver images
(into their registry) + a chart + a pipeline definition or instructions, and their pipeline deploys
from the internal registry. Common at large state-owned enterprises and banks; it is tier 2 or tier 3
run by the customer.

Your own internet-side pipeline stops at ① in every tier.

## How to choose

```mermaid
flowchart TD
  Q0{"Does the customer give you<br/>a K8s cluster (CCE / self-built)<br/>or a few bare machines?"}
  Q0 -->|"≤ 3 bare machines"| Q2{"≤ 4 upgrades a year?"}
  Q2 -->|yes| T1["Tier 1: install K3s + hand-carried bundle<br/>enable the embedded registry mirror"]
  Q2 -->|no| T2a["Tier 2: K3s + a registry in the bundle<br/>(registry / Hauler / Zarf)"]
  Q0 -->|K8s cluster| Q1{"Is there an internal registry?<br/>(SWR / Harbor)"}
  Q1 -->|no| T2c["Tier 2: ask the customer to enable one,<br/>or let Zarf run one in the cluster"]
  Q1 -->|yes| Q3{"Platform team that already<br/>runs Argo CD / its own CI?"}
  Q3 -->|no| T2b["Tier 2 (baseline):<br/>bastion + bundle + helm"]
  Q3 -->|yes| T3["Tier 3: plug into their GitOps / pipeline"]
```

Rule of thumb: **choose by what the customer already has, not by what you would like to use.** Bring
Argo CD to a customer with two servers and you become the only person who operates it.

## K3s compatibility

When the customer gives you bare machines, installing K3s yourself is the least work (offline install
in the [deploy overview](../README.md#k3s-offline)). The goal is **one chart, two values files**:
`values-cce.yaml` and `values-k3s.yaml`, with no forked templates.

| Concern | CCE / standard K8s | K3s | How the chart stays compatible |
|---|---|---|---|
| Image source | SWR / Harbor with `imagePullSecrets` | Imported on the nodes (tier 1), or a bundled registry (tier 2) | Make `image.repository` and `imagePullSecrets` parameters; the K3s file may leave them empty |
| Rewriting image references | Write the internal registry into values | Or leave the chart alone and mirror the public name to the internal registry in `/etc/rancher/k3s/registries.yaml` | Support both; on K3s prefer `registries.yaml`, one less chart change |
| Sharing images across nodes | The registry does it | Enable the **Embedded Registry Mirror** (`--embedded-registry`): import on one node, others pull peer-to-peer | No chart change |
| Entry point | ELB + CCE Ingress annotations (`kubernetes.io/elb.*`) or Envoy Gateway | Bundled Traefik Ingress; `LoadBalancer` is served by ServiceLB on node IPs | Make `ingress.className` and `annotations` parameters; no ELB annotations in the K3s file |
| Storage | Cloud disk StorageClass | `local-path` (data lives on one node and dies with it) | Make `storageClass` a parameter; plan database backup separately on K3s |
| Database, cache | Managed RDS, Redis | Usually in-cluster StatefulSets | A switch between "external connection string" and "bundled" |
| Node churn | Nodes autoscale and get replaced | Nodes are mostly fixed | This is why tier 1 does not work on CCE |
| Where commands run | The bastion | Often the master node itself | Same bundle layout, different machine |

Two traps worth calling out:

- **K3s uses containerd, not Docker.** Images loaded with `docker load` on the node are invisible to
  K3s. Use `k3s ctr images import`, or drop the tars into `/var/lib/rancher/k3s/agent/images/` so K3s
  imports them on start.
- **`registries.yaml` only takes effect after K3s restarts**, and it has to be changed on every node.

This repo's [`values.yaml`](../helm/ai-fde-stack/values.yaml) is the K3s flavour today
(`storageClass: local-path`, no registry prefix); the LiteLLM chart is the CCE flavour. Converging on
"one chart, two values files" is the next step for both projects.

## How to measure it

| Metric | How to measure | Bar (reference) |
|---|---|---|
| Bundle completeness | Reconcile the images the chart renders against the images in the bundle; the difference must be empty | Difference = 0, checked on every build |
| Image integrity | After pushing to the internal registry, read the manifest back; digest matches the build side | 100% (LiteLLM's `push-image.sh` already does this) |
| Install time on site | From copying the bundle in to a passing smoke test | ≤ 1 hour per cluster |
| Manual steps | Commands a person has to type in the playbook | Over 20 means write an installer |
| Bundle size | `du -sh` | Fits the media the customer allows (some diodes cap file size) |
| Upgrade and rollback time | From start to a passing smoke test on the new version; same for rollback | Rollback ≤ upgrade |
| Traceability | Every running image maps back to a digest, an SBOM and a signature | 100% digests or immutable tags |

A starting point for the reconciliation:

```bash
helm template app ./chart -f values-cce.yaml \
  | grep -E '^\s*image:' | awk '{print $2}' | tr -d '"' | sort -u > want.txt
# packed.txt is the list the packaging script actually docker-saved; must be empty
comm -23 want.txt packed.txt
```

## Where it breaks

Symptom first, because that is what you search for on site.

| Symptom | Usual cause | Prevention |
|---|---|---|
| Some Pods `ImagePullBackOff` | Missing image: init containers, Helm hook Jobs, images an Operator pulls at runtime; `helm template` cannot see them | Before packaging, do a full install online and list **running** images with `kubectl get pods -A -o jsonpath` |
| All Pods `ImagePullBackOff` with 401 / `unauthorized` | No pull credential in the namespace, or it expired (SWR's temporary login is valid for 24 hours) | Use a long-lived credential or a robot account; the install script creates the Secret before the chart |
| Same tag behaves differently on site and in test | Mutable tag (`latest`, or a re-pushed tag) | Pin by digest; enable immutable tags in the registry |
| `exec format error` | amd64 image on arm64 hardware (common in domestic-substitution sites: Kunpeng, Phytium) | Build multi-arch images; package for the customer's architecture |
| `x509: certificate signed by unknown authority` | Internal Harbor with a self-signed certificate the nodes do not trust | Ship the CA; distribute it to every node's containerd config as step one |
| CRD changes ignored after upgrade | Helm creates CRDs in `crds/` on first install only and never upgrades them | Manage CRDs separately; `kubectl apply` them before the upgrade |
| Checksum fails on site, or files vanish | Damaged media, antivirus deleting binaries, diode limits on size or type | Ship sha256 checksums; ask the customer's security team about media and file types early |
| Nodes fail to join, certificates "expire" | No NTP inside, clocks drift | Check node clocks before install; point at the customer's internal NTP |

The first row is the most common. `helm template` sees only the images written statically in the
chart; Pods an Operator creates from a CR use image names from the Operator's code or config, and you
only see them once it runs.

## Where this repo stands

- **This repo** is tier 1 + K3s: `build-offline-package.sh` produces `docker save` tars and every
  node runs `k3s ctr images import`. Enough for one- or two-node sites.
- **The LiteLLM project** is tier 2 + CCE: images into SWR with digest verification, the bundle runs
  on the bastion, secrets never at rest.

Limits I accept, and what comes next:

- **No image reconciliation yet.** Next, add the `comm` check above to both packaging scripts and
  fail the build on a non-empty difference.
- **Tags, not digests.** Both charts use `tag: "x.y.z"` and rely on the discipline of never
  re-pushing a tag.
- **No signatures or SBOMs.** Checksums are enough until the customer's security team asks; then
  cosign + syft.
- **Two charts, not one.** The goal is one chart with `values-cce.yaml` and `values-k3s.yaml`.
- Zero-downtime upgrades get their own note (L7-03 in TOPICS).

## Glossary

| Term | Meaning |
|---|---|
| **Air-gap / isolated network** | A network physically or logically cut off from the internet. Strict air-gaps need approval even for one-way transfer; loose ones simply have no egress. |
| **Network gatekeeper / data diode / transfer host** | Ways across the gap. A gatekeeper (网闸) does controlled exchange between two networks; a data diode (光闸) is one-way only; a transfer host (摆渡机) is a machine plugged into each side in turn, with files carried by hand. |
| **Bastion (jump host)** | The only machine inside the customer network operators may log in to; every cluster operation starts here and is audited. |
| **Container image** | A read-only package of an app and its runtime. Named `registry/name:tag`, e.g. `harbor.local/ai/app:2.1.1`. |
| **Image registry** | The service that stores and serves images. Nodes pull from it when Pods start. |
| **SWR** | Huawei Cloud's container image service (SoftWare Repository for Container); CCE pulls from it by default. |
| **Harbor** | The most common self-hosted registry, a CNCF graduated project, with RBAC, vulnerability scanning, replication and immutable tags. |
| **imagePullSecret** | A Kubernetes Secret holding registry credentials. Pods reference it to pull from a registry that needs login; it is per namespace. |
| **Tag vs digest** | A tag is a human name that can be moved to other content; a digest is the content's sha256 and changes if the content does. `app@sha256:…` always means the same bytes. |
| **OCI / OCI artifact** | OCI is the open standard for image format and registry protocol. An OCI artifact is anything stored in a registry under that standard: images, Helm charts, SBOMs, signatures. Offline, one registry holds everything. |
| **Helm / Helm chart** | The Kubernetes package manager. A chart is templates plus default parameters; `helm install/upgrade/rollback` manage the release. |
| **values.yaml** | The chart's parameter file. One per customer or platform; change this, not the templates. |
| **CCE** | Huawei Cloud Container Engine, a managed Kubernetes service. The provider runs the control plane; nodes sit in your VPC. |
| **K3s** | A lightweight Kubernetes distribution in a single binary, with official air-gap install bundles; suited to edge and few-machine sites. |
| **containerd / ctr** | The component that actually runs containers on a node; `ctr` is its CLI. `k3s ctr images import` loads a tar into the node. |
| **registries.yaml** | K3s's registry config; maps a public registry name to an internal one without touching the chart. |
| **Embedded Registry Mirror** | A built-in K3s feature (based on Spegel) that lets nodes share the images they already have, without a separate registry. |
| **Image mirroring** | Copying images between registries, usually with a name rewrite. Tools: `skopeo copy`, `oras`, Harbor replication rules. |
| **Offline bundle** | Everything one delivery needs: images, chart, rendered values, smoke test, checksums, instructions. |
| **CI/CD pipeline** | Automated build, test and release. In offline delivery it ends at "produce the bundle". |
| **GitOps** | Declaring the desired cluster state in git and letting an in-cluster tool keep converging to it. A pull model. |
| **Argo CD / Flux** | The two mainstream GitOps tools; both deploy Helm charts directly. |
| **Operator / CRD** | An Operator is a controller in the cluster that manages a kind of app; a CRD is the custom resource type it defines. Operators pull extra images at runtime, and CRD upgrades need separate handling. |
| **SBOM** | Software bill of materials: which components and versions an image contains. Security teams use it to find vulnerabilities. Tool: syft. |
| **Image signing** | Signing an image digest with a private key so the site can verify with the public key that it came from you unchanged. Tool: cosign. Offline, use a local key pair, not the public transparency log. |
| **Checksum** | A file's sha256. The cheapest integrity check: if `sha256sum -c` fails, stop. |
| **Zarf / Hauler** | Two open-source air-gap delivery tools. Zarf packages, hosts and deploys; Hauler only collects and moves. |
| **Xinchuang (信创)** | China's domestic hardware and software substitution: typically arm64 CPUs (Kunpeng, Phytium) and Kylin or UOS operating systems. For delivery it means multi-arch images. |

## References

- [K3s: Embedded Registry Mirror](https://docs.k3s.io/installation/registry-mirror)
- [Helm: Use OCI-based registries](https://helm.sh/docs/topics/registries)
- [Zarf 1.0 release (Cloud Native Now)](https://cloudnativenow.com/uncategorized/openssf-releases-zarf-1-0-for-air-gapped-kubernetes-software-delivery/)
- [Hauler (Rancher Government)](https://ranchergovernment.com/blog/simplifying-the-airgap-experience-with-rancher-government-hauler)
- [The LiteLLM internal HA gateway deployment project](https://github.com/damokuye-ethanhuang/huaweicloud-ha-litellm-deploy)
