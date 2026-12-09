# 离线环境的容器化应用部署：方案、优劣与推荐

[English](README.md) · **简体中文**

客户网络不能访问互联网时，容器化应用有四种常见的部署方案：节点直接导入、内网仓库加跳板机、内网 GitOps、
接入客户自己的 CI/CD。这篇逐个讲清楚怎么做、优劣在哪，最后给出推荐和选型方法。

默认环境是 **CCE / 标准 K8s**（客户私有云里的托管集群或自建集群），例子取自
[LiteLLM 内网高可用网关](../litellm-ha/README.zh-CN.md)的部署工程；只有几台裸机的现场用 **K3s**，
差异在[兼容 K3s](#兼容-k3s)一节。专业词第一次出现时加粗，解释见[名词表](#名词表)。
具体安装命令见[现场交付手册](../../10-playbooks/field-delivery.zh-CN.md)和[部署总览](../README.zh-CN.md)。

## 离线部署要解决的三件事

不管选哪种方案，都要回答同样三个问题：

1. **怎么过去**：镜像、chart、二进制怎么跨过**网闸**进入客户网络。
2. **放在哪**：进来以后存在客户内网的**镜像仓库**（SWR / Harbor），还是直接导进每台节点。
3. **怎么装、怎么升级**：谁来执行安装，用什么工具，怎么回滚。

```mermaid
flowchart LR
  subgraph A["① 构建侧（有网）"]
    direction TB
    SRC["代码仓库"] --> CI["CI 流水线<br/>构建 · 扫描 · SBOM · 签名"]
    CI --> REG1[("公司镜像仓库<br/>镜像 + chart")]
    REG1 --> PKG["离线包<br/>镜像 tar + chart + values<br/>+ 冒烟脚本 + 校验和"]
  end
  subgraph B["② 跨越隔离（人工 / 单向）"]
    direction TB
    MEDIA["U 盘 / 移动硬盘<br/>摆渡机 / 光闸"]
    SCAN["客户安全检查<br/>杀毒 · 校验 · 审批"]
    MEDIA --> SCAN
  end
  subgraph C["③ 客户侧（无外网）"]
    direction TB
    BAST["跳板机<br/>kubectl · helm · skopeo"]
    REG2[("内网镜像仓库<br/>SWR / Harbor")]
    K8S["CCE / K8s 集群<br/>（小规模：K3s）"]
    BAST -->|"推镜像"| REG2
    BAST -->|"安装 / 升级"| K8S
    K8S -. "拉镜像（imagePullSecret）" .-> REG2
  end
  PKG --> MEDIA
  SCAN --> BAST
```

两条贯穿所有方案的结论：

- **外网的流水线推不进客户内网。** 构建侧的 CI 止于"产出一个可信的离线包"；包过网闸以后，由内网的人或工具执行，
  集群从内网仓库"拉"镜像。
- **最容易卡住的是②，不是③。** 包太大传不过去、杀毒软件删掉二进制、审批走三天，都比装应用本身更耗时间。
  介质、文件大小上限、审批流程要在出发前问清楚。

下面四种方案的区别，主要在③：镜像放在哪、谁来执行。

## 方案一：节点直接导入

把镜像 `docker save` 成 tar，带到现场在**每个节点**上 `docker load`（K3s 用 `k3s ctr images import`），
再用 Helm 或 `kubectl apply` 部署。没有镜像仓库，镜像只存在节点本地，chart 里 `pullPolicy: IfNotPresent`，
镜像地址不带仓库前缀。

本仓库的 [`build-offline-package.sh`](../../scripts/build-offline-package.sh) 就是这种方案。

| 优点 | 缺点 |
|---|---|
| 最简单，不需要客户提供任何组件 | 每加一个节点就要再导一遍 |
| 包的内容一目了然，排查直观 | Pod 被调度到漏导的节点上就 `ImagePullBackOff` |
| 适合首次 POC，当天就能跑起来 | 节点会自动伸缩或被替换的集群（如 CCE）不成立 |
| | 升级靠人工逐台操作，容易漏 |

**适用**：单机或两三台固定节点、一年升级几次，基本就是 K3s 现场。K3s 开启
**Embedded Registry Mirror** 后，导进一个节点，其他节点可以点对点拉取，能缓解"逐台导入"的问题。

## 方案二：内网仓库 + 跳板机

客户内网有一个镜像仓库（同一私有云里的 **SWR**，或客户的 **Harbor**），还有一台**跳板机**。
离线包先拷到跳板机，镜像推进内网仓库，再从跳板机执行 `helm upgrade --install`，集群节点从内网仓库拉镜像。

```mermaid
sequenceDiagram
  autonumber
  participant E as 交付工程师
  participant J as 跳板机（客户内网）
  participant R as 内网仓库（SWR / Harbor）
  participant K as CCE / K8s 集群
  E->>J: 拷入离线包，sha256sum -c 校验
  J->>R: 镜像 tar 推进仓库，并核对 digest 一致
  J->>J: 对账：chart 渲染出的镜像清单 ⊆ 仓库里已有的镜像
  J->>K: 建命名空间和拉取凭据（imagePullSecret）
  J->>K: helm upgrade --install -f values-cce.yaml
  K->>R: 各节点按需拉镜像
  J->>K: 冒烟测试：从客户网络内部调用业务接口
```

LiteLLM 工程已经把这套流程脚本化了，几处做法值得照搬：

| 步骤 | LiteLLM 工程的做法 | 为什么 |
|---|---|---|
| 镜像进仓库 | `push-image.sh`：推之前检查网络、鉴权、磁盘；推完读回目标仓库的 manifest，核对 digest | `docker push … \| tail` 会吞掉失败的退出码，推失败看起来像成功 |
| 打包 | `remote-deploy.sh bundle`：渲染好的 values + chart + 冒烟脚本打成一个目录 | 跳板机上不需要 Terraform、云凭据和仓库源码 |
| 执行 | `remote-deploy.sh deploy-app`：在跳板机上 `helm upgrade --install` | 集群 API 没有公网端点，只有跳板机能连 |
| 密钥 | 每次命令经 SSH 流进跳板机的内存目录（`/dev/shm`），命令结束即删 | 跳板机多人共用，不该留下集群管理员凭据 |
| 验证 | `remote-deploy.sh verify`：在跳板机上跑冒烟测试 | "helm 返回成功"不等于"服务能用" |

云上和离线现场只差第 2 步的镜像来源：云上跳板机可以从公网镜像站拉了再推进 SWR（`mirror-image.sh`）；
离线时镜像以 tar 随包带进来，用 `docker load` + `docker push` 或 `skopeo copy docker-archive:… docker://…`
推进仓库。之后的步骤完全一样，所以在云上也按"跳板机 + 离线包"来做，离线时脚本几乎不用改。

| 优点 | 缺点 |
|---|---|
| 节点增减、替换都不影响，集群自己去仓库拉 | 需要客户有仓库，或者愿意让你部署一个 |
| 一次推送，所有节点可用 | 要维护镜像地址改写和拉取凭据（凭据会过期） |
| Helm 有版本记录，升级和回滚是一条命令 | 仓库本身要运维：证书、磁盘、备份 |
| 流程可以完全脚本化，交付质量不依赖个人 | 跳板机上要准备好 `kubectl`、`helm` 等工具 |

**适用**：客户给的是 K8s 集群、节点多或会变化。CCE 环境下基本是唯一合理的选择，也是做私有化交付的厂商最常见的做法。

如果客户内网**没有**仓库，有两个现成工具可以把仓库一起带进去：

- **Zarf**：把镜像、chart 打成一个包，`zarf init` 在集群里起一个内置仓库，部署时自动改写镜像地址。
  2026 年 11 月在 OpenSSF 下发布了 1.0。
- **Hauler**（Rancher Government）：把镜像、chart、文件收进一个本地 store，现场 `hauler store serve`
  起一个临时仓库。只负责搬运，部署仍用 Helm。

## 方案三：内网 GitOps

客户内网有 git 服务（Gitea / GitLab）和 **Argo CD** 或 Flux。交付时，镜像推进内网仓库，chart 和各环境的
values 提交到内网 git；Argo CD 发现 git 里的期望状态变了，自动把集群拉齐，并持续检测漂移。

```mermaid
flowchart LR
  PKG["离线包<br/>（已过网闸）"] --> R[("内网仓库<br/>SWR / Harbor")]
  PKG --> G[("内网 Git<br/>chart + 每个环境的 values")]
  G -->|"监听变更"| ARGO["Argo CD"]
  ARGO -->|"渲染 Helm 并应用"| K8S["CCE / K8s 集群"]
  K8S -. 拉镜像 .-> R
  ARGO -->|"漂移检测：集群和 git 不一致就告警"| OPS["客户运维"]
```

它是在方案二之上加了一层：仓库还是那个仓库，Argo CD 内部通常也还是用 Helm 渲染，替代的是"人去跳板机上敲命令"。

| 优点 | 缺点 |
|---|---|
| 多个环境（开发、测试、生产、多地市）保持一致最省力 | 内网要多维护 git 和 Argo CD 两套组件 |
| 所有变更都在 git 里，审计和回滚就是看提交记录 | 需要客户有平台团队接手，否则半年后没人会用 |
| 有人在集群里手改配置，会被发现并告警 | 首次搭建成本高，单一环境不划算 |

**适用**：同一客户环境多、升级频繁、客户有平台团队，并且已经在用或愿意用 GitOps。

## 方案四：接入客户的 CI/CD

客户内网**本来就有** CI/CD（Jenkins、KubeSphere DevOps、私有云自带的 DevOps 平台），要求所有应用都走他们的流水线。
这时交付物是：镜像（推进客户仓库）+ chart + 一份流水线配置或部署说明，由客户的流水线执行部署。

| 优点 | 缺点 |
|---|---|
| 符合客户的变更管理和审计要求 | 部署由客户执行，出问题时排查要依赖客户配合 |
| 交付后的日常升级可以交给客户 | 每个客户的平台不一样，适配工作量不固定 |
| 你不需要长期持有客户环境的权限 | 流水线能力参差不齐，有的只支持 YAML 不支持 Helm |

**适用**：大型国企、金融客户等有统一 DevOps 平台和变更管理流程的场景。本质上是方案二或方案三，只是执行人换成了客户。

## 四种方案对比

| | 方案一 节点导入 | 方案二 内网仓库 + 跳板机 | 方案三 内网 GitOps | 方案四 接入客户 CI/CD |
|---|---|---|---|---|
| 客户需要提供 | 几台机器 | 仓库 + 跳板机 + 集群 | 仓库 + git + Argo CD + 集群 | 客户的整套平台 |
| 首次交付工作量 | 低 | 中 | 高 | 中，取决于客户平台 |
| 每次升级工作量 | 高（逐台） | 低（一条命令） | 最低（提交 git） | 低（客户执行） |
| 节点增减 / 替换 | 不支持 | 支持 | 支持 | 支持 |
| 回滚 | 手工 | `helm rollback` | 回退 git 提交 | 看客户平台 |
| 多环境一致性 | 差 | 中 | 好 | 看客户平台 |
| 对客户团队的要求 | 无 | 会基本运维 | 要有平台团队 | 要有平台团队 |
| 典型场景 | POC、K3s 单机 / 小集群 | CCE / K8s 私有化交付 | 多环境、频繁升级 | 大型企业统一平台 |

## 推荐

**默认推荐方案二：内网仓库 + 跳板机 + Helm。** 理由：

- 它对客户的要求最适中：只要一个仓库和一台跳板机，大部分有 K8s 的客户都已经有了。
- 它在云上和离线现场是同一套流程，只换镜像来源，脚本可以复用。
- 往下兼容方案一（K3s 现场可以先不用仓库），往上可以平滑升级到方案三（把 `helm upgrade` 换成 Argo CD），
  也能直接作为方案四的交付物（镜像 + chart）。

其他方案只在条件明确时选：只有两三台机器做 POC，用方案一；客户有平台团队且环境多，用方案三；客户规定必须走他们的平台，用方案四。

```mermaid
flowchart TD
  Q0{"客户给的是 K8s 集群<br/>（CCE / 自建），还是几台裸机？"}
  Q0 -->|"几台裸机，≤ 3 台"| Q2{"一年升级 ≤ 4 次？"}
  Q2 -->|是| T1["方案一：装 K3s + 节点导入<br/>开启内置镜像共享"]
  Q2 -->|否| T2a["方案二：K3s + 随包带仓库<br/>（registry / Hauler / Zarf）"]
  Q0 -->|K8s 集群| Q4{"客户规定必须走<br/>自己的 CI/CD 平台？"}
  Q4 -->|是| T4["方案四：交付镜像 + chart，<br/>接入客户流水线"]
  Q4 -->|否| Q1{"内网有镜像仓库吗？<br/>（SWR / Harbor）"}
  Q1 -->|没有| T2c["方案二：让客户开仓库，<br/>或用 Zarf 在集群里起一个"]
  Q1 -->|有| Q3{"环境多、升级频繁，<br/>且客户有平台团队？"}
  Q3 -->|否| T2b["方案二（推荐）：<br/>跳板机 + 离线包 + Helm"]
  Q3 -->|是| T3["方案三：内网 GitOps"]
```

一条经验：**按客户已经有什么选，不按你想用什么选。** 在只有两台服务器的客户那里推 Argo CD，交付完你就成了它唯一的运维。

### 部署工具：Helm 还是别的

四种方案里，"描述和安装应用"这一步几乎都用 **Helm**：它把一个应用的十几个 K8s 对象打成一个 chart，
每个客户、每种平台一份 `values.yaml`，自带版本记录和回滚，Argo CD 和大多数客户平台也都直接支持。
Kustomize 和纯 YAML 也有人用，但给第三方交付时缺少参数化和版本记录。

要注意 Helm 只管安装，不管镜像怎么进内网、集群有没有权限拉、包有没有被篡改。chart 里写着
`repository: ghcr.io/berriai/litellm` 和 `imagePullSecrets: swr-cred`，交付时要把地址换成内网仓库，
并提前在命名空间里建好凭据，否则 Helm 显示成功，Pod 却一直拉不到镜像。

## 兼容 K3s

客户只给几台裸机时，自己装 K3s 最省事（离线安装见[部署总览](../README.zh-CN.md#k3s-离线)）。
目标是**一份 chart、两份 values**：`values-cce.yaml` 和 `values-k3s.yaml`，模板不分叉。

| 关注点 | CCE / 标准 K8s | K3s | chart 里怎么兼容 |
|---|---|---|---|
| 镜像来源 | SWR / Harbor，带 `imagePullSecrets` | 节点本地导入（方案一），或随包带仓库（方案二） | `image.repository` 和 `imagePullSecrets` 做成参数，K3s 那份可以留空 |
| 镜像地址改写 | values 里直接写内网仓库地址 | 也可以在 `/etc/rancher/k3s/registries.yaml` 里把公网地址 mirror 到内网仓库 | 两种都支持，K3s 优先用 `registries.yaml`，chart 少改一处 |
| 多节点共享镜像 | 仓库负责 | 开 **Embedded Registry Mirror**（`--embedded-registry`），节点间点对点拉 | 无需改 chart |
| 入口 | ELB + CCE Ingress 注解（`kubernetes.io/elb.*`）或 Envoy Gateway | 自带 Traefik Ingress，`LoadBalancer` 由 ServiceLB 用节点 IP 实现 | `ingress.className` 和 `annotations` 做成参数 |
| 存储 | 云硬盘 StorageClass | `local-path`（数据跟着节点走，节点坏了数据就没了） | `storageClass` 做成参数；K3s 上的数据库要单独考虑备份 |
| 数据库、缓存 | 托管 RDS、Redis | 通常跑在集群里（StatefulSet） | "外部连接串"和"集群内自带"用开关切换 |
| 节点伸缩 | 自动增减、会被替换 | 基本固定 | 这一点决定了 CCE 上不能用方案一 |
| 执行位置 | 跳板机 | 往往就是 master 节点 | 离线包结构一样，只是执行的机器不同 |

两个常见的坑：

- **K3s 用的是 containerd，不是 Docker。** 在节点上 `docker load` 的镜像 K3s 看不到；要用 `k3s ctr images import`，
  或者把 tar 放进 `/var/lib/rancher/k3s/agent/images/` 让 K3s 启动时自动导入。
- **`registries.yaml` 改了要重启 K3s 才生效**，而且每个节点都要改。

## 怎么衡量做得好不好

| 指标 | 怎么量 | 合格线（参考） |
|---|---|---|
| 包的完整性 | chart 渲染出的镜像清单和包里的镜像清单对账 | 差集 = 0，每次打包都跑 |
| 镜像一致性 | 推进内网仓库后读回 manifest，digest 与构建侧一致 | 100% 一致 |
| 现场安装耗时 | 从拷入包到冒烟测试通过 | 单集群 ≤ 1 小时 |
| 手工步骤数 | 手册里需要人敲的命令条数 | 超过 20 条就该写安装脚本 |
| 包体积 | `du -sh` | 能放进客户允许的介质 |
| 升级与回滚耗时 | 从开始到新版本冒烟通过；回滚同理 | 回滚 ≤ 升级耗时 |
| 可追溯 | 现场每个镜像都能对回 digest、SBOM、签名 | 100% 用 digest 或不可变 tag |

镜像清单对账可以这样起步：

```bash
helm template app ./chart -f values-cce.yaml \
  | grep -E '^\s*image:' | awk '{print $2}' | tr -d '"' | sort -u > want.txt
# packed.txt 是打包脚本实际 docker save 的镜像列表；差集必须为空
comm -23 want.txt packed.txt
```

## 常见故障

按症状排列，现场是按症状查的。

| 症状 | 常见原因 | 预防 |
|---|---|---|
| 部分 Pod `ImagePullBackOff` | 漏了镜像：init 容器、Helm hook 的 Job、Operator 运行时才拉的镜像，`helm template` 看不到 | 打包前在有网环境完整装一遍，用 `kubectl get pods -A -o jsonpath` 抽出**实际运行**的镜像 |
| 所有 Pod `ImagePullBackOff`，报 401 / `unauthorized` | 命名空间里没有拉取凭据，或凭据过期（SWR 的临时登录指令只有 24 小时） | 用长期凭据或仓库的机器人账号；安装脚本先建 Secret 再装 chart |
| 同一个 tag 现场和测试表现不一样 | 用了可变 tag（`latest`，或重新推过的同名 tag） | 镜像用 digest 固定；仓库开 tag 不可变 |
| `exec format error` | 镜像是 amd64，客户机器是 arm64（信创环境常见：鲲鹏、飞腾） | 构建多架构镜像，按客户架构打包 |
| `x509: certificate signed by unknown authority` | 内网 Harbor 用自签证书，节点不信任 | 包里带 CA，安装第一步分发到每个节点的 containerd 配置 |
| 升级后 CRD 字段不生效 | Helm 只在首次安装时创建 `crds/` 目录下的 CRD，升级不更新 | CRD 单独管理，升级前单独 `kubectl apply` |
| 包传过去校验失败或文件被删 | 介质损坏、杀毒软件误删二进制、光闸对文件大小或类型有限制 | 附 sha256 校验和；提前问客户安全团队对介质和文件类型的要求 |
| 节点加入失败、证书莫名过期 | 内网没有 NTP，节点时间漂移 | 安装前检查各节点时间，指向客户内网 NTP |

## 两个工程的现状和下一步

- **本仓库**是方案一 + K3s：`build-offline-package.sh` 打出 `docker save` 的 tar，现场每个节点 `k3s ctr images import`。
- **LiteLLM 工程**是方案二 + CCE：镜像进 SWR 并核对 digest，跳板机执行离线包，密钥不落盘。

接下来要做的：

- **加镜像清单对账**：两个工程的打包脚本都加上面那段 `comm` 检查，差集非空就失败。
- **镜像改用 digest**：两个 chart 现在都是 `tag: "x.y.z"`，靠"不重推同名 tag"的纪律保证。
- **签名和 SBOM**：客户安全团队要求之前，校验和够用；要求了就上 cosign + syft。
- **两份 chart 收敛**：一份 chart，`values-cce.yaml` / `values-k3s.yaml` 两份 values。
- 不停机升级另写一篇（TOPICS 里的 L7-03）。

## 名词表

| 名词 | 解释 |
|---|---|
| **离线环境 / 隔离网络（air-gap）** | 和互联网物理或逻辑上断开的网络。严格的 air-gap 连单向传输都要审批；宽松一点的只是"没有出网"。 |
| **网闸 / 光闸 / 摆渡机** | 跨越隔离的设备或流程。网闸在两张网之间做受控的数据交换；光闸（数据二极管）只能单向传；摆渡机是两边各接一次、人工搬运文件的中转机。 |
| **跳板机 / 堡垒机（bastion）** | 客户内网里唯一允许运维人员登录的机器，所有对集群的操作都从这里发起，并留下审计记录。 |
| **容器镜像（image）** | 应用和它依赖的运行环境打成的只读包。按"仓库地址/名字:tag"命名，比如 `harbor.local/ai/app:2.1.1`。 |
| **镜像仓库（registry）** | 存放和分发镜像的服务。集群启动 Pod 时从这里拉镜像。 |
| **SWR** | 华为云的容器镜像服务（SoftWare Repository for Container），CCE 集群默认从这里拉镜像。 |
| **Harbor** | 最常见的自建镜像仓库，CNCF 毕业项目，带权限、漏洞扫描、复制、tag 不可变等企业功能。 |
| **imagePullSecret** | 存放仓库登录凭据的 K8s Secret。Pod 从需要登录的仓库拉镜像时要引用它，按命名空间生效。 |
| **tag 与 digest** | tag 是人起的名字，可以被重新指向别的内容；digest 是内容的 sha256，内容变了它就变。`app@sha256:…` 永远指向同一份内容。 |
| **OCI / OCI 制品（artifact）** | OCI 是容器镜像格式和仓库协议的开放标准。"OCI 制品"指按这个标准存进镜像仓库的任何东西：镜像、Helm chart、SBOM、签名都可以。离线时一个仓库就能存全部东西。 |
| **Helm / Helm chart** | K8s 的包管理器。chart 是模板加默认参数；`helm install/upgrade/rollback` 负责安装、升级、回滚。 |
| **values.yaml** | chart 的参数文件。每个客户、每种平台一份，只改这里，不改模板。 |
| **CCE** | 华为云容器引擎（Cloud Container Engine），托管的 K8s 服务。控制面由云厂商运维，节点在你的 VPC 里。 |
| **K3s** | 轻量的 K8s 发行版，单个二进制，官方提供离线安装包，适合边缘和几台机器的私有化。 |
| **containerd / ctr** | K8s 节点上真正运行容器的组件；`ctr` 是它的命令行。`k3s ctr images import` 就是把 tar 导进节点本地。 |
| **registries.yaml** | K3s 的仓库配置文件，可以把"公网地址"映射到"内网仓库地址"，不用改 chart。 |
| **Embedded Registry Mirror** | K3s 的内置功能（基于 Spegel），让节点之间互相分享已有的镜像，不需要单独部署仓库。 |
| **镜像同步 / 镜像搬运（image mirroring）** | 把镜像从一个仓库复制到另一个仓库，通常带地址改写。常用工具：`skopeo copy`、`oras`、Harbor 的复制规则。 |
| **离线包 / bundle** | 一次交付需要的全部东西：镜像、chart、渲染好的 values、冒烟脚本、校验和、说明。 |
| **CI/CD 流水线** | 自动化的构建、测试、发布流程。离线部署里构建侧流水线的终点是"产出离线包"。 |
| **GitOps** | 把"集群应该是什么样"写在 git 里，由集群内的工具持续把实际状态拉齐到 git 里的状态。是"拉"模式。 |
| **Argo CD / Flux** | 两个主流 GitOps 工具，都能直接部署 Helm chart。 |
| **Operator / CRD** | Operator 是在集群里运行、管理某类应用的控制器；CRD 是它定义的自定义资源类型。它们运行时会拉额外镜像，CRD 升级也要单独处理。 |
| **SBOM** | 软件物料清单：镜像里有哪些组件、哪些版本。客户安全团队用它查漏洞。常用工具：syft。 |
| **镜像签名** | 用私钥给镜像 digest 签名，现场用公钥验证"这确实是我们发的、没被改过"。常用工具：cosign。离线时要用本地密钥对，不能依赖公网的透明日志。 |
| **校验和（checksum）** | 文件的 sha256。最低成本的完整性检查：`sha256sum -c` 不过，就别往下装。 |
| **Zarf / Hauler** | 两个开源的离线交付工具。Zarf 把打包、仓库、部署一起做；Hauler 只做收集和搬运。 |
| **信创** | 国产化软硬件替代，常见 arm64 的 CPU（鲲鹏、飞腾）和麒麟、统信等操作系统。对部署的直接影响是要多架构镜像。 |

## 参考

- [K3s：Embedded Registry Mirror](https://docs.k3s.io/installation/registry-mirror)
- [Helm：Use OCI-based registries](https://helm.sh/docs/topics/registries)
- [Zarf 1.0 发布（Cloud Native Now）](https://cloudnativenow.com/uncategorized/openssf-releases-zarf-1-0-for-air-gapped-kubernetes-software-delivery/)
- [Hauler（Rancher Government）](https://ranchergovernment.com/blog/simplifying-the-airgap-experience-with-rancher-government-hauler)
- [LiteLLM 内网高可用网关的部署工程](https://github.com/damokuye-ethanhuang/huaweicloud-ha-litellm-deploy)
