# Agent 运行时

[English](README.md) · **简体中文**

约 1400 行 FastAPI，说的是 OpenAI chat-completions 线格式 —— 任何客户端（飞书、Cherry Studio、
内部门户、`curl`）都不用 SDK 就能接。无状态设计
（[ADR-001](../00-architecture/adr/001-stateless-runtime.zh-CN.md)），自研循环
（[ADR-003](../00-architecture/adr/003-runtime-without-langgraph.zh-CN.md)）。

## 接口

| 方法 | 路径 | 用途 |
|---|---|---|
| POST | `/v1/chat/completions` | 对话，`stream: true` 走 SSE |
| GET | `/v1/models` | 把 agent 暴露成模型（`web-search`、`manufacturing`…） |
| GET | `/admin` | 配置界面（需要 `X-Admin-Token`） |
| GET | `/admin/agents` … | agent 配置增删改查（需要 `X-Admin-Token`） |
| GET | `/docs` | OpenAPI |
| GET | `/` | 存活/就绪探针目标 |

## 一次请求的完整路径

```
POST /v1/chat/completions {stream:true}
   │  按 session_id 从 Postgres 读会话
   │  规划调用 ── 模型自己判断要不要搜
   │  （可选）一次 Tavily 搜索，取前 3 条
   │  回答调用 ── 流式
   └─ SSE：思考增量 → 正文增量 → usage → [DONE]
```

思考/正文分段是刻意的：客户端可以在答案生成期间就渲染思考块，而且这个块在**答案开始时**关闭、
不是结束时关闭 —— 所以回答延迟永远不会被算进"思考时间"。

## 配置

Agent 定义在 `agents.yaml`（`AGENT_CONFIG_PATH`，默认 `/app/config/agents.yaml`），
文件 mtime 或 hash 变化即重载 —— 不重启，也没有 reload 接口。

```yaml
agents:
  web-search:
    name: "联网搜索助手"
    model: "deepseek-chat"
    temperature: 0.7
    max_tokens: 4096
    max_search_rounds: 1        # 成本硬上限，见 ADR-002
    tools: [tavily_search]
    system_prompt: |
      仅当需要实时信息时搜索，常识直接回答。
```

环境变量：`DATABASE_URL`、`LITELLM_API_BASE`、`LITELLM_API_KEY`、`TAVILY_API_KEY`、
`ADMIN_TOKEN`、`DEFAULT_LLM_MODEL`、`USE_REASONING`、`CORS_ORIGINS`、`LOG_LEVEL`。

## 文件

| 路径 | 行数 | 作用 |
|---|---|---|
| `main.py` | ~230 | 应用装配、CORS、OpenAI 兼容路由、SSE |
| `core/agent.py` | ~330 | 工具循环、流式、思考/正文拆分 |
| `core/tools.py` | ~130 | 工具 schema 与分发（`tavily_search`、飞书工具） |
| `core/db.py` | ~190 | 会话、用量日志；无 `DATABASE_URL` 时降级内存 |
| `core/config.py` | ~115 | yaml 加载 + 热重载 |
| `core/feishu.py` | ~190 | **适配器** —— 一种集成，不是产品本身 |
| `admin/api.py` | ~230 | 配置 CRUD，带 Token 校验 |

## 已知边界（是取舍，不是缺陷）

- 工具调用串行执行，暂不支持并行工具。
- Pod 重启后流式不可恢复（[ADR-001](../00-architecture/adr/001-stateless-runtime.zh-CN.md)）。
- 没有 tracing 集成；可观测性靠指标 + 网关日志（[网关指标](../30-deploy/gateway-metrics/README.zh-CN.md)）。
- 只支持单轮搜索（[ADR-002](../00-architecture/adr/002-single-search-cost-cap.zh-CN.md)）。
