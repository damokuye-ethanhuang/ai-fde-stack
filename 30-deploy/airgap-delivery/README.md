# Deploying containerised apps onto a customer's internal K8s: options, trade-offs, recommendation

**English** · [简体中文](README.zh-CN.md)

When the customer network cannot reach the internet, there are three common ways to deploy a
containerised application onto the customer's Kubernetes cluster: the vendor pushes images to the
internal registry and deploys with Helm, GitOps syncs inside the network, or the delivery goes to the
customer's own CI/CD for them to release. Using
**deploying the LiteLLM gateway** as the example, this note covers what to prepare beforehand, how
each option works, what it costs, and which one to pick.

## Assumptions

- **The customer already runs Kubernetes** (1.28 or later, CCE or self-built); neither the cluster nor
  the rest of the internal network can reach the internet.
- **The internal network has an image registry** (**Harbor**, or **SWR** in a private cloud). Option 1
  covers what to do when it does not.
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
preparation that all three options share.

## Preparation

### What to collect from the customer

Send this table a week before the visit and get every answer. Any missing item can stop the work on
site.

| Item | Why | Example |
|---|---|---|
| K8s version and node CPU architecture | The chart needs ≥ 1.28; arm64 nodes need arm64 images | 1.29, amd64 |
| Registry address and project | Decides the image references in values | `harbor.example.internal/litellm` |
| Push and pull accounts | Push to load images on site; pull becomes the imagePullSecret. Prefer **robot accounts** | `robot$litellm-push` / `robot$litellm-pull` |
| Registry certificate | With a self-signed certificate, both the laptop and the nodes must trust it; see below for how to get it | `harbor-ca.crt` |
| Namespace and permissions | Can you create the namespace, Secrets and Jobs? | `litellm`, namespace admin |
| PostgreSQL and Redis endpoints | LiteLLM keeps keys, spend and rate limits there | host, port, database; passwords entered on site |
| Model endpoint | The internal model service LiteLLM forwards to | `http://model.example.internal/v1` |
| Entry point | Ingress class, load balancer, hostname and certificate | `nginx`, `llm-gw.example.internal` |
| How the laptop connects | Cable or VPN; can it reach the API server and the registry? | VPN, 6443 and 443 open |
| Media and approval rules | USB allowed? file-size cap? antivirus scan? change window? | USB allowed, ≤ 4 GB per file |

### Getting the registry certificate

If the customer's Harbor uses a certificate from a public CA, there is nothing to do. If it is
self-signed or issued by the customer's internal CA, get the **root certificate** (the CA, not
Harbor's own server certificate) and put it in `certs/`:

- **Ask the customer's registry administrator.** This is the preferred route: the source is trusted,
  and it settles who configures trust on the nodes.
- **Download it from Harbor**: an administrator finds a "Registry Root Certificate" download link under
  Administration → Configuration → System Settings, or calls `GET /api/v2.0/systeminfo/getcert`.
