# 应用架构：MaaS 平台的能力全景，以及 LiteLLM 与 Higress 的分工

[English](app-architecture.md) · **简体中文**

[返回总览](README.zh-CN.md)

[架构与接口](architecture.zh-CN.md)回答的是"系统分几层、接口怎么定"，这是技术架构。这一篇回答"平台对外提供哪些能力、
这些能力由哪些应用承载、谁来负责"，这是应用架构。同时对照两个开源网关：LiteLLM，以及阿里开源的 AI 网关 Higress。

## 1. 应用架构全景

![](diagrams/app-arch.zh.svg)

| 层 | 应用 / 能力中心 | 面向谁 |
|---|---|---|
| 用户与渠道 | 业务应用与 SDK、开发者门户、运营控制台、Agent 与 MCP 客户端 | 业务研发、平台运营、Agent 开发者 |
| AI 网关（流量入口） | 统一接入、鉴权、WAF、token 限流、内容安全、AI 缓存、MCP 托管 | 所有调用流量 |
| 模型治理 | 租户与 Key、预算与配额、模型路由与降级、供应商适配、用量计量 | 每一次模型调用 |
| MaaS 控制面 | 模型目录与上架、发布与版本、租户开通、计费与账单 | 平台运营、模型团队 |
| 推理服务 | 自建推理池、推理感知调度、弹性伸缩、外部模型接入 | 模型团队、AI Infra |
| 运营与可观测 | 全链路追踪、SLO、错误归因、成本看板 | 平台运营 |
| 算力底座 | K8s、GPU 池、对象存储、数据库、Redis | AI Infra |

## 2. MaaS 能力清单

下表按能力域列出 MaaS 平台应该具备的特性，并标出 LiteLLM 和 Higress 各自的支持情况。
"原生"表示开箱即有，"插件"表示通过官方插件提供，"需扩展"表示要自己开发或对接外部系统。

| 能力域 | 特性 | LiteLLM | Higress | 说明 |
|---|---|---|---|---|
| **统一接入** | OpenAI 兼容接口 | 原生 | 原生（`ai-proxy`） | 两者都能把多家供应商统一成 OpenAI 协议 |
| | 多供应商与自建模型适配 | 原生，覆盖面很广 | 原生（`ai-proxy` 的 provider 列表） | LiteLLM 适配的供应商更多；Higress 对国内云厂商支持较好 |
| | 协议转换（如 OpenAI ↔ Anthropic） | 原生 | 插件（`ai-transformer` 等） | |
| | 模型名映射与按模型路由 | 原生（逻辑名 → 部署） | 插件（`model-router`、`model-mapper`） | |
| **租户与计量** | 租户 / 应用 / Key 体系 | 原生（Team、Virtual Key） | 消费者体系 + `key-auth` / `jwt-auth` | LiteLLM 的租户模型更完整，自带管理界面 |
| | 预算（按金额、按周期） | 原生 | 需扩展 | Higress 有 token 配额（`ai-quota`），但没有按金额的预算 |
| | token 配额 | 原生（TPM） | 插件（`ai-quota`） | |
| | 用量计量与成本 | 原生（SpendLogs，按价格算成本） | 插件（`ai-statistics` 统计 token） | 出账要的是成本，LiteLLM 更直接 |
| **流量治理** | 请求限流（RPM） | 原生（Key / Team / 部署） | 原生（`cluster-key-rate-limit` 等） | |
| | token 限流（TPM） | 原生 | 插件（`ai-token-ratelimit`） | |
| | 负载均衡 | 原生（多种路由策略） | 插件（`ai-load-balancer`），支持热插拔策略 | |
| | 重试、降级、冷却 | 原生（含上下文窗口降级） | 原生（多模型 fallback） | |
| | 推理感知路由（看队列、KV Cache） | 不支持 | 支持（Gateway API Inference Extension 一致性实现，`ai-endpoint-picker`） | Higress 在推理层这一侧更强 |
| | 上下文长度限制 | 原生（按模型窗口） | 插件（`ai-context-limit`） | |
| **安全合规** | 认证（Key、JWT、OIDC） | 原生；部分 SSO 能力在企业版 | 原生（多种认证插件） | |
| | WAF、CC 防护 | 不做 | 原生（`waf` 等插件） | 接入层的事 |
| | 内容安全（输入 / 输出审核） | 原生护栏框架，对接多家审核服务 | 插件（`ai-security-guard`，对接阿里云内容安全） | |
| | 不落内容、审计 | 原生（可关闭内容记录） | 可配置 | |
| **AI 增强** | 结果缓存 / 语义缓存 | 原生（Redis、语义缓存） | 插件（`ai-cache`） | |
| | 提示词模板与装饰 | 原生（提示词管理） | 插件（`ai-prompt-template`、`ai-prompt-decorator`） | |
| | RAG、联网搜索 | 不是重点 | 插件（`ai-rag`、`ai-search`） | 这类能力更适合放在应用层，不建议放在网关 |
| **工具与 Agent** | MCP 网关 / 托管 | 原生（MCP 网关） | 原生（`mcp-server`、`mcp-router`，可把 REST API 转成 MCP） | Higress 的 MCP 托管更偏"把已有 API 变成工具" |
| **可观测** | 指标、日志、链路 | 原生（Prometheus、OTel、多种回调） | 原生（`ai-statistics`：token、首 token 时延，按网关 / 路由 / 服务 / 模型维度） | |
| **运营与控制台** | 管理界面 | 原生（租户、Key、模型、用量） | 原生（路由、插件、服务） | 两者的控制台面向的对象不同 |
| **工程特性** | 实现与性能 | Python；水平扩展 | Envoy + Wasm；高性能，插件可热更新、长连接无损 | |
| | K8s 标准 | Helm 部署 | Ingress / Gateway API 一致性实现 | |

