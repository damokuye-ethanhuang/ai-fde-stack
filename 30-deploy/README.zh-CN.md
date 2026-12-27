# 部署

[English](README.md) · **简体中文**

三种部署形态，一个镜像。按客户有什么选，不按你偏好选。

| 形态 | 什么时候用 | 命令 |
|---|---|---|
| Docker Compose | 演示、开发、单机 | `docker compose up -d --build` |
| Helm + K3s | 客户要高可用、2 节点以上 | `helm template … \| kubectl apply -f -` |
| 离线包 | 没有出网、没有镜像仓库 | `bash scripts/build-offline-package.sh` |

## 客户看到之前

- [ ] 镜像打了版本号，`pullPolicy: IfNotPresent`
- [ ] `ADMIN_TOKEN` 已设置（管理接口默认关闭 —— 返回 503，而不是敞开）
- [ ] 密钥来自 Secret，不是仓库里的 `values.yaml`
- [ ] `CORS_ORIGINS` 收窄到客户的域名
- [ ] NetworkPolicy 只放行 DNS + Postgres + 出网 443
- [ ] `kubectl get pods` → 2/2 且分布在**不同节点**

## Helm

```bash
helm template ai-fde-stack 30-deploy/helm/ai-fde-stack \
  --namespace ai-fde-stack \
  --set secrets.litellmApiKey=… --set secrets.adminToken=… \
  | kubectl apply -f -
```

Chart 渲染出的是**一份**清单：命名空间（Pod Security `restricted`）、Secret、ConfigMap、
Postgres StatefulSet + PVC + Service、应用 Deployment（init 容器播种可写配置卷，因为管理接口会改写
`agents.yaml`）、Service、可选 Ingress、NetworkPolicy。

会让新手多花一天的三件事：

- **PSP 已经没有了。** Kubernetes ≥ 1.25 没有 `PodSecurityPolicy`，本 chart 用 Pod Security
  Admission 的标签代替。客户集群更老，那是另一个问题。
- **配置卷必须可写。** ConfigMap 挂载即使写 `readOnly: false` 也是只读的 —— 所以用 init 容器
  把内容播种到 `emptyDir`。
- **NetworkPolicy 的 `except` 会掐断 Pod 互通。** 抄那种"排除 RFC1918"的策略，应用就再也连不上
  Postgres 和网关。本 chart 的策略显式放行 DNS、Postgres、443；网关在别的端口（LiteLLM 默认 4000）时，
  把端口写进 `networkPolicy.gatewayPorts`。

## K3s 离线

```bash
# 在有网的机器上：K3s 二进制、airgap 镜像、官方 install.sh、节点安装脚本
bash 30-deploy/k3s/download.sh v1.31.2+k3s1
bash scripts/build-offline-package.sh            # 和应用镜像一起打包

# 现场，每个节点都解压完整离线包
bash deploy/k3s/images/install-k3s-master.sh                 # master
bash deploy/k3s/images/install-k3s-worker.sh MASTER_IP       # worker
```

安装脚本不联网，并且会把包里 `images/` 下的应用镜像放进 K3s 的自动导入目录。完整步骤见
[现场交付手册](../10-playbooks/field-delivery.zh-CN.md)。

加入 token 每次下载现生成，写到 `run/k3s-token` —— 不硬编码、不进仓库。

客户内网 K8s 不能访问互联网时怎么部署：可复用的交付目录、三种方案和推荐，以 LiteLLM 为例：
[在客户内网 K8s 上部署容器化应用](airgap-delivery/README.zh-CN.md)。

## 安全基线

[security/baseline.zh-CN.md](security/baseline.zh-CN.md) · [English](security/baseline.md)

## 可观测性

[gateway-metrics/](gateway-metrics/README.zh-CN.md) —— 指标体系、SQL、这类看板骗人的方式，
以及提示词不落盘时会坏掉哪些面板。

[litellm-instrumentation/](litellm-instrumentation/README.zh-CN.md) —— 把流式、思考强度、阶段打点进
`spend_logs_metadata`，让这些面板在关闭提示词落盘后依然可用。

## 网关方案

- [把 LiteLLM 部署成内网高可用网关](litellm-ha/README.zh-CN.md) —— 华为云上的私有网络设计：
  每块组件为什么在、哪些配置真正承载语义、以及我接受的限制。
- [入口归谁：Ingress 还是 Envoy Gateway](envoy-gateway/README.zh-CN.md) —— 三条入口路径的对比，
  以及让 Envoy 这条路值回成本的响应头白名单。
