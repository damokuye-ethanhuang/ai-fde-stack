# AI FDE Stack

[English](README.md) · **简体中文**

[![ci](https://github.com/damokuye-ethanhuang/ai-fde-stack/actions/workflows/ci.yml/badge.svg)](https://github.com/damokuye-ethanhuang/ai-fde-stack/actions/workflows/ci.yml)
![license](https://img.shields.io/badge/license-Apache--2.0-blue)

一个**面向交付**的企业 AI 参考栈 —— 不是用来演示的，是用来在客户内网跑起来的。

多数开源 Agent 项目默认你有云账号、有公网、坐在自己电脑前。这个项目假设的正好相反：
客户私有网络、离线两节点集群、你控制不了的模型网关，以及评审会上一句
"一轮对话到底花多少钱？"

> 状态：**v0.1（未到 1.0）** —— 运行时与本地部署路径已验证；评测集与故障复盘是骨架，欢迎往里填。

---

## 15 分钟跑起来

```bash
cp .env.example .env        # 填 LITELLM_API_BASE / LITELLM_API_KEY / ADMIN_TOKEN
docker compose up -d --build
curl -s localhost:8000/v1/models | jq '.data[].id'
open http://localhost:8000/docs
```

不需要云账号、不需要 K8s、不需要本地 Python 环境。Postgres 在同一个 compose 里起。
`bash scripts/deploy-local.sh` 等价于上面这些再加一次冒烟测试，CI 跑的就是它。

Kubernetes（离线两节点 K3s）：见 [30-deploy/](30-deploy/README.zh-CN.md)。

---

## 这个仓库是什么

一个 **OpenAI 兼容的 Agent 运行时**，以及让交付活下来的周边：

| 层 | 内容 | 为什么重要 |
|---|---|---|
| [`00-architecture/`](00-architecture/README.zh-CN.md) | ADR：记录决策，而不是代码 | 别人真正能学走的部分 |
| [`10-playbooks/`](10-playbooks/README.zh-CN.md) | 现场交付手册 + 检查清单 | 凌晨两点在客户现场要翻的东西 |
| [`20-runtime/`](20-runtime/README.zh-CN.md) | FastAPI 运行时：SSE、工具调用、无状态会话 | 约 1500 行，不绑定框架 |
| [`30-deploy/`](30-deploy/README.zh-CN.md) | Compose、Helm、K3s、安全基线、**网关指标** | 交付本质是部署问题 |
| [`40-evals/`](40-evals/README.zh-CN.md) | 评测用例 + 零依赖运行器 | 把观点变成数字 |
| [`50-postmortems/`](50-postmortems/README.zh-CN.md) | 匿名化的故障复盘 | 最贵的内容 |

## 这个仓库不是什么

- 不是框架：没有插件 API 要学，也没有 breaking change 要跟。
- 不是平台：没有多租户控制面、计费、SSO。
- 不绑定厂商：飞书只是**一个适配器**，不是产品本身。

---

## 塑造它的五个决策

每个都有一篇 ADR —— 先读 ADR，再读代码。

1. **无状态运行时** —— 会话存 Postgres，副本水平扩展不需要粘性会话。（[ADR-001](00-architecture/adr/001-stateless-runtime.zh-CN.md)）
2. **成本硬上限** —— 每轮最多搜一次、只取三条结果。（[ADR-002](00-architecture/adr/002-single-search-cost-cap.zh-CN.md)）
3. **自研工具循环，不用 LangGraph** —— 200 行能调试的代码，胜过一张调不动的图。（[ADR-003](00-architecture/adr/003-runtime-without-langgraph.zh-CN.md)）
4. **先流式输出思考块，再输出正文** —— 客户端要的是进展感，不是转圈。
5. **第一天就有 Pod 安全基线** —— 只读根文件系统、丢弃全部 capability、非 root：
   决定企业交付成败的是安全评审，不是选哪个模型。

---

## 专题索引

我做过的所有全栈 AI 积累 —— 包括 AI 网关监控指标、运行时设计、离线交付、评测 ——
都收录在 **[TOPICS.zh-CN.md](TOPICS.zh-CN.md)**（English: [TOPICS.md](TOPICS.md)）。
新增内容先加索引行，再加目录。这条规矩是"框架"和"杂物抽屉"的唯一区别。

---

## 语言约定

每篇文档成对出现：`X.zh-CN.md`（简体中文）与 `X.md`（English），第 3 行放语言切换。见 [CONTRIBUTING.md](CONTRIBUTING.md)。

## 许可

[Apache-2.0](LICENSE) —— 含专利授权，这是企业法务真正会问的那一条。