- **Read the chain from the server, then verify it**:

  ```bash
  openssl s_client -connect harbor.example.internal:443 -showcerts </dev/null
  ```

  The last certificate in the output is usually the root. A certificate obtained this way **must be
  checked against the administrator's fingerprint** (`openssl x509 -in harbor-ca.crt -noout
  -fingerprint -sha256`) before use; otherwise you trust whatever the network handed you.

It is used in two places: `skopeo` on the laptop references it with `--cert-dir certs/`, and every
node's containerd must trust it. The latter is usually configured by the customer's operators; confirm
it is done beforehand.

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
  that number. Numbers are two digits in steps of 10: the tens digit is the phase (0 check, 1 images,
  2 secrets, 3 install, 4 verify, 9 operations), so a new step between two others takes a free number
  such as `15-` and nothing after it is renamed.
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

## Option 1: internal registry + Helm (the vendor deploys)

Images go into the customer's internal registry, nodes pull from it, and the vendor's engineer installs
and upgrades with Helm from the laptop. This is the most common way to deploy on premises.

![Option 1 step by step: verify, push images, create Secrets, install, verify](diagrams/seq.en.svg)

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
| Scale-out and node replacement do not matter; nodes pull for themselves | Needs a registry plus push and pull accounts |
| A namespace and a registry account are enough; no node login | Pull credentials to maintain; an expired account stops pulls |
| Helm keeps revisions; upgrade and rollback are one command each | Self-signed certificates must be trusted on both the laptop and the nodes |
| Fully scripted; a new customer changes only `values-site.yaml` | |

**Fits**: nearly every customer with a Kubernetes cluster and an internal registry.

If the internal network has **no** registry and the deployment is long-lived, bring one with you:

- **Zarf**: packages images and charts into one artifact; `zarf init` starts a registry inside the
  cluster and deploys rewrite image references automatically. Reached 1.0 under the OpenSSF in
  November 2026.
- **Hauler** (Rancher Government): collects images and charts into a local store; `hauler store serve`
  stands up a temporary registry on site. It only moves things; you still deploy with Helm.

## Option 2: GitOps inside the network (the vendor commits, the cluster syncs)

The customer network has a git server (Gitea / GitLab) and **Argo CD**, set up and maintained by the
vendor or already run by the customer's platform team. Images still go into the internal registry, but nobody runs `helm upgrade`: the chart and per-environment values are committed to
internal git, Argo CD syncs the change and keeps checking that the cluster matches git.

![Option 2: GitOps inside the customer network](diagrams/gitops.en.svg)

With LiteLLM: the customer has dev, test and prod gateways, one values file each. Upgrading LiteLLM
means pushing the new image, changing the tag in values and committing; Argo CD syncs the environments
in turn. A hand edit in the cluster is detected and alerted.

| Pros | Cons |
|---|---|
| Cheapest way to keep many environments identical | Git and Argo CD to run inside |
| Every change is a commit; audit and rollback are the git log | Who maintains it must be agreed up front, or nobody uses it after six months |
| Hand edits in the cluster are detected | High setup cost; not worth it for one environment |

**Fits**: many environments for one customer, frequent upgrades, and a customer who lets the vendor
run GitOps inside, or whose platform team already does.

## Option 3: deliver into the customer's CI/CD (the customer runs the release)

The customer network has a central release platform (Jenkins, GitLab CI, KubeSphere DevOps, or the
DevOps platform of their private cloud), and every app must ship through it. **The vendor does not
deploy.** The vendor hands the delivery to the customer's artifact intake; scanning, admission,
approval, the change window, test before prod, and the deployment itself are run by the customer's
pipeline and process.

![Option 3: the vendor delivers to the customer's artifact intake, the customer's pipeline runs the release](diagrams/cicd.en.svg)

**Flow:**

1. **The vendor submits the delivery**: upload the delivery directory to the intake the customer names
   (an upload channel of their artifact repository, or import from media per their process).
2. **The customer scans and admits it**: their security team scans the images, checks the SBOM and
   checksums; on pass, images go into the internal registry and the chart into the artifact repository.
3. **Wire up the pipeline (first time only)**: the customer's platform team builds the LiteLLM release
   pipeline from the vendor's template and parameter guide. Environment parameters (registry, database,
   model endpoint) and secrets are configured by the customer in their platform, never in the delivery.
4. **The customer runs the release**: raise the change, get approval, deploy to test inside the change
   window, verify, then prod. The pipeline runs `helm upgrade --install` or the platform's own deploy
   task.
5. **Verify and roll back**: the customer runs the vendor's `40-verify.sh`; on failure they follow the
   rollback steps in the release notes (`helm rollback`). The vendor supports remotely or on site
   during the window but does not operate anything.

**The delivery** is the same directory as option 1, used differently:

| File | Role in option 3 |
|---|---|
| `images/`, `charts/`, `images.txt`, `SHA256SUMS` | What the customer scans and admits |
| `values/values-base.yaml` | Shared defaults; the customer layers their environment parameters on top |
| `pipeline/` (new) | Pipeline templates (e.g. `Jenkinsfile`, `.gitlab-ci.yml`) and a parameter guide for first-time setup |
| `RELEASE-NOTES.md` (new) | What changed, upgrade notes (e.g. database migration), rollback steps, expected duration |
| `scripts/40-verify.sh`, `90-rollback.sh` | Handed to the customer to run |
| `scripts/10-push-images.sh`, `30-install.sh` | Unused; replaced by the customer's intake and pipeline |

**Who does what:**

| Task | Vendor | Customer |
|---|---|---|
| Build images and chart, assemble the delivery directory | Owns | — |
| Vulnerability scan, SBOM check, admission | Provides SBOM and checksums | Owns |
| Pipeline template | Provides; helps with first setup | Owns rollout and upkeep |
| Environment parameters and secrets | Provides the parameter guide | Owns configuration |
| Change approval, release window, running the release | Provides release notes; supports in the window | Owns |
| Post-release verification | Provides the script | Runs it |
| Rollback decision | Advises | Decides and executes |

| Pros | Cons |
|---|---|
| Fits the customer's change management and audit; they keep full control of prod | The customer sets the pace; even hotfixes go through the process |
| The vendor needs no production access, which eases security review | Debugging depends on the customer; the vendor cannot see the site |
| Routine upgrades are handed over; no site visit each time | Every platform differs; the pipeline template needs adapting |
| | Some platforms take plain YAML, not Helm; render with `helm template` before delivering |

**Fits**: large state-owned enterprises, banks, carriers and others with a central release platform
and change process that do not let vendors touch production.

## Option 2 vs option 3

Both avoid an engineer typing `helm upgrade`, so they are easy to confuse. They answer different
questions: option 2 is about **the deployment mechanism**, option 3 is about **who runs the release**.

| | Option 2 in-network GitOps | Option 3 customer CI/CD |
|---|---|---|
| Who starts a release | The vendor commits to git (or the customer, as agreed) | The customer, through their change process |
| Mechanism | Argo CD **continuously pulls** and converges the cluster to git | The pipeline **pushes once** and finishes |
| A hand edit in the cluster | Detected and reverted or alerted | Ignored until the next release overwrites it |
| Who owns the tooling | Usually the vendor sets it up and maintains it | The customer's platform team |
| Vendor access needed | Commit access to internal git | Upload access to the artifact intake only |
| Approval and release window | Git merge approval, coarse | Embedded in the customer's change process |
| Typical customer | Many environments, frequent upgrades, happy for the vendor to run operations | Central release platform, vendor kept away from prod |

They can also stack: the customer's release platform may run Argo CD underneath, with the pipeline
only committing the new version to git. The mechanism is then GitOps, but the release still belongs
to the customer, so the option 3 division of work applies.

## The three options side by side

| | Option 1 registry + Helm | Option 2 in-network GitOps | Option 3 customer CI/CD |
|---|---|---|---|
| Who deploys | The vendor's engineer | Argo CD, automatically | The customer's pipeline |
| Customer provides | Registry account + namespace access | Registry + git + Argo CD | Their release platform and process |
| First deployment effort | Medium | High | Medium, depends on their platform |
| Effort per upgrade | Low (one command) | Lowest (one commit) | Low for the vendor; the customer runs the process |
| Rollback | `helm rollback` | Revert the commit | The customer follows the release notes |
| Consistency across environments | Medium | Good | Depends on their platform |
| Vendor access to prod | Needed | Git commit access | None |
| Typical site | Most on-premises deployments | Many environments, frequent upgrades | Central release platform, strict change management |

## Recommendation

**Default to option 1: internal registry + Helm, with the delivery directory above.** Because:

- It asks little of the customer: a registry account and one namespace, which nearly every customer
  with Kubernetes can grant.
- Every step is scripted, the site is under control, and the vendor can debug directly.
- It grows into the others: swap `helm upgrade` for Argo CD and it is option 2; add `pipeline/` and
  `RELEASE-NOTES.md` to the delivery directory and it is option 3's delivery.

Pick another option when the conditions are clear: option 2 for many environments, frequent upgrades
and a customer happy for the vendor to run operations; option 3 when the customer requires their
release platform and keeps vendors away from prod. If the internal network has no registry, ask for a
Harbor or bring one with Zarf / Hauler first, then choose as below.

![Choosing an option by what the customer already has](diagrams/decision.en.svg)

Rule of thumb: **choose by what the customer already has, not by what you would like to use.** Bring
Argo CD to a customer with one environment and no platform team and you become its only operator.

### Deployment tool: why Helm

In all three options the "describe and install the app" step is almost always **Helm**: LiteLLM's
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
| `exec format error` | amd64 image on arm64 nodes (common in domestic-substitution sites: Kunpeng, Phytium) | Confirm node architecture beforehand; prepare matching images |
| `x509: certificate signed by unknown authority` | Self-signed registry certificate not trusted by the laptop or the nodes | Get the CA beforehand; the customer adds it to containerd's trust on the nodes |
| Migration Job fails, install times out | Wrong database address or password, or a network policy blocks the database | `00-preflight.sh` tests database and Redis reachability first |
| LiteLLM starts but calls fail | Wrong or unreachable model endpoint | The smoke test must include one real model call |
| Checksums fail after copying in | Damaged media, antivirus deleting binaries | Ship `SHA256SUMS`; ask the customer about media and file-type rules beforehand |

## Glossary

| Term | Meaning |
|---|---|
| **Air-gap / isolated network** | A network physically or logically cut off from the internet. |
| **One-way transfer device** | An isolation device that physically lets data flow in one direction only, e.g. from the office network into production and never back. Also called a data diode (光闸 in Chinese); common in government, power and defence networks. |
| **Bastion (jump host)** | The machine inside the customer network used to log in and operate the cluster, with every action audited. Some customers require deployments to run there. |
| **Container image** | A read-only package of an app and its runtime, named `registry/name:tag`, e.g. `harbor.example.internal/litellm/litellm:1.106.3`. |
| **Image registry** | The service that stores and serves images; nodes pull from it when Pods start. |
| **Harbor** | The most common self-hosted registry, with RBAC, vulnerability scanning, robot accounts and immutable tags. |
| **SWR** | Huawei Cloud's container image service, commonly used with CCE. |
| **Robot account** | A registry account for programs, scoped to push or pull only, that does not disappear when an employee leaves. |
| **imagePullSecret** | A Kubernetes Secret with registry credentials that Pods reference to pull images; per namespace. |
| **Tag vs digest** | A tag is a human name that can be moved; a digest is the content's sha256 and changes if the content does. |
| **docker-archive** | The tar format `docker save` produces; `skopeo` reads it and pushes it into a registry. |
| **containerd** | The component that actually runs containers on a node; which registry certificates a node trusts is in its config. |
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
| **Artifact intake** | The customer's channel for receiving outside deliveries, usually with scanning and approval before anything reaches the internal registry. |
| **Change window** | The time slot in which the customer allows production changes; releases and rollbacks happen inside it. |
| **Zarf / Hauler** | Two open-source air-gap delivery tools. Zarf packages, hosts and deploys; Hauler only collects and moves. |
| **Xinchuang (信创)** | China's domestic hardware and software substitution: typically arm64 CPUs (Kunpeng, Phytium) and Kylin or UOS; deployments need matching images. |

## References

- The diagrams are generated with [Archify](https://github.com/tt-a1i/archify); the sources are the
  `*.json` files in [`diagrams/`](diagrams/). Edit the JSON, then re-run `archify finalize` and
  `export-svg` to regenerate the SVGs.
- [The LiteLLM internal HA gateway deployment project](https://github.com/damokuye-ethanhuang/huaweicloud-ha-litellm-deploy)
- [Helm: Chart Hooks](https://helm.sh/docs/topics/charts_hooks/)
- [Zarf 1.0 release (Cloud Native Now)](https://cloudnativenow.com/uncategorized/openssf-releases-zarf-1-0-for-air-gapped-kubernetes-software-delivery/)
- [Hauler (Rancher Government)](https://ranchergovernment.com/blog/simplifying-the-airgap-experience-with-rancher-government-hauler)
