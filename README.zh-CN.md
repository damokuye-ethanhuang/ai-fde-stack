# AI FDE Stack

[English](README.md) · **简体中文**

[![ci](https://github.com/damokuye-ethanhuang/ai-fde-stack/actions/workflows/ci.yml/badge.svg)](https://github.com/damokuye-ethanhuang/ai-fde-stack/actions/workflows/ci.yml)
![license](https://img.shields.io/badge/license-Apache--2.0-blue)

全栈 AI 的工程笔记 —— 从模型接入到账单。每个主题只回答三个问题：**怎么选、怎么量、哪里会坏。**

不是框架，不是 demo，不是厂商稿。内容来自交付现场：内网、两台节点的集群、别人的网关，
以及评审会上那句"一次对话到底多少钱"。

> 状态：笔记 **v0.2**（运行时镜像单独编版本，当前 `2.1.1`）—— 运行时与交付层可运行、有 CI 验证；知识库按主题生长，统一收在
> **[TOPICS.md](TOPICS.md)** 里。

---

## 八层栈

| 层 | 这一层回答什么 | 已发布 | 接下来 |
|---|---|---|---|
| **L1 模型与推理** | 选哪个模型、怎么部署、上下文与缓存到底多贵 | — | 推理引擎、上下文经济学 |
| **L2 网关与路由** | 多模型接入、配额、热切换、打点 | [打点](30-deploy/litellm-instrumentation/README.zh-CN.md) | 多租户 Key、canary 切换 |
| **L3 可观测与指标** | 量什么、怎么算、什么时候该叫人 | [网关指标](30-deploy/gateway-metrics/README.zh-CN.md) | 端到端 TTFT、告警清单 |
| **L4 Agent 与编排** | 工具循环、记忆、状态、MCP | [运行时](20-runtime/README.zh-CN.md) · [ADR-001](00-architecture/adr/001-stateless-runtime.zh-CN.md) · [ADR-002](00-architecture/adr/002-single-search-cost-cap.zh-CN.md) · [ADR-003](00-architecture/adr/003-runtime-without-langgraph.zh-CN.md) | prompt 预算、MCP 权限 |
| **L5 数据与检索** | 切分、召回、向量库、新鲜度 | — | RAG 召回测量、向量库选型 |
| **L6 评测与质量** | 把"感觉"变成数字 | [评测](40-evals/README.zh-CN.md) | judge 偏差、回归集维护 |
| **L7 交付与安全** | 离线安装、K8s、基线、升级 | [交付手册](10-playbooks/field-delivery.zh-CN.md) · [安全基线](30-deploy/security/baseline.zh-CN.md) | 离线升级、故障复盘 |
| **L8 成本与组织** | 一次对话多少钱、怎么证明价值 | — | 单位成本、POC→生产 |

完整目录（含待写清单）：**[TOPICS.md](TOPICS.md)**。

## 三个入口

- **想量指标** —— 从[网关指标](30-deploy/gateway-metrics/README.zh-CN.md)开始：十个指标、SQL，
  以及这类看板骗人的五种方式。再看[打点](30-deploy/litellm-instrumentation/README.zh-CN.md)：
  提示词不落盘时，哪些指标会悄悄消失。
- **想跑起来** —— 一个不带框架锁定的、OpenAI 兼容的 Agent 运行时：

  ```bash
  cp .env.example .env      # LITELLM_API_BASE / LITELLM_API_KEY / ADMIN_TOKEN
  docker compose up -d --build
  curl -s localhost:8000/v1/models | jq '.data[].id'
  ```

- **要交付** —— [现场交付手册](10-playbooks/field-delivery.zh-CN.md)：离线包、双节点 K3s，
  以及凌晨两点会翻的那份清单。

## 参考实现

`00-architecture` 到 `50-postmortems` 是 L4、L7 的**可运行样例** —— 一个无状态运行时、它的部署
路径，以及围着它的度量：

| 目录 | 是什么 |
|---|---|
| [`00-architecture/`](00-architecture/README.zh-CN.md) | ADR：只记决策，不记代码 |
| [`10-playbooks/`](10-playbooks/README.zh-CN.md) | 现场交付手册与清单 |
| [`20-runtime/`](20-runtime/README.zh-CN.md) | FastAPI 运行时：SSE、工具调用、无状态会话 |
| [`30-deploy/`](30-deploy/README.zh-CN.md) | Compose、Helm、K3s、安全基线、网关指标 |
| [`40-evals/`](40-evals/README.zh-CN.md) | 评测用例与零依赖运行器 |
| [`50-postmortems/`](50-postmortems/README.zh-CN.md) | 故障复盘与模板 |
| [`60-maas-platform/`](60-maas-platform/README.zh-CN.md) | MaaS 平台设计：架构、接口、发布、推理容量、治理（只有设计） |

**主题不必有代码**：索引和笔记才是产品，样例只是"这些笔记在真实部署里活下来了"的证据。

## 内容怎么长

1. 主题先进 [TOPICS.md](TOPICS.md)，状态 `📝 planned` —— 让结构先可见。
2. 按所属层写成中英一对。
3. 写完再把状态翻成 `✅ written`。

最要紧的一条：**索引先行**。没有索引行就新建目录，是知识库变成杂物抽屉的开始。

## 写作原则

- **数字优先** —— "p95 降了 40%"，不是"快了很多"。
- **说明代价** —— 每个选择都有成本；只讲好处的笔记是营销。
- **命令可直接复制**，占位符一眼能看出来。
- **不写客户名、IP、密钥** —— 正文、截图、日志里都不写。

## 语言策略

每篇文档成对存在：`X.md`（英文，契约）+ `X.zh-CN.md`（中文，解释），第 3 行是语言切换。
规则见 [CONTRIBUTING.md](CONTRIBUTING.zh-CN.md)。

## 许可

[Apache-2.0](LICENSE) —— 含专利授权，企业法务真正会问的那一条。