> 能力会随版本变化。上表依据两者的官方文档和插件目录整理，选型前要按你锁定的具体版本再核对一遍。

## 3. 两者的定位差异

| | LiteLLM | Higress |
|---|---|---|
| 本质 | **模型治理型网关**：核心是"谁能用哪个模型、用了多少、花了多少钱" | **流量型 AI 网关**：核心是"流量怎么安全、高效地进出" |
| 强项 | 租户与预算、按成本计量、供应商覆盖、降级策略、管理界面 | 性能、插件生态、WAF 与安全、MCP 托管、推理感知路由、K8s 标准 |
| 短板 | 单副本吞吐有限；没有接入层安全；不懂推理层内部状态 | 没有按金额的预算和出账；租户模型较简单 |
| 适合放在 | 模型网关层 | 接入层，以及推理层前的调度 |

两者不是二选一，而是**放在不同的层**。

## 4. 组合方案

| 方案 | 结构 | 适合 | 代价 |
|---|---|---|---|
| A 只用 LiteLLM | Envoy / 云负载均衡 → LiteLLM → 推理 | 起步快、以外部 API 为主、租户和计费是重点 | 接入层安全和推理感知路由要另外补 |
| B 只用 Higress | Higress → 推理 | 以自建推理为主、对性能和插件要求高、计费简单 | 预算、出账、租户管理要自己开发 |
| **C 组合（推荐）** | Higress（接入层）→ LiteLLM（模型治理）→ Higress 推理扩展 / 推理池 | 多业务、自建与外部模型并存、要出账 | 多一跳；要明确每个能力由谁负责，避免重复 |

推荐方案 C 的理由，对应到本章的设计：

1. **接入层**：Higress 承担 TLS、WAF、全局限流、内容安全和 MCP 托管。它和现在用的 Envoy Gateway 同样基于 Envoy、同样支持 Gateway API，替换成本可控
   （见 [Envoy Gateway](../30-deploy/envoy-gateway/README.zh-CN.md)）。
