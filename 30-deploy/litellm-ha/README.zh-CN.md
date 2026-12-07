# 把 LiteLLM 部署成内网高可用网关

[English](README.md) · **简体中文**

把 LiteLLM 跑进容器很容易。让它成为全公司每个团队都在调用的那个入口、待在一个私有网络里、跑在一套
别人会来审计的集群上，才是需要做决定的地方。这篇写我在华为云上的做法：每块组件为什么在、哪些配置真正
承载语义、以及哪些地方我不会重来一遍。

Terraform 模块和 Helm chart 没有搬过来。这里只有方案和关键代码段，脚手架在它自己的仓库里。

## 形态

```mermaid
flowchart LR
  C["VPC 内客户端"] --> ELB["内网 ELB<br/>私网 IP"]
  ELB --> ING["Ingress 路径<br/>CCE ELB Ingress"]
  ELB --> EG["Gateway 路径<br/>Envoy Gateway"]
  ING --> SVC["Service（ClusterIP）"]
  EG --> SVC
  SVC --> P["LiteLLM Pod<br/>3 副本，每 AZ 一个"]
  P --> RDS[("RDS PostgreSQL<br/>主备")]
  P --> DCS[("DCS Redis<br/>主备")]
  P -.->|出网，可选| NAT["NAT 网关"]
  NAT -.-> M["模型 API<br/>或 ModelArts 端点"]
  BAST["堡垒机<br/>唯一公网 IP"] -.->|kubectl / helm| P
```

VPC 里的一切都是私有的。堡垒机是唯一有公网地址的机器，存在的意义是让人能跑 `helm` 和 `kubectl`；
部署完成后把它封掉（删掉 EIP），需要运维时再开。客户端只通过内网负载均衡访问网关，没有第二个入口。

| 组件 | 为什么需要它 |
|---|---|
| CCE，三个工作节点分布在三个 AZ | Pod 跨 AZ 分散，不用靠反亲和性技巧 |
| RDS PostgreSQL 主备 | Key、预算、用量、配置 —— 网关必须能扛住一次 Pod 死亡 |
| DCS Redis 主备 | 限流与缓存；丢了是降级，不是宕机 |
| 内网 ELB | 客户端唯一拿到的地址 |
| NAT 网关 | 出网访问模型 API；系统没有公网入向 |
| CSMS + 每次部署随机生成 | 数据库密码不落在任何会被提交的文件里 |
| KMS | RDS 卷与节点盘加密 |
| LTS | ELB 访问日志，因为网关自己的日志不是审计轨迹 |

## 三个定型的决策

**状态放在 Pod 外面。** LiteLLM 的 Pod 是无状态的：配置、Key、用量在 PostgreSQL，限流在 Redis。
这才让三个副本能挂在一个 Service 后面而不用会话保持，也是"死一个 Pod 不算事故"的原因。

**模型单独成一个阶段。** 第一次部署根本没有上游模型。网关先起来，就绪探针说数据库连上了，
`/v1/models` 返回 `200` 和一个空数组。那个空数组才是控制面正常的诚实信号；在一个没验证过的底座上
加模型，会让"网关坏了"和"模型配错了"混在一起。

**堡垒机是设计的一部分，不是意外。** 它是唯一有公网 IP 的地方，和其余资源同一次 Terraform apply
创建，最后封掉。没做过这类部署的人，通常会在事后手工加一台跳板机，配一把更弱的密钥。

## 真正承载语义的配置

### 内网 ELB 来自 Ingress

CCE 的 ELB Ingress 控制器按注解创建独享的内网 ELB，ELB 的生命周期就是 Ingress 的生命周期。

```yaml
# chart values，部署时由 Terraform 输出渲染
ingress:
  enabled: true
  className: cce
  annotations:
    kubernetes.io/elb.class: performance       # L7 规格
    kubernetes.io/elb.port: "443"
    kubernetes.io/elb.autocreate: |
      {"type":"inner","name":"<release>-elb",
       "elb_virsubnet_ids":["<frontend-subnet>"],
       "l7_flavor_name":"<l7-flavor>",
       "available_zone":["<az-a>","<az-b>"]}
```

两个容易错的地方：`elb_virsubnet_ids` 填的是**前端**子网，不是 Pod 所在的那个；L7 规格名必须在
目标区域存在，所以它是 Terraform 输入，不是常量。

### 就绪看的是数据库，不是进程

```yaml
readinessProbe:
  httpGet: { path: /health/readiness, port: http }
  periodSeconds: 10
```

LiteLLM 的就绪接口会报 `db: connected`。连不上 PostgreSQL 的 Pod 会自己离开轮转，不需要有人去改
Deployment —— 这个探针存在的原因就是这个。

### 模型与 fallback

```yaml
model_list:
  - model_name: chat-default
    litellm_params:
      model: openai/<model-id>
      api_base: <private-or-public-endpoint>
      api_key: os.environ/UPSTREAM_KEY
  - model_name: chat-default            # 同名第二项 = 同一个别名的 fallback
    litellm_params:
      model: openai/<backup-model-id>
      api_base: <backup-endpoint>
      api_key: os.environ/BACKUP_KEY

router_settings:
  fallbacks: [{"chat-default": ["chat-default"]}]
  num_retries: 1
  timeout: 600
```

客户端只认别名；同一个 `model_name` 下的两项，才是让 fallback 生效而客户端不用改代码的原因。
`timeout: 600` 是有意的 —— 流式端点上 30 秒的 HTTP 超时会杀掉本来能写完的长回答。

## 上线顺序

1. 基础设施：VPC、子网、CCE、RDS、Redis、NAT、堡垒机。
2. 基线：不配任何模型的 LiteLLM；验证就绪、`/v1/models`，以及一次返回干净 4xx（而不是堆栈）的
   失败调用。
3. 模型：加 `model_list`，跑一次 completion，然后**故意弄坏主模型**，看 fallback 是否真的回答。
4. 封网：删掉堡垒机 EIP。

第 3 步最常被跳过，而它是唯一能证明 fallback 配置是真的、而不是看起来合理的步骤。

## 我接受的限制

- **单区域。** 不做双活；共享数据库的多区域拓扑可行，但这里没做。
- **单 NAT 网关。** 它所在的 AZ 出问题，Pod 健康但出网断。
- **默认不开 HPA。** LiteLLM 副本要几分钟才真正可用，按 CPU 自动扩缩更多是抖动；按队列指标手工扩。
- **Gateway 路径没有监听器 ACL。** 如果客户要求负载均衡层限制来源，就走 Ingress 路径 ——
  细节在[网关入口那篇](../envoy-gateway/README.zh-CN.md)。

## 运维

- **日志**：ELB 访问日志送 LTS。应用日志告诉你 LiteLLM 以为发生了什么，访问日志告诉你谁真的调用了。
- **密钥**：每次部署生成，存 CSMS，运行时注入。仓库里没有带密码的 `values.yaml`。
- **封网与开网**：封网删公网 EIP；开网会分配新的，所以任何钉死堡垒机 IP 的东西都要跟着改。
- **升级**：改镜像 tag，`helm upgrade`，盯就绪。库表由 LiteLLM 自己迁移；跨一个小版本以上之前，
  先读 release notes 并钉住 tag。
