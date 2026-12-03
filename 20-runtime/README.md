# Agent runtime

**English** · [简体中文](README.zh-CN.md)

~1,400 lines of FastAPI that speak the OpenAI chat-completions wire format, so any client — Feishu,
Cherry Studio, an internal portal, `curl` — can use it without an SDK. Stateless by design
([ADR-001](../00-architecture/adr/001-stateless-runtime.md)), hand-rolled loop
([ADR-003](../00-architecture/adr/003-runtime-without-langgraph.md)).

## API surface

| Method | Path | Purpose |
|---|---|---|
| POST | `/v1/chat/completions` | chat, `stream: true` for SSE |
| GET | `/v1/models` | agents exposed as models (`web-search`, `manufacturing`, …) |
| GET | `/admin` | config UI (needs `X-Admin-Token`) |
| GET | `/admin/agents` … | CRUD over agent configs (needs `X-Admin-Token`) |
| GET | `/docs` | OpenAPI |
| GET | `/` | liveness/readiness target |

## One request, end to end

```
POST /v1/chat/completions {stream:true}
   │  load session messages (Postgres, by session_id)
   │  planning call   ── model decides: search or not
   │  (optional) one Tavily search, top 3 results
   │  answer call      ── streamed
   └─ SSE: reasoning deltas → content deltas → usage → [DONE]
```

The reasoning/content split is deliberate: clients can render a thinking block while the answer is
still being generated, and the block is closed when the answer starts — not when it ends, so answer
latency is never counted as "thinking time".

## Configuration

Agent definitions live in `agents.yaml` (`AGENT_CONFIG_PATH`, default `/app/config/agents.yaml`).
The file is re-read when its mtime or hash changes — no restart, no reload endpoint.

```yaml
agents:
  web-search:
    name: "Web Search Assistant"
    model: "deepseek-chat"
    temperature: 0.7
    max_tokens: 4096
    max_search_rounds: 1        # hard cost cap, see ADR-002
    tools: [tavily_search]
    system_prompt: |
      Search only when the answer depends on information that changes over time.
```

Environment: `DATABASE_URL`, `LITELLM_API_BASE`, `LITELLM_API_KEY`, `TAVILY_API_KEY`,
`ADMIN_TOKEN`, `DEFAULT_LLM_MODEL`, `USE_REASONING`, `CORS_ORIGINS`, `LOG_LEVEL`.

## Files

| Path | Lines | Role |
|---|---|---|
| `main.py` | ~230 | app assembly, CORS, OpenAI-compatible routes, SSE |
| `core/agent.py` | ~330 | the tool loop, streaming, reasoning split |
| `core/tools.py` | ~130 | tool schemas + dispatch (`tavily_search`, Feishu tools) |
| `core/db.py` | ~190 | sessions, usage log; degrades to memory without `DATABASE_URL` |
| `core/config.py` | ~115 | yaml load + hot reload |
| `core/feishu.py` | ~190 | **adapter** — one integration, not the product |
| `admin/api.py` | ~230 | config CRUD, token-gated |

## Known limits (on purpose)

- Tool calls run serially; no parallel tool execution yet.
- Streaming is not resumable across a pod restart ([ADR-001](../00-architecture/adr/001-stateless-runtime.md)).
- No tracing integration; observability is metrics + gateway logs
  ([gateway metrics](../30-deploy/gateway-metrics/README.md)).
- Single-turn search only ([ADR-002](../00-architecture/adr/002-single-search-cost-cap.md)).
