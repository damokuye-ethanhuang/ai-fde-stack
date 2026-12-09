# 不能连外网时，容器化应用怎么送进客户环境

[English](README.md) · **简体中文**

客户说"我们是内网，不能连外网"，新人的第一反应通常是两个问题：Helm 是不是标准答案？还是要搭一条
流水线把应用推进去？这篇回答这两个问题：行业里一般怎么做、怎么在几种做法之间选、每种做法会在哪里出问题。

文中以 **CCE / 标准 K8s** 作为客户侧的默认环境（客户私有云里的托管 K8s，或者自建集群），以
[LiteLLM 内网高可用网关](../litellm-ha/README.zh-CN.md)那套技术栈为例子；客户只有几台机器时用
**K3s**，[单独一节](#兼容-k3s)讲两者的差异和一份 chart 怎么同时跑两边。

读者是刚开始做交付和 SA 的同学。专业词第一次出现时加粗，[文末名词表](#名词表)里有解释。
具体安装命令不在这里重复，见[现场交付手册](../../10-playbooks/field-delivery.zh-CN.md)和
[部署总览](../README.zh-CN.md)。

## 一句话结论

**Helm 是"应用怎么描述、怎么安装"的事实标准，但它不是离线交付方案。** 离线交付要回答三个问题，
Helm 只回答最后一个：

1. **东西怎么过去？** 镜像、chart、二进制，怎么跨过**网闸**进入客户网络。
2. **到了里面放在哪？** 客户内网的**镜像仓库**（CCE 环境里通常是 **SWR** 或 **Harbor**）。
3. **怎么装、怎么升级？** 这里才轮到 Helm，或者客户内网里的 **GitOps** 工具。

"起一条流水线推应用"的答案也在这三段里：**你的流水线推不进客户内网，它止于"产出一个可信的离线包"**。
包过了网闸以后，是客户内网的**跳板机**（堡垒机）或客户自己的工具去执行、集群去"拉"，不是你从外面"推"。

## 全景：三段式

```mermaid
flowchart LR
  subgraph A["① 构建侧（有网，你的环境）"]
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
    BAST -->|"helm upgrade --install"| K8S
    K8S -. "拉镜像（imagePullSecret）" .-> REG2
  end
  PKG --> MEDIA
  SCAN --> BAST
```

三段各有主人：①是你的研发和 CI，②是客户的安全和运维流程，③是交付工程师加客户运维。
新人常犯的错是只想着③（"helm install 一下就好"），结果卡在②：包太大传不过去、杀毒软件把二进制删了、
审批要走三天。

## Helm 管什么，不管什么

**Helm chart** 是一个模板目录：`values.yaml` 放可调参数，`templates/` 放 K8s 清单模板。Helm 把两者
渲染成最终清单交给集群，并记录"这是第几个版本"，方便升级和回滚。

| Helm 管 | Helm 不管 |
|---|---|
| 把一个应用要的十几个 K8s 对象打成一个包 | 镜像本身（chart 里只写镜像地址，不含镜像） |
| 参数化：每个客户、每种平台一份 values | 镜像怎么进到客户内网的仓库 |
| 版本记录、`helm upgrade`、`helm rollback` | 集群有没有权限从仓库拉（凭据、证书） |
| chart 本身可以作为 **OCI 制品**存进镜像仓库 | 包有没有被篡改（要靠签名和校验和） |

第二、三行就是离线交付的主要工作量。LiteLLM 的 chart 里写着 `repository: ghcr.io/berriai/litellm`
和 `imagePullSecrets: swr-cred`：交付时要把 repository 换成客户内网仓库的地址，还要在命名空间里
建好 `swr-cred` 这个 Secret，否则 Helm 装成功了，Pod 却一直 `ImagePullBackOff`。

所以行业里的说法是：**Helm 是打包格式的标准，不是交付流程的标准。** Kustomize、纯 YAML、Operator
都有人用，但给第三方交付、要参数化和版本记录时，Helm 是默认选项。

## 基准做法：CCE / K8s + 内网仓库 + 跳板机

这是做私有化交付的软件厂商最常见的形态，也是 LiteLLM 那个工程实际在用的形态。客户侧有三样东西：

- **一个 K8s 集群**：CCE 这类托管集群，或者客户自建的。API Server 不对外，只有内网能连。
- **一个镜像仓库**：同一私有云里的 SWR，或者客户自己的 Harbor。集群节点从这里拉镜像。
- **一台跳板机**：唯一允许人登录、装着 `kubectl` 和 `helm` 的机器。所有集群内的操作都在这里执行。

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

LiteLLM 工程里这套流程已经脚本化了，几处值得照搬：

| 步骤 | LiteLLM 工程的做法 | 为什么 |
|---|---|---|
| 镜像进仓库 | `push-image.sh`：推之前检查网络、鉴权、磁盘；推完读回目标仓库的 manifest，核对 digest | `docker push … \| tail` 会吞掉失败的退出码，推失败看起来像成功 |
| 打包 | `remote-deploy.sh bundle`：渲染好的 values + chart + 冒烟脚本打成一个目录 | 跳板机上不需要 Terraform、云凭据和仓库源码 |
| 执行 | `remote-deploy.sh deploy-app`：在跳板机上 `helm upgrade --install` | 集群 API 没有公网端点，只有跳板机能连 |
| 密钥 | 密钥不落盘：每次命令经 SSH 流进跳板机的内存目录（`/dev/shm`），命令结束即删 | 跳板机是多人共用的机器，不该留下集群管理员凭据 |
| 验证 | `remote-deploy.sh verify`：在跳板机上跑冒烟测试 | "helm 返回成功"不等于"服务能用" |

和真正离线的区别只在第 1 步：在云上，跳板机可以从公网镜像站拉镜像再推进 SWR（`mirror-image.sh`）；
在离线现场，跳板机没有出网，镜像只能以 tar 的形式随包带进来，再用 `docker load` + `docker push`
或 `skopeo copy docker-archive:… docker://…` 推进仓库。**从第 2 步往后，两种场景完全一样。**
这也是为什么建议在云上就按"跳板机 + bundle"的方式做：同一套脚本，离线时只换掉镜像的来源。

## 行业里的三档做法

上面的基准做法是三档里的中间一档。按"每次交付需要多少人工"从多到少：

### 档 1：手工包，导进每个节点

把镜像 `docker save` 成 tar，带到现场后在**每个节点**上 `docker load` 或 `k3s ctr images import`，
再 `helm template | kubectl apply`。没有镜像仓库，镜像直接在节点本地。

本仓库的 [`build-offline-package.sh`](../../scripts/build-offline-package.sh) 就是这档。它能成立的前提是
values 里 `pullPolicy: IfNotPresent`、镜像地址不带仓库前缀，Pod 只在本地找镜像。

- **适合**：单机或两三个节点、一年升级几次，基本就是 K3s 的场景。
- **代价**：加一个节点就要再导一遍；Pod 被调度到漏导的节点上就是 `ImagePullBackOff`。CCE 这种节点会
  自动伸缩、会被替换的集群里，这档不成立。

### 档 2：内网仓库 + 跳板机脚本（基准做法）

见上一节。做私有化交付的厂商大多在这档。除了自己写脚本，也有现成工具：

- **Zarf**：把镜像、chart、git 仓库打成一个包，`zarf init` 会在集群里起一个内置镜像仓库，部署时自动
  改写镜像地址。2026 年 11 月在 OpenSSF 下发布了 1.0。适合客户内网**没有**仓库的情况。
- **Hauler**（Rancher Government）：把镜像、chart、文件收进一个本地 store，现场 `hauler store serve`
  起一个临时仓库。只管"搬运"，不管"部署"。
- 国内 KubeSphere 的 KubeKey、Sealos 这类集群安装工具，也是"离线包 + 安装器"的形式。

- **适合**：节点多、节点会变、客户有或者愿意装镜像仓库。CCE 环境下基本是唯一合理的选择。
- **代价**：要维护镜像地址改写和拉取凭据；仓库本身也要运维（证书、磁盘、备份）。

### 档 3：客户内网里跑 GitOps

客户内网里有 git 服务（Gitea / GitLab）和 **Argo CD** 或 Flux。交付时把新版本送进去：镜像进 SWR / Harbor，
chart 和 values 进内网 git。Argo CD 发现 git 里的期望状态变了，自己把集群拉齐。

```mermaid
flowchart LR
  PKG["离线包<br/>（已过网闸）"] --> R[("内网仓库<br/>SWR / Harbor")]
  PKG --> G[("内网 Git<br/>chart + 每个环境的 values")]
  G -->|"监听变更"| ARGO["Argo CD"]
  ARGO -->|"渲染 Helm 并应用"| K8S["CCE / K8s 集群"]
  K8S -. 拉镜像 .-> R
  ARGO -->|"漂移检测：集群和 git 不一致就告警"| OPS["客户运维"]
```

Argo CD 里面跑的通常还是 Helm。GitOps 不替代 Helm，它替代的是"人去跳板机上敲 `helm upgrade`"。

- **适合**：同一客户有很多环境（开发、测试、生产、多个地市）要保持一致、升级频繁、客户有平台团队。
- **代价**：内网要多维护 git 和 Argo CD；没有平台团队的客户，这套东西半年后就没人会用了。

### 那"流水线推应用"到底是什么

如果客户内网里**本来就有** CI/CD（Jenkins、KubeSphere DevOps、私有云自带的 DevOps 平台），常见要求是
"把你的应用接到我们的流水线上"。这时你交付的是：镜像（进客户仓库）+ chart + 一份流水线配置或说明，
由客户的流水线从内网仓库取东西部署。大型国企、金融客户里很常见，本质是档 2 或档 3 由客户执行。

你自己那条外网流水线，在任何一档里都只做到①为止。

## 怎么选

```mermaid
flowchart TD
  Q0{"客户给的是 K8s 集群<br/>（CCE / 自建），还是几台裸机？"}
  Q0 -->|"几台裸机，≤ 3 台"| Q2{"一年升级 ≤ 4 次？"}
  Q2 -->|是| T1["档 1：装 K3s + 手工包<br/>可开内置镜像共享"]
  Q2 -->|否| T2a["档 2：K3s + 随包带仓库<br/>（registry / Hauler / Zarf）"]
  Q0 -->|K8s 集群| Q1{"内网有镜像仓库吗？<br/>（SWR / Harbor）"}
  Q1 -->|没有| T2c["档 2：先让客户开仓库，<br/>或用 Zarf 在集群里起一个"]
  Q1 -->|有| Q3{"客户有平台团队，<br/>且已在用 Argo CD / 自己的 CI？"}
  Q3 -->|否| T2b["档 2（基准）：<br/>跳板机 + bundle + helm"]
  Q3 -->|是| T3["档 3：接入客户的 GitOps / 流水线"]
```

经验：**按客户已经有什么选，不按你想用什么选。** 在只有两台服务器的客户那里推 Argo CD，交付完
你就成了这套 Argo CD 唯一的运维。

## 兼容 K3s

客户只给几台裸机时，自己装 K3s 是最省事的（离线安装见[部署总览](../README.zh-CN.md#k3s-离线)）。
目标是**一份 chart、两份 values**：`values-cce.yaml` 和 `values-k3s.yaml`，模板不分叉。

| 关注点 | CCE / 标准 K8s | K3s | chart 里怎么兼容 |
|---|---|---|---|
| 镜像来源 | SWR / Harbor，带 `imagePullSecrets` | 节点本地导入（档 1），或带一个 registry（档 2） | `image.repository` 和 `imagePullSecrets` 都做成参数，K3s 那份可以留空 |
| 镜像地址改写 | values 里直接写内网仓库地址 | 也可以不改 chart，在 `/etc/rancher/k3s/registries.yaml` 里把公网地址 mirror 到内网仓库 | 两种都支持，K3s 优先用 `registries.yaml`，chart 少改一处 |
| 多节点共享镜像 | 仓库负责 | 开 **Embedded Registry Mirror**（`--embedded-registry`），导进一个节点，其他节点点对点拉 | 无需 chart 改动 |
| 入口 | ELB + CCE Ingress 注解（`kubernetes.io/elb.*`）或 Envoy Gateway | 自带 Traefik Ingress，`LoadBalancer` 由 ServiceLB 用节点 IP 实现 | `ingress.className` 和 `annotations` 做成参数，K3s 那份不写 ELB 注解 |
| 存储 | 云硬盘 StorageClass | `local-path`（数据跟着节点走，节点坏了数据就没了） | `storageClass` 做成参数；K3s 上的数据库要单独想备份 |
| 数据库、缓存 | 托管 RDS、Redis | 通常跑在集群里（StatefulSet） | 外部连接串和"集群内自带"两种模式用开关切换 |
| 节点伸缩 | 节点会自动增减、被替换 | 节点基本固定 | 这一点决定了 CCE 上不能用档 1 |
| 执行位置 | 跳板机 | 往往就是 master 节点本身 | bundle 结构一样，只是执行的机器不同 |

两个要单独提醒的坑：

- **K3s 用的是 containerd，不是 Docker。** 在节点上 `docker load` 进去的镜像，K3s 看不到；
  要用 `k3s ctr images import`，或者把 tar 放进 `/var/lib/rancher/k3s/agent/images/` 让 K3s 启动时自动导入。
- **`registries.yaml` 改了要重启 K3s 才生效**，而且每个节点都要改。

本仓库的 [`values.yaml`](../helm/ai-fde-stack/values.yaml) 现在是 K3s 那一份（`storageClass: local-path`、
镜像不带仓库前缀）；LiteLLM 工程的 chart 是 CCE 那一份。往"一份 chart 两份 values"收敛是两个工程共同的下一步。

## 怎么衡量做得好不好

| 指标 | 怎么量 | 合格线（参考） |
|---|---|---|
| 包的完整性 | chart 渲染出的镜像清单和包里的镜像清单对账，差集为空 | 差集 = 0，每次打包都跑 |
| 镜像一致性 | 推进内网仓库后读回 manifest，digest 与构建侧一致 | 100% 一致（LiteLLM 的 `push-image.sh` 已在做） |
| 现场安装耗时 | 从拷入包到冒烟测试通过 | 单集群 ≤ 1 小时 |
| 手工步骤数 | 手册里需要人敲的命令条数 | 超过 20 条就该写安装器 |
| 包体积 | `du -sh` | 能放进客户允许的介质（有的光闸单文件有大小上限） |
| 升级与回滚耗时 | 从开始升级到新版本冒烟通过；回滚同理 | 回滚 ≤ 升级耗时 |
| 可追溯 | 现场跑的每个镜像都能对回 digest、SBOM、签名 | 100% 用 digest 或不可变 tag |

对账可以这样起步：

```bash
helm template app ./chart -f values-cce.yaml \
  | grep -E '^\s*image:' | awk '{print $2}' | tr -d '"' | sort -u > want.txt
# packed.txt 是打包脚本实际 docker save 的镜像列表；差集必须为空
comm -23 want.txt packed.txt
```

## 会在哪里出问题

先写症状，因为你在现场是按症状查的。

| 症状 | 常见原因 | 预防 |
|---|---|---|
| 部分 Pod `ImagePullBackOff` | 漏了镜像：init 容器、Helm hook 的 Job、Operator 运行时才拉的镜像，`helm template` 看不到 | 打包前在有网环境完整装一遍，用 `kubectl get pods -A -o jsonpath` 抽出**实际运行**的镜像 |
| 所有 Pod `ImagePullBackOff`，报 401 / `unauthorized` | 命名空间里没有拉取凭据，或凭据过期（SWR 的临时登录指令只有 24 小时） | 用长期凭据或仓库的机器人账号；安装脚本里先建 Secret 再装 chart |
| 同一个 tag 现场和测试表现不一样 | 用了可变 tag（`latest`，或重新推过的同名 tag） | 镜像用 digest 固定；仓库开 tag 不可变 |
| `exec format error` | 镜像是 amd64，客户机器是 arm64（信创环境常见：鲲鹏、飞腾） | 构建多架构镜像，打包时按客户架构选 |
| `x509: certificate signed by unknown authority` | 内网 Harbor 用自签证书，节点不信任 | 包里带 CA，安装第一步把 CA 分发到每个节点的 containerd 配置 |
| 升级后 CRD 字段不生效 | Helm 只在首次安装时创建 `crds/` 目录下的 CRD，升级不更新 | CRD 单独管理，升级前单独 `kubectl apply` |
| 包传过去校验失败或文件被删 | 介质损坏、杀毒软件误删二进制、光闸对文件大小或类型有限制 | 附 sha256 校验和；提前问客户安全团队对介质和文件类型的要求 |
| 节点加入失败、证书莫名过期 | 内网没有 NTP，节点时间漂移 | 安装前检查各节点时间，指向客户内网 NTP |

第一行最常见。`helm template` 只看得到 chart 里静态写出来的镜像；Operator 根据 CR 创建的 Pod，
镜像地址写在 Operator 的代码或配置里，只有真正跑起来才看得到。

## 本仓库的现状和下一步

- **本仓库**是档 1 + K3s：`build-offline-package.sh` 打出 `docker save` 的 tar，现场每个节点
  `k3s ctr images import`。对一到两个节点的现场够用。
- **LiteLLM 工程**是档 2 + CCE：镜像进 SWR 并核对 digest，跳板机上执行 bundle，密钥不落盘。

我接受的限制和计划：

- **还没有镜像清单对账**。下一步在两个工程的打包脚本里都加上面那段 `comm` 检查，差集非空就失败。
- **镜像用 tag 不用 digest**。两个 chart 都是 `tag: "x.y.z"`，靠"不重推同名 tag"的纪律保证。
- **没有签名和 SBOM**。客户安全团队开始问之前，校验和够用；问了就上 cosign + syft。
- **两份 chart 还没收敛**。目标是一份 chart、`values-cce.yaml` / `values-k3s.yaml` 两份 values。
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
| **imagePullSecret** | 存放仓库登录凭据的 K8s Secret。Pod 从需要登录的仓库拉镜像时要引用它，而且它是按命名空间生效的。 |
| **tag 与 digest** | tag 是人起的名字，可以被重新指向别的内容；digest 是内容的 sha256，内容变了它就变。`app@sha256:…` 永远指向同一份内容。 |
| **OCI / OCI 制品（artifact）** | OCI 是容器镜像格式和仓库协议的开放标准。"OCI 制品"指按这个标准存进镜像仓库的任何东西，不只是镜像，Helm chart、SBOM、签名都可以。离线时一个仓库就能存全部东西。 |
| **Helm / Helm chart** | K8s 的包管理器。chart 是模板加默认参数；`helm install/upgrade/rollback` 负责安装、升级、回滚。 |
| **values.yaml** | chart 的参数文件。每个客户、每种平台一份，只改这里，不改模板。 |
| **CCE** | 华为云容器引擎（Cloud Container Engine），托管的 K8s 服务。控制面由云厂商运维，节点在你的 VPC 里。 |
| **K3s** | 轻量的 K8s 发行版，单个二进制，官方提供离线安装包，适合边缘和几台机器的私有化。 |
| **containerd / ctr** | K8s 节点上真正运行容器的组件；`ctr` 是它的命令行。`k3s ctr images import` 就是把 tar 导进节点本地。 |
| **registries.yaml** | K3s 的仓库配置文件，可以把"公网地址"映射到"内网仓库地址"，不用改 chart。 |
| **Embedded Registry Mirror** | K3s 的内置功能（基于 Spegel），让节点之间互相分享已有的镜像，不需要单独部署仓库。 |
| **镜像同步 / 镜像搬运（image mirroring）** | 把镜像从一个仓库复制到另一个仓库，通常带地址改写。常用工具：`skopeo copy`、`oras`、Harbor 的复制规则。 |
| **离线包 / bundle** | 一次交付需要的全部东西：镜像、chart、渲染好的 values、冒烟脚本、校验和、说明。 |
| **CI/CD 流水线** | 自动化的构建、测试、发布流程。离线交付里它的终点是"产出离线包"。 |
| **GitOps** | 把"集群应该是什么样"写在 git 里，由集群内的工具持续把实际状态拉齐到 git 里的状态。是"拉"模式。 |
| **Argo CD / Flux** | 两个主流 GitOps 工具，都能直接部署 Helm chart。 |
| **Operator / CRD** | Operator 是在集群里运行、管理某类应用的控制器；CRD 是它定义的自定义资源类型。它们运行时会拉额外镜像，CRD 升级也要单独处理。 |
| **SBOM** | 软件物料清单：镜像里有哪些组件、哪些版本。客户安全团队用它查漏洞。常用工具：syft。 |
| **镜像签名** | 用私钥给镜像 digest 签名，现场用公钥验证"这确实是我们发的、没被改过"。常用工具：cosign。离线时要用本地密钥对，不能依赖公网的透明日志。 |
| **校验和（checksum）** | 文件的 sha256。最低成本的完整性检查：`sha256sum -c` 不过，就别往下装。 |
| **Zarf / Hauler** | 两个开源的离线交付工具。Zarf 把打包、仓库、部署一起做；Hauler 只做收集和搬运。 |
| **信创** | 国产化软硬件替代，常见 arm64 的 CPU（鲲鹏、飞腾）和麒麟、统信等操作系统。对交付的直接影响是要多架构镜像。 |

## 参考

- [K3s：Embedded Registry Mirror](https://docs.k3s.io/installation/registry-mirror)
- [Helm：Use OCI-based registries](https://helm.sh/docs/topics/registries)
- [Zarf 1.0 发布（Cloud Native Now）](https://cloudnativenow.com/uncategorized/openssf-releases-zarf-1-0-for-air-gapped-kubernetes-software-delivery/)
- [Hauler（Rancher Government）](https://ranchergovernment.com/blog/simplifying-the-airgap-experience-with-rancher-government-hauler)
- [LiteLLM 内网高可用网关的部署工程](https://github.com/damokuye-ethanhuang/huaweicloud-ha-litellm-deploy)
