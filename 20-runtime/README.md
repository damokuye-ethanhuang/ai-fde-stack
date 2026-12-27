# Agent runtime

**English** · [简体中文](README.zh-CN.md)

~1,450 lines of FastAPI that speak the OpenAI chat-completions wire format, so any client — Feishu,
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
   │  history: stored session (X-Session-Id) or the messages the client sent
   │  planning call   ── tools offered; the model decides: search or not
   │  (optional) one Tavily search, top 3 results — first tool call only
   │  answer call      ── streamed, usage requested from the gateway
   └─ SSE: reasoning deltas → content deltas → [DONE]
```

Token usage (planning + answer) is returned in the non-streaming response's `usage` and written to
the usage log in both modes.

## Sessions

| Client sends | History used | Stored |
|---|---|---|
| full `messages`, no header (Chatbox, Cherry Studio) | the client's transcript | yes, under a new id |
| `X-Session-Id: <id>` + only the latest message | the stored session for `<id>` | yes, under `<id>` |

Every response carries `X-Session-Id`, so a client can switch to the cheaper second mode after the
first turn. Search results feed the answer call only; they are not written into the session, so
later turns do not keep paying for them. A turn that fails upstream is not stored.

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
    max_search_rounds: 1        # not read today: the cap is fixed at 1 in code, see below
    tools: [tavily_search]
    system_prompt: |
      Search only when the answer depends on information that changes over time.
```

Environment: `DATABASE_URL`, `LITELLM_API_BASE`, `LITELLM_API_KEY`, `TAVILY_API_KEY`,
`ADMIN_TOKEN`, `DEFAULT_LLM_MODEL`, `USE_REASONING`, `CORS_ORIGINS`, `LOG_LEVEL`.

## Admin UI

`/admin` is a built-in page. It prompts for `ADMIN_TOKEN` once and sends it as `X-Admin-Token`.

| Tab | What it does |
|---|---|
| Agents | list, edit (name, description, prompt, model, temperature, search switch, Tavily key), create, delete |
| Test | chat with one agent |
| Tools | list available tools (only `tavily_search` today) |
| Stats | total requests, last 24 h, top 5 agents; without a database, only the run mode. Token usage is in the `usage_logs` table but not shown on the page yet |

A save rewrites `agents.yaml` as seen by this one process. How to keep configuration across replicas and
container recreation: stage 3 of the [field delivery playbook](../10-playbooks/field-delivery.md).

## Cost controls

| Control | Actual behaviour |
|---|---|
| The model decides whether to search | the planning call offers the tools; trivial questions skip search. An agent with no tools skips the planning call entirely |
| At most one search per turn | if the model asks for several, only the first runs ([ADR-002](../00-architecture/adr/002-single-search-cost-cap.md)). The cap is in code; `max_search_rounds` is not read today |
| Result count | 3 by default, up to 5 if the model asks; each result is cut to 200 characters in the prompt |
| Tavily `basic` depth | uses fewer credits than `advanced`; see Tavily's pricing for the exact rate |
| Search results stay out of the session | they feed that turn's answer only, so later turns do not keep paying for them |
| Session trimming | the system prompt plus the last 10 turns |

Not done yet: caching identical queries, per-session or per-tenant budgets.

## Files

| Path | Lines | Role |
|---|---|---|
| `main.py` | ~260 | app assembly, CORS, OpenAI-compatible routes, SSE, session header |
| `core/agent.py` | ~310 | planning call, one search, streamed answer, reasoning split |
| `core/tools.py` | ~130 | tool schemas + dispatch (`tavily_search`) |
| `core/db.py` | ~200 | sessions, usage log; degrades to memory without `DATABASE_URL` |
| `core/config.py` | ~115 | yaml load + hot reload |
| `core/feishu.py` | ~190 | **adapter**, not wired into the tool registry yet |
| `admin/api.py` | ~240 | config CRUD, token-gated |

## Known limits (on purpose)

- Tool calls run serially; no parallel tool execution yet.
- Streaming is not resumable across a pod restart ([ADR-001](../00-architecture/adr/001-stateless-runtime.md)).
- No tracing integration; observability is metrics + gateway logs
  ([gateway metrics](../30-deploy/gateway-metrics/README.md)).
- One search per turn ([ADR-002](../00-architecture/adr/002-single-search-cost-cap.md)).
- The Feishu adapter (`core/feishu.py`) exists but is not offered to the model yet.

## Tests

```bash
pip install -r 20-runtime/agent-platform/requirements.txt
python -m unittest discover -s 20-runtime/tests -v
```

A scripted upstream stands in for the gateway; the tests pin the planning call, the one-search cap,
session handling, usage accounting and error handling. They run in CI.