2. **模型治理**：LiteLLM 继续负责租户、预算、路由、降级和计量（见 [ADR-001](adr/001-litellm-as-gateway.zh-CN.md)）。
3. **推理层调度**：用 Higress 的 Gateway API Inference Extension 能力，按队列和 KV Cache 选择副本，正好对应
   [架构与接口](architecture.zh-CN.md#演进路线)里"推理感知路由下沉到推理层"这一步。

## 5. 能力归属：每个能力只有一个负责方

组合方案最大的风险是**同一个能力在两处都做**：两处限流，阈值互相打架；两处计量，账对不上；两处降级，出问题时说不清是谁切的。
所以每个能力都要指定唯一的负责方：

| 能力 | 负责方 | 另一方 |
|---|---|---|
| TLS、WAF、IP 与 CC 防护 | Higress | 不做 |
| 全局粗粒度限流（按 IP、路径） | Higress | 不做 |
| 认证 | LiteLLM（应用 Key） | Higress 只做来源校验，不重复校验 Key |
| 租户 / 应用的 RPM、TPM、预算 | LiteLLM | 不做 |
| 模型路由、重试、降级 | LiteLLM | 不做 |
| 副本选择（推理感知） | Higress 推理扩展 | LiteLLM 把一个模型的副本当成一个后端 |
| 用量计量与出账 | LiteLLM | Higress 的 token 统计只用于观测，不用于出账 |
| 内容安全 | Higress（入口和出口） | LiteLLM 不再重复审核 |
| MCP 工具托管 | Higress | LiteLLM 的 MCP 网关不启用，或只用于内部 |
| 缓存 | 二选一，推荐放在 LiteLLM（缓存命中需要按租户隔离） | 另一方关闭 |
| 指标与链路 | 两者都输出，用同一个请求 ID 串起来 | — |

## 6. 关键业务流程

| 流程 | 经过的应用 | 对应设计 |
|---|---|---|
| 租户开通 | 开发者门户 → 控制面 → LiteLLM 建租户与 Key | [治理与稳定性](governance.zh-CN.md#租户模型) |
| 模型上架 | 控制面注册 → 推理服务部署 → 门禁 → 灰度 → 模型目录可见 | [模型发布](model-lifecycle.zh-CN.md) |
| 一次调用 | 业务应用 → Higress → LiteLLM → 推理扩展选副本 → 推理服务 | [架构与接口](architecture.zh-CN.md#一次请求的链路) |
| Agent 调用工具 | Agent → Higress MCP 托管 → 后端 API | 本文第 5 节 |
| 出账 | LiteLLM 用量 → 控制面聚合 → 账单 | [治理与稳定性](governance.zh-CN.md#用量核算与分账) |
| 故障定位 | 请求 ID → 各段日志 → 定位到段 | [运营经验](operations.zh-CN.md) |

## 7. 自研策略：开源当引擎，控制面自研

以 LiteLLM 和 Higress 为基底做自研 MaaS，建议**不 fork 任何一个做骨干**。骨干是自研的控制面（租户、模型目录、发布、计量、门户），两个开源项目作为数据面引擎按版本引入，中间只通过扩展点连接。

**为什么不 fork 做骨干**：两者迭代都很快，fork 后每次合入上游都要解冲突，几个版本之后就合不动了，等于自己维护一个分叉网关；而 MaaS 的差异化在租户、计量、发布和运营，这些本来就不在网关内核里。

**扩展的优先级**（能用上一层就不用下一层）：

| 优先级 | 方式 | LiteLLM | Higress |
|---|---|---|---|
| 1 | 配置 | model_list、路由、回退、限额、价格 | 路由、插件参数 |
| 2 | 官方扩展点 | 回调、钩子、自定义鉴权、自定义路由策略 | Wasm 插件 |
| 3 | 外部服务 | 管理 API 由控制面调用 | 外部鉴权、推理扩展的 EPP |
| 4 | 最小补丁 | 只在扩展点做不到时才改源码，并尽快提交上游 | 同左 |

**版本与合入**：

- 锁定版本，镜像按版本号引入，不跟 latest。
- 升级前跑一套自己的回归用例：接口契约、错误语义、计量口径、回退路径。
- 按节奏评估上游：LiteLLM 迭代快，建议按月看一次；Higress 按季度看一次。
- 维护一张"自研 vs 上游"对照表：上游已经支持的能力，删掉自研实现，切回上游。

**许可证**：LiteLLM 主体是 MIT，但 `enterprise/` 目录不是，商用前确认不依赖它；Higress 是 Apache-2.0。

**分阶段引入，不是一开始两个都上**：

| 阶段 | 用什么 | 自己写什么 |
|---|---|---|
| 起步（P0–P1） | LiteLLM 做模型网关；入口用现有 Ingress 或 K8s 网关 | 控制面：租户、模型目录与发布、计量出账、门户、运营能力 |
| 规模化（P2–P3） | 按需引入 Higress：统一 WAF 与护栏、MCP 托管、推理扩展按 KV Cache 和队列选副本 | 控制面接管 Higress 配置下发 |
| 只在必要时 | 自研网关数据面，前提是 LiteLLM 的性能或扩展点确实挡路，且有专人长期维护 | 替换的只是数据面，控制面不动 |

**不建议照着两个项目的设计全部重写**：协议适配、流式转发、重试回退、token 计数这些是边界情况最多、又没有差异化的部分，重写很快能出 demo，但生产上的流式中断、取消传递、计量对账会长期出问题。AI 辅助编码更适合用在控制面这类和企业流程强相关的部分。

一句话：**数据面用开源，控制面自研，中间只通过扩展点连接。**

## 参考

- Higress 项目与 AI 插件目录：<https://github.com/higress-group/higress>（`plugins/wasm-go/extensions`）
- Higress AI 网关介绍：<https://higress.cn/en/ai-gateway>
- Gateway API Inference Extension 实现列表：<https://gateway-api-inference-extension.sigs.k8s.io/implementations/gateways/>
- LiteLLM 文档：<https://docs.litellm.ai/>
