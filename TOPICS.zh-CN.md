# 主题索引

[English](TOPICS.md) · **简体中文**

这个仓库关于全栈 AI 的全部积累，一个主题一行，按所属层分组。一行就是一份承诺：要么中英文档都已
存在，要么明确标成待写。

状态图例：`✅ 已完成` · `🚧 进行中` · `📝 计划中`

跳转：[L1](#l1-模型与推理) · [L2](#l2-网关与路由) · [L3](#l3-可观测与指标) · [L4](#l4-agent-与编排) · [L5](#l5-数据与检索) · [L6](#l6-评测与质量) · [L7](#l7-交付与安全) · [L8](#l8-成本与组织)

## L1 模型与推理

选模型与跑模型：能力、单位成本、上下文窗口、缓存、量化。

| # | 主题 | 文档 | 状态 |
|---|---|---|---|
| L1-01 | 推理引擎：vLLM 与 SGLang，以及哪些数字可以横向比 | — | 📝 |
| L1-02 | 上下文长度、缓存与真实的月度账单 | — | 📝 |

## L2 网关与路由

一个端点接多个模型：虚拟 Key、路由、回退、配额，以及让这一切可审计的遥测。

| # | 主题 | 文档 | 状态 |
|---|---|---|---|
| L2-01 | LiteLLM 打点：把指标送进 metadata | [中文](30-deploy/litellm-instrumentation/README.zh-CN.md) · [EN](30-deploy/litellm-instrumentation/README.md) | ✅ |
| L2-02 | 多租户 Key、配额与它们的泄漏路径 | — | 📝 |
| L2-03 | 在网关后面热切换模型（canary，而不是一刀切） | — | 📝 |
| L2-04 | 把 LiteLLM 部署成内网高可用网关（私有 CCE、RDS、Redis、ELB） | [中文](30-deploy/litellm-ha/README.zh-CN.md) · [EN](30-deploy/litellm-ha/README.md) | ✅ |
| L2-05 | 网关入口：Ingress 与 Envoy Gateway，以及响应头白名单 | [中文](30-deploy/envoy-gateway/README.zh-CN.md) · [EN](30-deploy/envoy-gateway/README.md) | ✅ |
| L2-06 | MaaS 平台设计：分层与接口、模型发布、推理容量、多租户治理 | [中文](60-maas-platform/README.zh-CN.md) · [EN](60-maas-platform/README.md) | ✅ |

## L3 可观测与指标

量什么、每个数字怎么定义、以及哪些值得半夜叫人。

| # | 主题 | 文档 | 状态 |
|---|---|---|---|
| L3-01 | AI 网关监控指标：指标体系、SQL 与骗人的地方 | [中文](30-deploy/gateway-metrics/README.zh-CN.md) · [EN](30-deploy/gateway-metrics/README.md) | ✅ |
| L3-02 | 首 token 是三个不同的数字（端到端 TTFT/TPOT） | [中文](30-deploy/latency/README.zh-CN.md) · [EN](30-deploy/latency/README.md) | ✅ |
| L3-03 | 告警清单：哪些指标配得上一次电话 | — | 📝 |

## L4 Agent 与编排

循环、状态、工具：怎么做一个凌晨两点还能调试的 Agent。

| # | 主题 | 文档 | 状态 |
|---|---|---|---|
| L4-01 | Agent 运行时：SSE 流式、工具循环、无状态会话 | [中文](20-runtime/README.zh-CN.md) · [EN](20-runtime/README.md) | ✅ |
| L4-02 | ADR：无状态运行时 —— 为什么，以及代价 | [中文](00-architecture/adr/001-stateless-runtime.zh-CN.md) · [EN](00-architecture/adr/001-stateless-runtime.md) | ✅ |
| L4-03 | ADR：一回合只搜一次 —— 硬性成本上限 | [中文](00-architecture/adr/002-single-search-cost-cap.zh-CN.md) · [EN](00-architecture/adr/002-single-search-cost-cap.md) | ✅ |
| L4-04 | ADR：手写工具循环，而不是 LangGraph | [中文](00-architecture/adr/003-runtime-without-langgraph.zh-CN.md) · [EN](00-architecture/adr/003-runtime-without-langgraph.md) | ✅ |
| L4-05 | Prompt 与上下文核算：为什么 token 数总是对不上 | — | 📝 |
| L4-06 | MCP 工具：没人写下来的那套权限模型 | — | 📝 |

## L5 数据与检索

把正确的上下文送进窗口：切分、召回、向量库、新鲜度。

| # | 主题 | 文档 | 状态 |
|---|---|---|---|
| L5-01 | RAG 切分，以及没有标准答案时怎么量召回 | — | 📝 |
| L5-02 | 向量库选型：pgvector vs Qdrant vs Milvus | — | 📝 |

## L6 评测与质量

把"感觉"变成数字，并让这些数字不变质。

| # | 主题 | 文档 | 状态 |
|---|---|---|---|
| L6-01 | 评测：零依赖运行器与基线用例集 | [中文](40-evals/README.zh-CN.md) · [EN](40-evals/README.md) | ✅ |
| L6-02 | LLM-as-judge：偏差、样本量，以及什么时候不该信它 | — | 📝 |
| L6-03 | 不会腐烂的回归集 | — | 📝 |

## L7 交付与安全

把系统送进客户网络并让它活下去：离线包、K8s、基线、升级。

| # | 主题 | 文档 | 状态 |
|---|---|---|---|
| L7-01 | 离线现场交付：离线包、K3s、清单 | [中文](10-playbooks/field-delivery.zh-CN.md) · [EN](10-playbooks/field-delivery.md) | ✅ |
| L7-02 | Pod 与网络安全基线 | [中文](30-deploy/security/baseline.zh-CN.md) · [EN](30-deploy/security/baseline.md) | ✅ |
| L7-03 | 气隙环境下的不停机升级 | — | 📝 |
| L7-04 | 复盘：流式响应卡在半路 | — | 📝 |
| L7-05 | 在客户内网 K8s 上部署容器化应用：事前准备、三种方案与推荐（以 LiteLLM 为例） | [中文](30-deploy/airgap-delivery/README.zh-CN.md) · [EN](30-deploy/airgap-delivery/README.md) | ✅ |

## L8 成本与组织

决定项目能不能活下来的问题：单位成本、采用率、价值证明。

| # | 主题 | 文档 | 状态 |
|---|---|---|---|
| L8-01 | 一次对话到底多少钱（以及怎么把它说出口） | — | 📝 |
| L8-02 | 从 POC 到生产：90 天 | — | 📝 |

## 怎么加一个主题

1. 在对应层下面加一行，状态 `📝` —— 这个文件和 `TOPICS.zh-CN.md` 都要加。
2. 写成一对文档（`X.md` + `X.zh-CN.md`），目录随缘，**主题不必有代码**。
3. 两个文件里的状态一起改成 `✅`。

一个主题如果一层装不下，就拆开，而不是挪位置：一行同时回答两个问题的主题，通常两个都答不好。
