# Deploying containerised apps offline: options, trade-offs, recommendation

**English** · [简体中文](README.zh-CN.md)

When the customer network cannot reach the internet, there are four common ways to deploy a
containerised application: import images on each node, an internal registry plus a bastion,
GitOps inside the network, or plugging into the customer's own CI/CD. This note covers how each one
works and what it costs, then gives a recommendation and a way to choose.

The default environment is **CCE or a standard Kubernetes cluster** (managed in the customer's
private cloud, or self-built), with examples from the
[LiteLLM internal HA gateway](../litellm-ha/README.md) deployment project. Sites with only a few bare
machines use **K3s**; the differences are in [K3s compatibility](#k3s-compatibility). Terms are in bold
the first time they appear and explained in the [glossary](#glossary). Install commands are in the
[field delivery playbook](../../10-playbooks/field-delivery.md) and the [deploy overview](../README.md).

## The three things every offline deployment has to solve

Whichever option you pick, it answers the same three questions:

1. **Getting in**: how images, charts and binaries cross the **air-gap**.
2. **Where they live**: in an internal **image registry** (SWR / Harbor), or imported onto every node.
3. **Install and upgrade**: who runs the install, with what tool, and how it rolls back.

```mermaid
flowchart LR
  subgraph A["① Build side (online)"]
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
    BAST -->|"install / upgrade"| K8S
    K8S -. "pull (imagePullSecret)" .-> REG2
  end
  PKG --> MEDIA
  SCAN --> BAST
```

Two conclusions hold for every option:

- **An internet-side pipeline cannot push into the customer network.** Build-side CI ends at
  "produce a bundle we can trust"; once across the gap, people or tools inside run the install and
  the cluster *pulls* from the internal registry.
- **② is where you get stuck, not ③.** A bundle too large to transfer, antivirus deleting a binary,
  a three-day approval: each costs more time than installing the app. Ask about media, file-size
  limits and the approval process before you travel.

The four options differ mainly in ③: where the images live and who runs the install.

## Option 1: import on each node

`docker save` the images to tars, then on **every node** at the site `docker load` (on K3s,
`k3s ctr images import`), and deploy with Helm or `kubectl apply`. No registry: images live only on
the nodes, the chart sets `pullPolicy: IfNotPresent`, and image names carry no registry prefix.

This repo's [`build-offline-package.sh`](../../scripts/build-offline-package.sh) is option 1.

| Pros | Cons |
|---|---|
| Simplest; the customer provides nothing | Every new node needs another import |
| The bundle's contents are obvious, easy to debug | A Pod scheduled to a missed node goes `ImagePullBackOff` |
| Good for a first POC, running the same day | Breaks on clusters whose nodes autoscale or get replaced (CCE) |
| | Upgrades are manual node by node, and easy to miss |

**Fits**: one machine or two or three fixed nodes, a few upgrades a year. In practice, K3s. With the
K3s **Embedded Registry Mirror** enabled, importing on one node lets the others pull peer-to-peer,
which eases the per-node chore.

## Option 2: internal registry + bastion

The customer network has an image registry (**SWR** in the same private cloud, or the customer's
**Harbor**) and a **bastion**. The bundle is copied to the bastion, images are pushed into the
registry, `helm upgrade --install` runs from the bastion, and nodes pull from the registry.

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

The LiteLLM project already scripts this flow. Several pieces are worth copying:

| Step | What the LiteLLM project does | Why |
|---|---|---|
| Image into registry | `push-image.sh`: check network, auth and disk first; after the push, read the manifest back and compare digests | `docker push … \| tail` swallows the exit status, so a failed push looks like success |
| Bundle | `remote-deploy.sh bundle`: rendered values + chart + smoke test in one directory | The bastion needs no Terraform, no cloud credentials, no repo clone |
| Execute | `remote-deploy.sh deploy-app`: `helm upgrade --install` on the bastion | The cluster API has no public endpoint; only the bastion reaches it |
| Secrets | Each command streams them over SSH into a tmpfs (`/dev/shm`) directory removed on exit | The bastion is shared; it should not keep a cluster-admin credential |
| Verify | `remote-deploy.sh verify`: smoke test on the bastion | "helm returned 0" is not "the service works" |

Cloud and offline differ only in where step 2 gets its images. In the cloud the bastion pulls from a
public mirror and pushes to SWR (`mirror-image.sh`); offline, images arrive as tars in the bundle and
go in with `docker load` + `docker push`, or `skopeo copy docker-archive:… docker://…`. Everything
after that is identical, so run the cloud deployments the same bastion-and-bundle way and the
scripts barely change offline.

| Pros | Cons |
|---|---|
| Node churn does not matter; the cluster pulls for itself | Needs a registry, or a customer who lets you run one |
| Push once, every node can pull | Image-name rewrites and pull credentials to maintain (credentials expire) |
| Helm keeps revisions; upgrade and rollback are one command | The registry needs operating: certificates, disk, backup |
| Fully scriptable; quality does not depend on who is on site | The bastion needs `kubectl`, `helm` and friends prepared |

**Fits**: the customer provides a Kubernetes cluster with many or changing nodes. On CCE it is
essentially the only sensible option, and it is the most common approach among vendors doing
on-premises delivery.

If the customer network has **no** registry, two tools bring one with them:

- **Zarf**: packages images and charts into one artifact; `zarf init` starts a registry inside the
  cluster and deploys rewrite image references automatically. Reached 1.0 under the OpenSSF in
  November 2026.
- **Hauler** (Rancher Government): collects images, charts and files into a local store;
  `hauler store serve` stands up a temporary registry on site. It only moves things; you still deploy
  with Helm.

## Option 3: GitOps inside the network

The customer runs a git server (Gitea / GitLab) and **Argo CD** or Flux. Delivery pushes images into
the internal registry and commits the chart and per-environment values to internal git; Argo CD sees
the desired state change, converges the cluster, and keeps watching for drift.

```mermaid
flowchart LR
  PKG["Offline bundle<br/>(across the gap)"] --> R[("Internal registry<br/>SWR / Harbor")]
  PKG --> G[("Internal git<br/>chart + values per environment")]
  G -->|"watch"| ARGO["Argo CD"]
  ARGO -->|"render Helm, apply"| K8S["CCE / K8s cluster"]
  K8S -. "pull" .-> R
  ARGO -->|"drift: cluster ≠ git, alert"| OPS["Customer operators"]
```

It is a layer on top of option 2: same registry, and Argo CD usually still renders with Helm. What it
replaces is a person typing commands on the bastion.

| Pros | Cons |
|---|---|
| Cheapest way to keep many environments (dev, test, prod, regions) identical | Two more components inside: git and Argo CD |
| Every change is a commit; audit and rollback are the git log | Needs a customer platform team, or nobody uses it after six months |
| Hand edits in the cluster are detected and alerted | High first-time setup cost; not worth it for a single environment |

**Fits**: many environments for one customer, frequent upgrades, a platform team that already uses
or will adopt GitOps.

## Option 4: plug into the customer's CI/CD

The customer network **already** has CI/CD (Jenkins, KubeSphere DevOps, their private cloud's DevOps
platform) and every app must go through it. You deliver images (into their registry) + a chart + a
pipeline definition or deployment instructions, and their pipeline deploys.

| Pros | Cons |
|---|---|
| Fits the customer's change management and audit rules | The customer runs the deploy; debugging depends on their cooperation |
| Routine upgrades after delivery can be handed over | Every platform differs; the adaptation effort is unpredictable |
| You do not need long-term access to their environment | Pipeline capability varies; some accept YAML but not Helm |

**Fits**: large state-owned enterprises, banks, and others with a central DevOps platform and change
process. It is option 2 or option 3 with the customer as the operator.

## The four options side by side

| | 1 Import on nodes | 2 Registry + bastion | 3 In-network GitOps | 4 Customer CI/CD |
|---|---|---|---|---|
| Customer provides | A few machines | Registry + bastion + cluster | Registry + git + Argo CD + cluster | Their whole platform |
| First delivery effort | Low | Medium | High | Medium, depends on their platform |
| Effort per upgrade | High (per node) | Low (one command) | Lowest (a commit) | Low (they run it) |
| Node churn | Not supported | Supported | Supported | Supported |
| Rollback | Manual | `helm rollback` | Revert the commit | Depends on their platform |
| Consistency across environments | Poor | Medium | Good | Depends on their platform |
| Demands on the customer team | None | Basic operations | A platform team | A platform team |
| Typical site | POC, K3s single node / small cluster | CCE / K8s on-premises delivery | Many environments, frequent upgrades | Large enterprise central platform |

## Recommendation

**Default to option 2: internal registry + bastion + Helm.** Because:

- It asks the least of the customer that still scales: one registry and one bastion, which most
  customers with Kubernetes already have.
- Cloud and offline use the same flow with a different image source, so the scripts carry over.
- It degrades to option 1 (a K3s site can start without a registry), upgrades smoothly to option 3
  (swap `helm upgrade` for Argo CD), and its output (images + chart) is exactly what option 4 needs.

Pick another option only when the conditions are clear: option 1 for a two- or three-machine POC;
option 3 when the customer has a platform team and many environments; option 4 when the customer
requires their platform.

```mermaid
flowchart TD
  Q0{"Does the customer give you<br/>a K8s cluster (CCE / self-built)<br/>or a few bare machines?"}
  Q0 -->|"≤ 3 bare machines"| Q2{"≤ 4 upgrades a year?"}
  Q2 -->|yes| T1["Option 1: K3s + import on nodes<br/>enable the embedded registry mirror"]
  Q2 -->|no| T2a["Option 2: K3s + a registry in the bundle<br/>(registry / Hauler / Zarf)"]
  Q0 -->|K8s cluster| Q4{"Must everything go through<br/>the customer's CI/CD platform?"}
  Q4 -->|yes| T4["Option 4: deliver images + chart<br/>into their pipeline"]
  Q4 -->|no| Q1{"Is there an internal registry?<br/>(SWR / Harbor)"}
  Q1 -->|no| T2c["Option 2: ask the customer to enable one,<br/>or let Zarf run one in the cluster"]
  Q1 -->|yes| Q3{"Many environments, frequent upgrades,<br/>and a customer platform team?"}
  Q3 -->|no| T2b["Option 2 (recommended):<br/>bastion + bundle + Helm"]
  Q3 -->|yes| T3["Option 3: in-network GitOps"]
```

Rule of thumb: **choose by what the customer already has, not by what you would like to use.** Bring
Argo CD to a customer with two servers and you become its only operator.

### Deployment tool: Helm or something else

In all four options the "describe and install the app" step is almost always **Helm**: it packages
the dozen Kubernetes objects of one app into a chart, one `values.yaml` per customer or platform,
with built-in revisions and rollback, and Argo CD and most customer platforms take charts directly.
Kustomize and plain YAML have users too, but lack parameters and revisions when shipping to a third
party.

Helm only installs. It does not get images into the network, make sure the cluster can pull them, or
tell you whether the bundle was tampered with. The LiteLLM chart says
`repository: ghcr.io/berriai/litellm` and `imagePullSecrets: swr-cred`; on delivery the repository
must point at the internal registry and the credential must exist in the namespace first, otherwise
Helm reports success and the Pods never get their images.

## K3s compatibility

When the customer gives you bare machines, installing K3s yourself is the least work (offline install
in the [deploy overview](../README.md#k3s-offline)). The goal is **one chart, two values files**:
`values-cce.yaml` and `values-k3s.yaml`, with no forked templates.

| Concern | CCE / standard K8s | K3s | How the chart stays compatible |
|---|---|---|---|
| Image source | SWR / Harbor with `imagePullSecrets` | Imported on nodes (option 1), or a bundled registry (option 2) | Make `image.repository` and `imagePullSecrets` parameters; the K3s file may leave them empty |
| Rewriting image references | Write the internal registry into values | Or mirror the public name to the internal registry in `/etc/rancher/k3s/registries.yaml` | Support both; on K3s prefer `registries.yaml`, one less chart change |
| Sharing images across nodes | The registry does it | Enable the **Embedded Registry Mirror** (`--embedded-registry`); nodes pull peer-to-peer | No chart change |
| Entry point | ELB + CCE Ingress annotations (`kubernetes.io/elb.*`) or Envoy Gateway | Bundled Traefik Ingress; `LoadBalancer` served by ServiceLB on node IPs | Make `ingress.className` and `annotations` parameters |
| Storage | Cloud disk StorageClass | `local-path` (data lives on one node and dies with it) | Make `storageClass` a parameter; plan database backup separately on K3s |
| Database, cache | Managed RDS, Redis | Usually in-cluster StatefulSets | A switch between "external connection string" and "bundled" |
| Node churn | Nodes autoscale and get replaced | Mostly fixed | This is why option 1 does not work on CCE |
| Where commands run | The bastion | Often the master node | Same bundle layout, different machine |

Two common traps:

- **K3s uses containerd, not Docker.** Images loaded with `docker load` are invisible to K3s. Use
  `k3s ctr images import`, or drop the tars into `/var/lib/rancher/k3s/agent/images/` so K3s imports
  them on start.
- **`registries.yaml` only takes effect after K3s restarts**, and it must be changed on every node.

## How to measure it

| Metric | How to measure | Bar (reference) |
|---|---|---|
| Bundle completeness | Reconcile the images the chart renders against the images in the bundle | Difference = 0, checked on every build |
| Image integrity | After pushing to the internal registry, read the manifest back; digest matches the build side | 100% |
| Install time on site | From copying the bundle in to a passing smoke test | ≤ 1 hour per cluster |
| Manual steps | Commands a person has to type in the playbook | Over 20 means write an install script |
| Bundle size | `du -sh` | Fits the media the customer allows |
| Upgrade and rollback time | From start to a passing smoke test; same for rollback | Rollback ≤ upgrade |
| Traceability | Every running image maps back to a digest, an SBOM and a signature | 100% digests or immutable tags |

A starting point for the image reconciliation:

```bash
helm template app ./chart -f values-cce.yaml \
  | grep -E '^\s*image:' | awk '{print $2}' | tr -d '"' | sort -u > want.txt
# packed.txt is the list the packaging script actually docker-saved; must be empty
comm -23 want.txt packed.txt
```

## Common failures

Listed by symptom, because that is what you search for on site.

| Symptom | Usual cause | Prevention |
|---|---|---|
| Some Pods `ImagePullBackOff` | Missing image: init containers, Helm hook Jobs, images an Operator pulls at runtime; `helm template` cannot see them | Before packaging, do a full install online and list **running** images with `kubectl get pods -A -o jsonpath` |
| All Pods `ImagePullBackOff` with 401 / `unauthorized` | No pull credential in the namespace, or it expired (SWR's temporary login lasts 24 hours) | Use a long-lived credential or robot account; create the Secret before installing the chart |
| Same tag behaves differently on site and in test | Mutable tag (`latest`, or a re-pushed tag) | Pin by digest; enable immutable tags in the registry |
| `exec format error` | amd64 image on arm64 hardware (common in domestic-substitution sites: Kunpeng, Phytium) | Build multi-arch images; package for the customer's architecture |
| `x509: certificate signed by unknown authority` | Internal Harbor with a self-signed certificate the nodes do not trust | Ship the CA; distribute it to every node's containerd config first |
| CRD changes ignored after upgrade | Helm creates CRDs in `crds/` on first install only and never upgrades them | Manage CRDs separately; `kubectl apply` them before the upgrade |
| Checksum fails on site, or files vanish | Damaged media, antivirus deleting binaries, diode limits on size or type | Ship sha256 checksums; ask the customer's security team about media and file types early |
| Nodes fail to join, certificates "expire" | No NTP inside, clocks drift | Check node clocks before install; point at the customer's internal NTP |

## Where the two projects stand

- **This repo** is option 1 + K3s: `build-offline-package.sh` produces `docker save` tars and every
  node runs `k3s ctr images import`.
- **The LiteLLM project** is option 2 + CCE: images into SWR with digest verification, the bundle runs
  on the bastion, secrets never at rest.

Next:

- **Image reconciliation**: add the `comm` check above to both packaging scripts and fail the build
  on a non-empty difference.
- **Digests instead of tags**: both charts use `tag: "x.y.z"` and rely on never re-pushing a tag.
- **Signatures and SBOMs**: checksums are enough until the customer's security team asks; then
  cosign + syft.
- **One chart**: converge on one chart with `values-cce.yaml` and `values-k3s.yaml`.
- Zero-downtime upgrades get their own note (L7-03 in TOPICS).

## Glossary

| Term | Meaning |
|---|---|
| **Air-gap / isolated network** | A network physically or logically cut off from the internet. Strict air-gaps need approval even for one-way transfer; loose ones simply have no egress. |
| **Network gatekeeper / data diode / transfer host** | Ways across the gap. A gatekeeper (网闸) does controlled exchange between two networks; a data diode (光闸) is one-way only; a transfer host (摆渡机) is plugged into each side in turn, with files carried by hand. |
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
| **CI/CD pipeline** | Automated build, test and release. Offline, the build-side pipeline ends at "produce the bundle". |
| **GitOps** | Declaring the desired cluster state in git and letting an in-cluster tool keep converging to it. A pull model. |
| **Argo CD / Flux** | The two mainstream GitOps tools; both deploy Helm charts directly. |
| **Operator / CRD** | An Operator is a controller in the cluster that manages a kind of app; a CRD is the custom resource type it defines. Operators pull extra images at runtime, and CRD upgrades need separate handling. |
| **SBOM** | Software bill of materials: which components and versions an image contains. Security teams use it to find vulnerabilities. Tool: syft. |
| **Image signing** | Signing an image digest with a private key so the site can verify with the public key that it came from you unchanged. Tool: cosign. Offline, use a local key pair, not the public transparency log. |
| **Checksum** | A file's sha256. The cheapest integrity check: if `sha256sum -c` fails, stop. |
| **Zarf / Hauler** | Two open-source air-gap delivery tools. Zarf packages, hosts and deploys; Hauler only collects and moves. |
| **Xinchuang (信创)** | China's domestic hardware and software substitution: typically arm64 CPUs (Kunpeng, Phytium) and Kylin or UOS operating systems. For deployment it means multi-arch images. |

## References

- [K3s: Embedded Registry Mirror](https://docs.k3s.io/installation/registry-mirror)
- [Helm: Use OCI-based registries](https://helm.sh/docs/topics/registries)
- [Zarf 1.0 release (Cloud Native Now)](https://cloudnativenow.com/uncategorized/openssf-releases-zarf-1-0-for-air-gapped-kubernetes-software-delivery/)
- [Hauler (Rancher Government)](https://ranchergovernment.com/blog/simplifying-the-airgap-experience-with-rancher-government-hauler)
- [The LiteLLM internal HA gateway deployment project](https://github.com/damokuye-ethanhuang/huaweicloud-ha-litellm-deploy)
