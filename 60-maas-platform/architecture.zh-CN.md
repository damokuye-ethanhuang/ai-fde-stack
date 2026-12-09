# 架构与接口

[English](architecture.md) · **简体中文**

[返回总览](README.zh-CN.md)

## 分层与职责边界

![](diagrams/overview.zh.svg)

> 图用 [Archify](https://github.com/tt-a1i/archify) 生成，源文件是 [`diagrams/`](diagrams/) 下的 `*.json`；改图时改 JSON，再用 `archify finalize` 和 `export-svg` 重新导出 SVG。

每一层的边界用"这一层不知道什么"来定义，比用"这一层做什么"更不容易漂移：

| 层 | 知道 | 不知道 | 越界的典型症状 |
|---|---|---|---|
| 入口（L4 负载均衡） | IP、端口 | HTTP 内容、租户、模型 | 在负载均衡上做 L7 路由或限流 —— 等于多了一个网关，策略两处维护（[ADR-004](adr/004-single-gateway.zh-CN.md)） |
| 模型网关 | 租户、应用、模型名、token、价格 | GPU、副本数、引擎参数 | 在网关里写"如果 GPU 忙就……" —— 网关应该看健康度和延迟，而不是去查 GPU |
| 推理层 | 模型权重、显存、批大小、队列 | 是谁在调、谁付钱 | 在引擎前面再加一层鉴权 —— 两处鉴权，两处不一致 |
| 控制面 | 期望状态（Git 里的声明） | 单个请求 | 控制面在请求路径上 —— 控制面一挂，业务跟着挂 |

## 三类接口

### 北向：业务调用接口

- **协议**：OpenAI 兼容（`/v1/chat/completions`、`/v1/embeddings`、`/v1/models`，按需开放
  `/v1/responses`、`/v1/messages`）。理由：业务侧 SDK 现成，换平台成本最低。
- **身份**：`Authorization: Bearer <应用 Key>`。一个应用一把 Key，Key 归属一个租户。
- **模型名**：平台发布的逻辑名（如 `qwen3-8b`、`deepseek-ext`），**不暴露**部署名、引擎、供应商。
- **平台扩展字段**（放在 `metadata` 里，不污染 OpenAI 字段）：

  | 字段 | 含义 | 默认 |
  |---|---|---|
  | `metadata.request_class` | `interactive` / `batch`，覆盖 Key 上的默认 SLA 档位（只能降不能升） | 取 Key 的 SLA |
  | `metadata.trace_id` | 业务侧链路 ID，原样写入用量日志 | 网关生成 |

- **错误语义**：

  | 状态码 | 含义 | 业务该怎么做 |
  |---|---|---|
  | 401 | Key 无效或被吊销 | 不重试，找平台 |
  | 403 | 该租户无权使用这个模型 | 不重试，申请模型权限 |
  | 429 | 应用或租户超出 RPM / TPM / 预算 | 按 `Retry-After` 退避；预算超限不会自动恢复 |
  | 503 | 该模型所有部署和降级目标都不可用 | 指数退避重试 |
  | 504 | 超过端到端时限 | 缩短输出或改走批处理 |

  上游的原始错误（供应商报文、内网地址、栈信息）一律不透传，参见
  [LiteLLM 高可用部署](../30-deploy/litellm-ha/README.zh-CN.md) 里的错误脱敏。

- **响应头白名单**：只回 `x-request-id`、`x-litellm-model-group`（逻辑名）、限流剩余量；
  不回 `x-litellm-model-api-base` 这类泄露内部拓扑的头。没有第二个网关，所以在网关出口通过扩展点统一过滤。

### 南向：推理后端接入规范

任何后端（自建 vLLM / SGLang、外部 API）想挂到网关下，必须满足：

| 要求 | 为什么 |
|---|---|
| OpenAI 兼容的 chat / embeddings 接口，流式用 SSE | 网关只维护一种适配 |
| 响应带 `usage`（流式时支持 `stream_options.include_usage`） | 计量以后端报告的 token 为准，不在网关重新分词 |
| 独立的健康检查端点 | 网关冷却和摘除依据它，不依据业务流量报错率猜 |
| Prometheus 指标：排队数、运行数、KV Cache 使用率、TTFT / TPOT 直方图 | 扩缩容和容量规划依据它 |
| 声明上下文窗口和最大输出 | 网关据此做上下文超长时的降级（换长上下文池） |
| 透传请求 ID，每一跳都记录只含元数据的访问日志 | 没有它，故障只能定位到"推理层某处"；见[运营经验](operations.zh-CN.md) |
| 客户端断开时，把取消逐跳传到引擎 | 否则引擎会把没人要的请求跑完，白白消耗算力 |

推理层内部可能还有多跳：例如托管 MaaS 网关 → PD 代理 → 预填充（P）节点 → 解码（D）节点。上面每一条要求对每一跳都成立，而不只是对最后的引擎。

外部 API 不满足"指标"这一条，所以外部模型的延迟和错误率只能在网关侧量，这是它进入降级链而不是主链的原因之一。

### 管理接口：控制面 → 网关

- **期望状态在 Git**：模型注册表（[模型发布](model-lifecycle.zh-CN.md)）、租户声明
  （[`examples/tenants.yaml`](examples/tenants.yaml)）、网关配置
  （[`examples/litellm-config.yaml`](examples/litellm-config.yaml)）。
- **落地方式**：模型和路由走配置文件 + 滚动发布（可审查、可回滚）；租户、Key、预算走 LiteLLM 管理 API
  （`/team/*`、`/key/*`），由控制面按声明收敛。
- **为什么分两路**：模型变更频率低、影响面大，要走评审；Key 开通频率高、影响面小，要自助。

## 一次请求的链路

![](diagrams/request.zh.svg)

```
1  业务 ──HTTPS──▶ L4 负载均衡 ──▶ LiteLLM：负载均衡只转发 TCP，不解析请求
2  LiteLLM：入口检查（IP / 路径白名单、请求大小、全局并发上限），再校验应用 Key（Redis 缓存，未命中查 PostgreSQL）
3  LiteLLM：查租户策略 —— 模型权限、预算余量、应用与租户的 RPM / TPM（Redis 计数）
4  LiteLLM：按逻辑模型名取部署列表，过滤掉冷却中的部署，按策略选一个
5  LiteLLM ──▶ 推理后端：发起请求；失败按重试 → 同组其他部署 → 降级模型组 的顺序
6  后端 ──SSE──▶ LiteLLM ──▶ 业务：流式返回
7  LiteLLM：异步批量写用量（租户、应用、模型、token、成本、延迟、状态）到 PostgreSQL
8  控制面：按日聚合用量出账；Prometheus 抓取网关和引擎指标
```

延迟预算（交互式档位，目标 TTFT P95 ≤ 1.5 s）：

| 段 | 预算 | 说明 |
|---|---|---|
| 入口检查 + 鉴权 + 策略 | ≤ 30 ms | Key 和计数都在 Redis；PostgreSQL 不在热路径上 |
| 路由选择 | ≤ 5 ms | 本地内存 |
| 引擎排队 + 预填充 | ≤ 1.2 s | 主要由扩缩容和批大小控制，见[推理与容量](inference.zh-CN.md) |
| 余量 | ~250 ms | 网络、重试 |

首 token 在不同位置量出来是三个不同的数，口径见 [端到端 TTFT/TPOT](../30-deploy/latency/README.zh-CN.md)。

## 数据模型

| 实体 | 存在哪 | 关键字段 | 谁写 |
|---|---|---|---|
| 租户（Team） | PostgreSQL | 允许的模型、预算与周期、RPM / TPM、SLA 档位 | 控制面 |
| 应用（Virtual Key） | PostgreSQL（存哈希） | 所属租户、RPM / TPM、过期时间、metadata | 控制面 / 自助开通 |
| 模型部署 | Git → 网关配置 | 逻辑名、后端地址、权重、价格、上下文窗口 | 发布流水线 |
| 用量记录 | PostgreSQL（可同步到数仓） | 时间、租户、应用、模型、token、成本、延迟、状态 | 网关 |
| 限流计数 | Redis | 每分钟窗口计数 | 网关 |

用量记录**不含**提示词和回答（`turn_off_message_logging: true`）。

## 高可用拓扑

- LiteLLM：≥ 3 副本，跨可用区，PodDisruptionBudget `minAvailable: 2`，HPA 按 CPU；无状态。
- PostgreSQL：托管主备（如 RDS），网关只在写用量和缓存未命中时访问它。开启
  `general_settings.allow_requests_on_db_unavailable`，让主备切换期间已缓存的 Key 照常放行；
  代价是这段时间新开通的 Key 不可用、用量可能少记。上线前用主备切换演练确认。
- Redis：托管主备。Redis 不可用时，各副本只能用本地计数限流，总限额会被放大到约 N 倍（N = 网关副本数）。
  这是有意接受的代价：宁可短时间多放行，也不让所有请求失败。同样要演练确认实际行为。
- 推理池：每个模型至少两个部署，分布在不同节点；跨可用区由 P4 解决。

已落地的华为云版本（私有 CCE、RDS、Redis、ELB、堡垒机）见
[LiteLLM 高可用部署](../30-deploy/litellm-ha/README.zh-CN.md)。

## 演进路线

| 阶段 | 网关 | 推理 | 控制面 |
|---|---|---|---|
| 现在 | LiteLLM 原生能力 | 外部 API + 单个 vLLM 池 | Git 声明 + 管理 API |
| 下一步 | 插件：SLA 档位、审计、脱敏 | 三档池、按排队深度扩缩容 | 发布流水线、出账 |
| 之后 | 推理感知选副本：自定义路由策略读引擎的队列和 KV Cache 指标，不在网关后面再加代理 | KV Cache 感知调度、预填充与解码分离 | 自助门户 |

最后一步的含义：网关不再按"轮询副本"做负载均衡，而是读引擎指标（KV Cache 使用率、队列深度）选副本。
这件事在唯一的网关里用自定义路由策略完成，不在网关后面再加一层代理（[ADR-004](adr/004-single-gateway.zh-CN.md)）。
这会改变选后端的方式，所以现在就把"逻辑模型名 → 后端"这一层留成可替换的。
