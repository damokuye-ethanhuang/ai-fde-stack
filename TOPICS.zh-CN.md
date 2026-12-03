# 专题索引

[English](TOPICS.md) · **简体中文**

仓库里每一项积累都登记在这里 —— 一个专题一行，标明所属层和落点。新增专题 = 新增一行
**并且**新增一对文档（`X.zh-CN.md` + `X.md`）。

状态：`✅ 已写` · `🚧 进行中` · `📝 计划中`

| # | 专题 | 层 | 中文 | English | 状态 |
|---|---|---|---|---|---|
| 01 | AI 网关监控指标 | 30-deploy | [网关监控指标](30-deploy/gateway-metrics/README.zh-CN.md) | [gateway metrics](30-deploy/gateway-metrics/README.md) | ✅ |
| 02 | Agent 运行时设计（SSE、工具循环、会话） | 20-runtime | [运行时](20-runtime/README.zh-CN.md) | [runtime](20-runtime/README.md) | ✅ |
| 03 | 离线现场交付（离线包、K3s、检查清单） | 10-playbooks | [交付手册](10-playbooks/field-delivery.zh-CN.md) | [playbook](10-playbooks/field-delivery.md) | ✅ |
| 04 | 评测：把观点变成数字 | 40-evals | [评测](40-evals/README.zh-CN.md) | [evals](40-evals/README.md) | ✅ |
| 05 | Pod / 网络安全基线 | 30-deploy | [安全基线](30-deploy/security/baseline.zh-CN.md) | [baseline](30-deploy/security/baseline.md) | ✅ |
| 06 | 无状态运行时（为什么，以及代价） | 00-architecture | [ADR-001](00-architecture/adr/001-stateless-runtime.zh-CN.md) | [ADR-001](00-architecture/adr/001-stateless-runtime.md) | ✅ |
| 07 | 成本上限：每轮只搜一次 | 00-architecture | [ADR-002](00-architecture/adr/002-single-search-cost-cap.zh-CN.md) | [ADR-002](00-architecture/adr/002-single-search-cost-cap.md) | ✅ |
| 08 | 不用 LangGraph 的运行时 | 00-architecture | [ADR-003](00-architecture/adr/003-runtime-without-langgraph.zh-CN.md) | [ADR-003](00-architecture/adr/003-runtime-without-langgraph.md) | ✅ |
| 09 | LiteLLM 打点：指标进 metadata | 30-deploy | [打点](30-deploy/litellm-instrumentation/README.zh-CN.md) | [instrumentation](30-deploy/litellm-instrumentation/README.md) | ✅ |

## 待写清单

以下是我打算接着写的专题。列出来是为了让结构可见，不是承诺时间表。
文档对写完后再把行移到上面的表格里。

| 专题 | 预计落点 | 备注 |
|---|---|---|
| 端到端 TTFT/TPOT 测量 | 30-deploy/gateway-metrics | 网关 → 客户端，含代理缓冲问题（打点侧已由 09 覆盖） |
| Prompt / 上下文预算核算 | 20-runtime | 到底什么进了 prompt，以及 token 数为啥对不上 |
| 网关上的多租户 Key 隔离 | 30-deploy | 虚拟 Key、团队预算、泄露路径 |
| 无标准答案的 RAG 评测 | 40-evals | LLM-as-judge 的陷阱、样本量 |
| 模型切换升级手册 | 10-playbooks | 在网关层做灰度，而不是在应用层 |
| 故障模板：流式卡死 | 50-postmortems | 最常见的生产故障 |

## 怎么新增一个专题

1. 在上表加一行（两种语言列都填，状态 `📝`）。
2. 在对应层下建目录，写 `README.zh-CN.md` + `README.md`。
3. 写完了才把状态改成 `✅`。
