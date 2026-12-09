# 在客户内网 K8s 上部署容器化应用：方案、优劣与推荐

[English](README.md) · **简体中文**

客户网络不能访问互联网时，把容器化应用部署到客户的 K8s 集群上，常见有三种方案：
供应商把镜像推进内网仓库后用 Helm 部署、在客户内网用 GitOps 自动同步、把交付件交给客户自己的 CI/CD 发布。
这篇以**部署 LiteLLM 网关**为例，讲清楚事前要准备什么、每种方案怎么做、优劣在哪，最后给出推荐。

## 场景假设

- **客户已有 K8s 集群**（版本 ≥ 1.28，CCE 或自建均可），集群和整个内网都不能访问互联网。
- **客户内网有镜像仓库**（**Harbor**，或私有云里的 **SWR**）；没有的情况在方案一里单独说明。
- **工程师的电脑可以接入客户网络**（现场接网线或客户提供的 VPN），能访问集群的 API Server 和内网仓库。
  如果客户规定所有操作必须在 **bastion** 上执行，把同一个交付目录拷到 bastion 上，步骤不变。
- **要部署的是 LiteLLM**：一个 LiteLLM 镜像，一个 Helm chart（包含数据库迁移 Job），
  PostgreSQL 和 Redis 由客户提供。chart 来自 [LiteLLM 部署工程](https://github.com/damokuye-ethanhuang/huaweicloud-ha-litellm-deploy)，
  架构见[把 LiteLLM 部署成内网高可用网关](../litellm-ha/README.zh-CN.md)。

专业词第一次出现时加粗，解释见[名词表](#名词表)。

## 全景

![部署全景：事前准备、工程师电脑接入客户内网、推镜像并安装到 K8s](diagrams/overview.zh.svg)

整个过程分两段：

1. **事前准备**（在公司网络完成）：把部署 LiteLLM 要用的全部物料收进一个**交付目录**，校验完整，拷到工程师电脑上。
2. **现场实施**（在客户内网完成）：工程师电脑接入客户网络，把镜像推进内网仓库，用 Helm 装到集群，做冒烟测试。

现场能不能顺利，九成取决于第一段。下一章是一份可复用的事前准备，三种方案都用它。

## 事前准备

### 向客户收集的信息

出发前一周把这张表发给客户，逐项拿到答案。缺任何一项，现场都可能停下来等。

| 项目 | 为什么需要 | 示例 |
|---|---|---|
| K8s 版本和节点 CPU 架构 | chart 要求 ≥ 1.28；arm64 节点要用 arm64 镜像 | 1.29，amd64 |
| 内网仓库地址、项目名 | 决定 values 里的镜像地址 | `harbor.example.internal/litellm` |
| 仓库的推送账号和拉取账号 | 推送账号用于现场推镜像；拉取账号做成 imagePullSecret，建议用**机器人账号** | `robot$litellm-push` / `robot$litellm-pull` |
| 仓库证书 | 自签证书时工程师电脑和节点都要信任它；获取方式见下文 | `harbor-ca.crt` |
| 命名空间和权限 | 是否允许自建命名空间、能否创建 Secret 和 Job | `litellm`，命名空间管理员 |
| PostgreSQL、Redis 连接信息 | LiteLLM 的 Key、用量、限流都依赖它们 | 地址、端口、库名；密码现场填写 |
| 模型服务地址 | LiteLLM 要转发到的内网模型端点 | `http://model.example.internal/v1` |
| 入口方式 | Ingress 类名、负载均衡、域名和证书 | `nginx`，`llm-gw.example.internal` |
| 工程师电脑接入方式 | 网线还是 VPN；能否访问 API Server 和仓库 | VPN，已放通 6443 和 443 |
| 介质和审批要求 | 是否允许 U 盘、单文件大小上限、杀毒扫描、变更窗口 | 允许 U 盘，单文件 ≤ 4 GB |

### 仓库证书怎么拿

客户的 Harbor 如果用的是公认 CA 签发的证书，什么都不用做。如果是自签证书或客户内部 CA 签发的，
要拿到**根证书**（CA 证书，不是 Harbor 自己的服务器证书），放进交付目录的 `certs/`：

- **找客户的仓库管理员要**，这是首选。证书来源可信，也顺便确认了后面节点侧的信任由谁配置。
- **从 Harbor 界面下载**：管理员登录后，在"系统管理 → 配置 → 系统设置"里有"镜像库根证书"的下载链接；
  也可以调用接口 `GET /api/v2.0/systeminfo/getcert`。
- **从服务端读出证书链再核对**：

  ```bash
  openssl s_client -connect harbor.example.internal:443 -showcerts </dev/null
  ```

  输出里最后一张证书通常是根证书。这种方式拿到的证书**必须和管理员核对指纹**
  （`openssl x509 -in harbor-ca.crt -noout -fingerprint -sha256`）后才能用，否则等于信任了网络上任何人给你的证书。

拿到以后有两处要用：工程师电脑上 `skopeo` 用 `--cert-dir certs/` 引用它；每个节点的 containerd 要信任它，
这一步一般由客户运维在节点上配置，事前确认已经做好。

### 交付目录

所有物料放在一个目录里，目录名带版本号。现场只需要这一个目录。

![交付目录结构](diagrams/bundle.zh.svg)

```text
litellm-delivery-1.106.3/
├── README.md                 # 现场步骤：按脚本编号执行
├── images.txt                # 镜像清单：内网地址 + digest
├── SHA256SUMS                # 目录内所有文件的校验和
├── images/
│   └── litellm-1.106.3.tar   # docker-archive 格式
├── charts/
│   └── litellm-0.1.0.tgz     # helm package 打出的 chart
├── values/
│   ├── values-base.yaml      # 通用默认值：副本数、资源、探针
│   └── values-site.yaml      # 本客户：仓库地址、入口、模型端点（不含密码）
├── tools/                    # 工程师电脑用的二进制：helm、kubectl、skopeo
├── certs/                    # 客户仓库 CA
└── scripts/
    ├── 00-preflight.sh       # 校验 SHA256SUMS，检查集群、仓库、数据库连通性
    ├── 10-push-images.sh     # 按 images.txt 推镜像，推完读回 digest 核对
    ├── 20-create-secrets.sh  # 现场输入密码，创建 imagePullSecret 和应用 Secret
    ├── 30-install.sh         # helm upgrade --install
    ├── 40-verify.sh          # 冒烟测试
    └── 90-rollback.sh        # helm rollback 到上一个版本
```

几条规则：

- **密码不进目录。** `values-site.yaml` 只放地址类配置；数据库密码、`LITELLM_MASTER_KEY` 由
  `20-create-secrets.sh` 现场提示输入，直接写进 K8s Secret。
- **镜像清单是唯一来源。** `images.txt` 同时驱动打包、推送、对账，脚本里不另写镜像名。
- **脚本按编号执行，每个都能重复运行。** 中途失败，修好后从当前编号重跑。编号用两位数、间隔 10：
  十位表示阶段（0 检查、1 镜像、2 密钥、3 安装、4 验证、9 运维），以后要在两步之间插一步，用 `15-` 这样的
  空号即可，不用给后面的脚本改名。
- **换客户只改 `values-site.yaml` 和 `certs/`。** 其余文件对所有客户都一样，这就是它可复用的原因。

### 出发前自检

| 检查 | 怎么做 | 通过标准 |
|---|---|---|
| 镜像清单完整 | 把 chart 渲染出来，抽出所有镜像，和 `images.txt` 对账 | 差集为空 |
| 镜像架构正确 | `skopeo inspect docker-archive:images/litellm-1.106.3.tar` 看 `Architecture` | 与客户节点一致 |
| 校验和 | `sha256sum -c SHA256SUMS` | 全部 OK |
| chart 能渲染 | `helm template` 加两份 values | 无报错，镜像地址是客户内网仓库 |
| 全流程演练 | 在一个不能访问互联网的测试集群上，从 `00` 跑到 `40` | 冒烟测试通过 |
| 工具可用 | 在要带去现场的那台电脑上运行 `tools/` 里的每个二进制 | 版本号正常输出 |

镜像清单对账：

```bash
helm template litellm charts/litellm-0.1.0.tgz \
  -f values/values-base.yaml -f values/values-site.yaml \
  | grep -E '^\s*image:' | awk '{print $2}' | tr -d '"' | sort -u > /tmp/rendered.txt
awk '{print $1}' images.txt | sort -u > /tmp/listed.txt
comm -23 /tmp/rendered.txt /tmp/listed.txt   # 必须没有输出
```

LiteLLM 的 chart 里，迁移 Job 和 Deployment 用同一个镜像，所以清单里只有一项。其他应用常见的
init 容器、sidecar、hook Job 镜像，都要靠这一步抓出来。

## 方案一：内网仓库 + Helm（供应商执行部署）

镜像推进客户的内网仓库，集群节点从仓库拉镜像；供应商工程师用电脑上的 Helm 安装和升级。这是最常见的私有化部署方式。

![方案一的部署时序：校验、推镜像、创建 Secret、安装、验证](diagrams/seq.zh.svg)

**做法**（对应交付目录里的脚本）：

1. **`00-preflight.sh`**：校验 `SHA256SUMS`；`kubectl version` 确认能连集群；`skopeo login` 确认能连仓库；
   确认命名空间存在或可以创建；测一次 PostgreSQL、Redis、模型端点的连通性。
2. **`10-push-images.sh`**：用 **skopeo** 按 `images.txt` 逐个推送，推完读回仓库里的 digest 和清单比对：

   ```bash
   skopeo copy --dest-cert-dir certs/ \
     docker-archive:images/litellm-1.106.3.tar \
     docker://harbor.example.internal/litellm/litellm:1.106.3
   skopeo inspect --cert-dir certs/ \
     docker://harbor.example.internal/litellm/litellm:1.106.3 | jq -r .Digest
   ```

3. **`20-create-secrets.sh`**：创建拉取凭据 `regcred`，以及 LiteLLM 需要的应用 Secret `litellm-env`
   （`DATABASE_URL`、`LITELLM_MASTER_KEY`、`LITELLM_SALT_KEY`、`REDIS_PASSWORD`）。密码现场输入，不落盘。
4. **`30-install.sh`**：

   ```bash
   helm upgrade --install litellm charts/litellm-0.1.0.tgz -n litellm \
     -f values/values-base.yaml -f values/values-site.yaml \
     --set existingSecret=litellm-env --set 'imagePullSecrets[0].name=regcred' \
     --wait --timeout 15m
   ```

   LiteLLM 的数据库迁移是一个 **Helm hook** Job（`pre-install` / `pre-upgrade`），在 Deployment 之前运行。
   迁移失败，安装会停在这一步，不会出现新版本 Pod 跑在旧表结构上的情况。
5. **`40-verify.sh`**：从客户网络内部调用 `/health/readiness` 和一次 `/v1/chat/completions`，
   确认 LiteLLM 连上了数据库、Redis 和模型端点。

LiteLLM 部署工程里有几处做法，直接用在这些脚本里：

| 做法 | 出处 | 为什么 |
|---|---|---|
| 推送后读回 manifest 核对 digest | `push-image.sh` | `docker push … \| tail` 会吞掉失败的退出码，推失败看起来像成功 |
| 渲染好的 values、chart、冒烟脚本放在一个目录里执行 | `remote-deploy.sh bundle` | 执行的机器上不需要源码和额外凭据 |
| 密钥经内存目录（`/dev/shm`）传递，命令结束即删 | `remote-deploy.sh` | 执行机器可能多人共用，比如 bastion，不应留下凭据 |
| 安装后在内网跑冒烟测试 | `remote-deploy.sh verify` | "helm 返回成功"不等于"服务能用" |

| 优点 | 缺点 |
|---|---|
| 节点扩容、替换都不影响，集群自己去仓库拉 | 需要客户有仓库，并给推送和拉取账号 |
| 只要 K8s 命名空间和仓库账号，不需要节点登录 | 要维护拉取凭据，账号过期 Pod 就拉不到 |
| Helm 有版本记录，升级、回滚各一条命令 | 自签证书要在电脑和节点两侧都处理好 |
| 全部脚本化，换客户只改 `values-site.yaml` | |

**适用**：客户有 K8s 集群和内网仓库的绝大多数场景。

客户内网**没有**仓库、又要长期运行时，可以把仓库一起带进去：

- **Zarf**：把镜像、chart 打成一个包，`zarf init` 在集群里起一个内置仓库，部署时自动改写镜像地址。
  2026 年 11 月在 OpenSSF 下发布了 1.0。
- **Hauler**（Rancher Government）：把镜像、chart 收进一个本地 store，现场 `hauler store serve`
  起一个临时仓库。只负责搬运，部署仍用 Helm。

## 方案二：内网 GitOps（供应商提交，集群自动同步）

客户内网有 git 服务（Gitea / GitLab）和 **Argo CD**，由供应商搭建维护，或者客户平台团队已经在用。
镜像照样推进内网仓库，但不再由工程师执行 `helm upgrade`：把 chart 和各环境的 values 提交到内网 git，
Argo CD 发现变化后自动同步，并持续检查集群和 git 是否一致。

![方案二：客户内网里的 GitOps](diagrams/gitops.zh.svg)

以 LiteLLM 为例：客户有开发、测试、生产三套网关，每套一个 values 文件。升级 LiteLLM 就是推新镜像、
改 values 里的 tag、提交；Argo CD 按环境依次同步。有人在集群里手改了配置，会被发现并告警。

| 优点 | 缺点 |
|---|---|
| 多环境保持一致最省力 | 内网要多维护 git 和 Argo CD |
| 每次变更都是一次提交，审计和回滚看提交记录 | 谁来维护这套 GitOps 要提前约定，否则半年后没人会用 |
| 手改集群配置会被发现 | 首次搭建成本高，单一环境不划算 |

**适用**：同一客户环境多、升级频繁，并且客户愿意让供应商在内网维护 GitOps，或者客户平台团队已经在用。

## 方案三：交付到客户 CI/CD（客户组织发布）

客户内网已有统一的发布平台（Jenkins、GitLab CI、KubeSphere DevOps，或私有云自带的 DevOps 平台），
并且规定所有应用都必须经平台发布。这时**供应商不执行部署**：供应商把交付件送到客户的制品入口，
后面的扫描入库、审批、变更窗口、先测试后生产、真正执行部署，都由客户的流水线和流程完成。

![方案三：供应商交付到客户制品入口，客户流水线组织发布](diagrams/cicd.zh.svg)

**流程：**

1. **供应商提交交付件**：把交付目录上传到客户指定的制品入口（制品库的上传通道，或按客户流程由介质导入）。
2. **客户扫描入库**：客户安全团队扫描镜像漏洞、核对 SBOM 和校验和，通过后镜像进入内网仓库，chart 进入制品库。
3. **接入流水线（只在首次）**：客户平台团队用供应商提供的流水线模板和参数说明，建好 LiteLLM 的发布流水线。
   环境参数（仓库地址、数据库连接、模型端点）和密钥由客户在平台里配置，不出现在交付件里。
4. **客户组织发布**：按客户的变更流程提单、审批，在变更窗口内先发测试环境，验证通过再发生产。
   流水线执行的就是 `helm upgrade --install`，或者平台自己的部署任务。
5. **验证和回滚**：客户运行供应商提供的 `40-verify.sh`；失败按发布说明里的回滚步骤执行 `helm rollback`。
   供应商在变更窗口内远程或驻场支持，但不直接操作。

**交付件**和方案一用的是同一个交付目录，区别在于：

| 文件 | 方案三里的用途 |
|---|---|
| `images/`、`charts/`、`images.txt`、`SHA256SUMS` | 客户扫描入库的对象 |
| `values/values-base.yaml` | 通用默认值，客户在平台里叠加自己的环境参数 |
| `pipeline/`（新增） | 流水线模板（如 `Jenkinsfile`、`.gitlab-ci.yml`）和参数说明，供客户首次接入 |
| `RELEASE-NOTES.md`（新增） | 本版本改了什么、升级注意事项（如数据库迁移）、回滚步骤、预计耗时 |
| `scripts/40-verify.sh`、`90-rollback.sh` | 交给客户执行 |
| `scripts/10-push-images.sh`、`30-install.sh` | 不使用，由客户的入库流程和流水线代替 |

**分工：**

| 事项 | 供应商 | 客户 |
|---|---|---|
| 构建镜像和 chart，打交付目录 | 负责 | — |
| 漏洞扫描、SBOM 核对、入库 | 提供 SBOM 和校验和 | 负责 |
| 流水线模板 | 提供，首次协助接入 | 负责落地和维护 |
| 环境参数和密钥 | 提供参数说明 | 负责配置 |
| 变更审批、发布窗口、执行发布 | 提供发布说明，窗口内支持 | 负责 |
| 发布后验证 | 提供验证脚本 | 负责执行 |
| 回滚决策 | 给出建议 | 负责决定和执行 |

| 优点 | 缺点 |
|---|---|
| 符合客户的变更管理和审计要求，客户对生产有完全控制权 | 发布节奏由客户决定，紧急修复也要走流程 |
| 供应商不需要持有生产环境权限，安全审查好过 | 出问题时排查依赖客户配合，供应商看不到现场 |
| 日常升级可以交给客户，供应商不用每次驻场 | 每个客户的平台不同，流水线模板要适配 |
| | 有的平台只支持纯 YAML，不支持 Helm，要先 `helm template` 渲染好再交付 |

**适用**：大型国企、金融、运营商等有统一发布平台和变更流程、不允许供应商直接操作生产环境的客户。

## 方案二和方案三的区别

两者都"不用工程师敲 `helm upgrade`"，所以容易混。区别在于它们回答的是两个不同的问题：
方案二回答**用什么机制部署**，方案三回答**由谁组织发布**。

| | 方案二 内网 GitOps | 方案三 客户 CI/CD |
|---|---|---|
| 发布由谁发起 | 供应商提交 git（或客户提交，看约定） | 客户按变更流程发起 |
| 部署机制 | Argo CD 在集群里**持续拉取**，自动把集群对齐到 git | 流水线**一次性推送**，执行完就结束 |
| 有人手改集群 | 会被发现并自动纠正或告警 | 流水线不管，直到下次发布才被覆盖 |
| 这套工具归谁 | 通常供应商搭建和维护 | 客户平台团队所有 |
| 供应商需要的权限 | 内网 git 的提交权限 | 只需要制品入口的上传权限 |
| 审批和发布窗口 | 靠 git 的合并审批，粒度较粗 | 嵌在客户的变更流程里 |
| 典型客户 | 环境多、升级频繁、愿意让供应商管运维 | 有统一发布平台、要求供应商不碰生产 |

两者也可以叠加：客户的发布平台底层就是 Argo CD，流水线只负责往 git 里提交新版本。这时部署机制是 GitOps，
但发布权仍在客户手里，按方案三的分工来做。

## 三种方案对比

| | 方案一 内网仓库 + Helm | 方案二 内网 GitOps | 方案三 客户 CI/CD |
|---|---|---|---|
| 谁执行部署 | 供应商工程师 | Argo CD 自动同步 | 客户流水线 |
| 客户需要提供 | 仓库账号 + 命名空间权限 | 仓库 + git + Argo CD | 客户的发布平台和流程 |
| 首次部署工作量 | 中 | 高 | 中，取决于客户平台 |
| 每次升级工作量 | 低（一条命令） | 最低（一次提交） | 供应商低，客户走流程 |
| 回滚 | `helm rollback` | 回退提交 | 客户按发布说明执行 |
| 多环境一致性 | 中 | 好 | 看客户平台 |
| 供应商对生产的权限 | 需要 | 需要 git 提交权限 | 不需要 |
| 典型场景 | 绝大多数私有化部署 | 多环境、频繁升级 | 统一发布平台、强变更管理 |

## 推荐

**默认用方案一：内网仓库 + Helm，配合上面的交付目录。** 理由：

- 对客户要求适中：一个仓库账号和一个命名空间的权限，有 K8s 的客户基本都能给。
- 全部步骤脚本化，现场可控，出问题供应商能直接排查。
- 能平滑演进：把 `helm upgrade` 换成 Argo CD 就是方案二；交付目录加上 `pipeline/` 和 `RELEASE-NOTES.md`
  就是方案三的交付件。

其他方案在条件明确时选：环境多、升级频繁、客户愿意让供应商管运维，用方案二；客户规定必须走他们的
发布平台、供应商不能碰生产，用方案三。客户内网没有镜像仓库时，先请客户开一个 Harbor，
或者用 Zarf / Hauler 把仓库一起带进去，再按下图选。

![选型：按客户已有的条件选方案](diagrams/decision.zh.svg)

一条经验：**按客户已经有什么选，不按你想用什么选。** 在只有一套环境、没有平台团队的客户那里推 Argo CD，
交付完你就成了它唯一的运维。

### 部署工具：为什么是 Helm

三种方案里，"描述和安装应用"这一步几乎都用 **Helm**：LiteLLM 的 Deployment、Service、Ingress、
ConfigMap、迁移 Job 等十几个对象打成一个 chart；每个客户一份 `values-site.yaml`；自带版本记录和回滚；
Argo CD 和大多数客户平台也都直接支持 chart。

Helm 只管安装，不管镜像怎么进仓库、集群有没有权限拉、物料有没有被篡改。这几件事由交付目录里的
`images.txt`、`10-push-images.sh`、`20-create-secrets.sh` 和 `SHA256SUMS` 负责。

## 怎么衡量做得好不好

| 指标 | 怎么量 | 合格线（参考） |
|---|---|---|
| 物料完整性 | chart 渲染出的镜像和 `images.txt` 对账 | 差集 = 0，每次打包都跑 |
| 镜像一致性 | 推进仓库后读回 digest，与 `images.txt` 比对 | 100% 一致 |
| 现场耗时 | 从电脑接入客户网络到冒烟测试通过 | ≤ 1 小时 |
| 现场手工操作 | 编号脚本之外需要人敲的命令数 | 0；有就收进脚本 |
| 升级与回滚耗时 | 从开始到冒烟测试通过；回滚同理 | 回滚 ≤ 升级 |
| 可复用程度 | 换一个客户需要改的文件 | 只有 `values-site.yaml` 和 `certs/` |

## 常见故障

按症状排列，现场是按症状查的。

| 症状 | 常见原因 | 预防 |
|---|---|---|
| 部分 Pod `ImagePullBackOff` | 漏了镜像：init 容器、sidecar、hook Job 的镜像没进清单 | 出发前做镜像清单对账，并在不能访问互联网的测试集群上演练 |
| 所有 Pod `ImagePullBackOff`，报 401 / `unauthorized` | 命名空间里没有拉取凭据，或账号过期 | 用不过期的机器人账号；先建 Secret 再安装 |
| `exec format error` | 镜像是 amd64，节点是 arm64（信创环境常见：鲲鹏、飞腾） | 事前确认节点架构，准备对应架构的镜像 |
| `x509: certificate signed by unknown authority` | 仓库用自签证书，电脑或节点不信任 | 事前拿到 CA；节点侧由客户加入 containerd 的信任配置 |
| 迁移 Job 失败，安装超时 | 数据库地址或密码错误，或网络策略不允许访问数据库 | `00-preflight.sh` 先测数据库和 Redis 的连通性 |
| LiteLLM 启动正常但调用报错 | 模型端点地址错误或不可达 | 冒烟测试必须包含一次真实的模型调用 |
| 文件拷进去后校验失败 | 介质损坏、杀毒软件删除了二进制 | 附 `SHA256SUMS`；事前问清客户对介质和文件类型的要求 |

## 名词表

| 名词 | 解释 |
|---|---|
| **离线环境 / 隔离网络（air-gap）** | 和互联网物理或逻辑上断开的网络。 |
| **单向传输设备** | 物理上只允许数据从一侧流到另一侧的隔离设备，比如只能从办公网传进生产网，反方向传不出来。行业里也叫"光闸"或"数据二极管"，常见于政务、电力、军工网络。 |
| **bastion（跳板机、堡垒机）** | 客户内网里专门用来登录和操作集群的机器，所有操作留审计记录。有的客户要求部署必须在它上面执行。 |
| **容器镜像（image）** | 应用和运行环境打成的只读包，按"仓库地址/名字:tag"命名，如 `harbor.example.internal/litellm/litellm:1.106.3`。 |
| **镜像仓库（registry）** | 存放和分发镜像的服务，节点启动 Pod 时从这里拉镜像。 |
| **Harbor** | 最常见的自建镜像仓库，带权限、漏洞扫描、机器人账号、tag 不可变等功能。 |
| **SWR** | 华为云的容器镜像服务，CCE 集群常用。 |
| **机器人账号** | 仓库里专给程序用的账号，可以只授予推送或只授予拉取权限，不随员工离职失效。 |
| **imagePullSecret** | 存放仓库登录凭据的 K8s Secret，Pod 拉镜像时引用它，按命名空间生效。 |
| **tag 与 digest** | tag 是人起的名字，可以被改指向；digest 是内容的 sha256，内容变了它就变。 |
| **docker-archive** | `docker save` 生成的 tar 格式，`skopeo` 可以直接读取并推进仓库。 |
| **containerd** | K8s 节点上实际运行容器的组件；节点信任哪些仓库证书在它的配置里。 |
| **skopeo** | 不需要 Docker 守护进程就能复制、检查镜像的工具，适合在工程师电脑上推送 tar 包。 |
| **Helm / chart** | K8s 的包管理器；chart 是模板加默认参数，`helm upgrade --install` 安装或升级，`helm rollback` 回滚。 |
| **values 文件** | chart 的参数文件。本文分成通用的 `values-base.yaml` 和每个客户一份的 `values-site.yaml`。 |
| **Helm hook** | chart 里在安装、升级前后自动运行的任务，LiteLLM 的数据库迁移 Job 就是一个 hook。 |
| **交付目录** | 一次部署需要的全部物料：镜像、chart、values、工具、脚本、校验和、说明。 |
| **GitOps** | 把"集群应该是什么样"写在 git 里，由集群内的工具持续同步到这个状态。 |
| **Argo CD** | 主流的 GitOps 工具，可以直接部署 Helm chart。 |
| **SBOM** | 软件物料清单：镜像里有哪些组件和版本，客户安全团队用它查漏洞。 |
| **镜像签名** | 用私钥给镜像 digest 签名，现场用公钥验证来源和完整性，常用工具 cosign。 |
| **校验和（checksum）** | 文件的 sha256。`sha256sum -c` 不通过，就不要往下做。 |
| **制品入口** | 客户接收外部交付件的通道，通常带安全扫描和审批，通过后才进入内网仓库和制品库。 |
| **变更窗口** | 客户允许对生产环境做变更的时间段，发布和回滚都要在窗口内完成。 |
| **Zarf / Hauler** | 两个开源的离线交付工具。Zarf 打包、带仓库、部署一起做；Hauler 只负责收集和搬运。 |
| **信创** | 国产化软硬件替代，常见 arm64 CPU（鲲鹏、飞腾）和麒麟、统信操作系统，部署时要用对应架构的镜像。 |

## 参考

- 文中的图用 [Archify](https://github.com/tt-a1i/archify) 生成，源文件是 [`diagrams/`](diagrams/) 下的 `*.json`；
  改图时改 JSON，再用 `archify finalize` 和 `export-svg` 重新导出 SVG。
- [LiteLLM 内网高可用网关的部署工程](https://github.com/damokuye-ethanhuang/huaweicloud-ha-litellm-deploy)
- [Helm：Chart Hooks](https://helm.sh/docs/topics/charts_hooks/)
- [Zarf 1.0 发布（Cloud Native Now）](https://cloudnativenow.com/uncategorized/openssf-releases-zarf-1-0-for-air-gapped-kubernetes-software-delivery/)
- [Hauler（Rancher Government）](https://ranchergovernment.com/blog/simplifying-the-airgap-experience-with-rancher-government-hauler)
