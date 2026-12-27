# Agent 运行时

[English](README.md) · **简体中文**

约 1450 行 FastAPI，说的是 OpenAI chat-completions 线格式 —— 任何客户端（飞书、Cherry Studio、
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
   │  历史：已存会话（X-Session-Id），或客户端随请求发来的 messages
   │  规划调用 ── 把工具交给模型，模型自己判断要不要搜
   │  （可选）一次 Tavily 搜索，取前 3 条 —— 只执行第一个工具调用
   │  回答调用 ── 流式，并向网关要 usage
   └─ SSE：思考增量 → 正文增量 → [DONE]
```

token 用量（规划 + 回答）在非流式响应的 `usage` 里返回，两种模式都会写进用量日志。

## 会话

| 客户端发什么 | 用哪份历史 | 是否存储 |
|---|---|---|
| 完整 `messages`，不带头（Chatbox、Cherry Studio） | 客户端发来的对话 | 存，用新生成的 ID |
| `X-Session-Id: <id>` + 只发最新一条 | 服务端按 `<id>` 存的会话 | 存，用 `<id>` |

每个响应都带 `X-Session-Id`，客户端从第二轮起就可以换成更省的第二种方式。搜索结果只进回答调用，
不写进会话，所以之后的回合不会一直为它付费。上游失败的回合不存储。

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
    max_search_rounds: 1        # 目前不生效：上限在代码里固定为 1，见下文
    tools: [tavily_search]
    system_prompt: |
      仅当需要实时信息时搜索，常识直接回答。
```

环境变量：`DATABASE_URL`、`LITELLM_API_BASE`、`LITELLM_API_KEY`、`TAVILY_API_KEY`、
`ADMIN_TOKEN`、`DEFAULT_LLM_MODEL`、`USE_REASONING`、`CORS_ORIGINS`、`LOG_LEVEL`。

## 管理后台

`/admin` 是一个内置页面，打开时弹窗输入 `ADMIN_TOKEN`，之后的请求带 `X-Admin-Token` 头。

| 标签页 | 能做什么 |
|---|---|
| Agent | 列表、编辑（名称、描述、Prompt、模型、温度、搜索开关、Tavily Key）、新建、删除 |
| 在线测试 | 选一个 Agent 直接对话 |
| 工具 | 查看可用工具（目前只有 `tavily_search`） |
| 统计 | 总请求数、近 24 小时请求数、请求最多的 5 个 Agent；没有数据库时只显示运行模式。token 用量在 `usage_logs` 表里，页面上还没有展示 |

保存会改写 `agents.yaml`，只影响当前这个进程能看到的那份文件。多副本或容器重建时配置怎么保住，
见[现场交付手册](../10-playbooks/field-delivery.zh-CN.md)的阶段 3。

## 成本控制

| 手段 | 实际行为 |
|---|---|
| 模型决定是否搜索 | 规划调用把工具交给模型，常识问题不搜。Agent 没有配置工具时，规划调用整个跳过 |
| 每回合最多一次搜索 | 模型一次要求多个搜索，也只执行第一个（[ADR-002](../00-architecture/adr/002-single-search-cost-cap.zh-CN.md)）。上限写在代码里，`max_search_rounds` 字段目前不读 |
| 搜索结果条数 | 默认 3 条，模型最多可以要 5 条；每条只截取前 200 字进入 prompt |
| Tavily `basic` 深度 | 比 `advanced` 消耗的额度少，具体以 Tavily 的计费说明为准 |
| 搜索结果不进会话 | 只用于当回合的回答，之后的回合不会一直为它付费 |
| 会话压缩 | 只保留系统提示词和最近 10 轮 |

还没有做的：相同查询的缓存、按会话或按租户的预算。

## 文件

| 路径 | 行数 | 作用 |
|---|---|---|
| `main.py` | ~260 | 应用装配、CORS、OpenAI 兼容路由、SSE、会话头 |
| `core/agent.py` | ~310 | 规划调用、一次搜索、流式回答、思考/正文拆分 |
| `core/tools.py` | ~130 | 工具 schema 与分发（`tavily_search`） |
| `core/db.py` | ~200 | 会话、用量日志；无 `DATABASE_URL` 时降级内存 |
| `core/config.py` | ~115 | yaml 加载 + 热重载 |
| `core/feishu.py` | ~190 | **适配器**，尚未接入工具注册表 |
| `admin/api.py` | ~240 | 配置 CRUD，带 Token 校验 |

## 已知边界（是取舍，不是缺陷）

- 工具调用串行执行，暂不支持并行工具。
- Pod 重启后流式不可恢复（[ADR-001](../00-architecture/adr/001-stateless-runtime.zh-CN.md)）。
- 没有 tracing 集成；可观测性靠指标 + 网关日志（[网关指标](../30-deploy/gateway-metrics/README.zh-CN.md)）。
- 每回合最多一次搜索（[ADR-002](../00-architecture/adr/002-single-search-cost-cap.zh-CN.md)）。
- 飞书适配器（`core/feishu.py`）已存在，但还没有提供给模型调用。

## 测试

```bash
pip install -r 20-runtime/agent-platform/requirements.txt
python -m unittest discover -s 20-runtime/tests -v
```

用一个脚本化的上游代替网关，测试锁定了：规划调用、一次搜索上限、会话处理、用量统计和错误处理。CI 里会跑。
