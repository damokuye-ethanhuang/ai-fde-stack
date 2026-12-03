# LiteLLM instrumentation: getting metrics into metadata

**English** · [简体中文](README.zh-CN.md)

The gateway can only report what it stores. The moment a customer asks you to stop writing prompts to
disk — and in an enterprise delivery, they will — a whole class of metrics disappears from
`LiteLLM_SpendLogs`, because those fields used to live inside the request body.

This page is the scheme I use: keep prompt logging off, and still get thinking effort, thinking
on/off, streaming on/off, agent phase, image counts and client identity into a queryable column.

Verified against the shipped source of LiteLLM **1.106.x** (`proxy/spend_tracking/spend_tracking_utils.py`,
`proxy/_types.py`); the same mechanisms exist in 1.9x, but ≥1.106 adds a metadata filter you must not
forget (pitfall 8).

## What survives `store_prompts_in_spend_logs: false`

Set in `general_settings` (or the environment variable `STORE_PROMPTS_IN_SPEND_LOGS`). When it is not
`true`, the spend-log writer redacts or drops the payload fields:

| Field | With prompts stored | With prompts off |
|---|---|---|
| `proxy_server_request` (request body) | full JSON body | **not written** |
| `messages`, `response` | JSON | `{}` |
| `metadata.guardrail_information` prompt fields | kept | redacted |
| `metadata.error_information.error_message` / `traceback` | verbose | prompt-like fragments redacted |

What you keep, because it comes from columns or provider `usage`, not the body:

- `request_id, call_type, api_key, spend, total_tokens, prompt_tokens, completion_tokens`
- `startTime, endTime, completionStartTime, request_duration_ms, model, model_group, status`
- `metadata.usage_object` (provider usage, incl. `prompt_tokens_details.cached_tokens`)
- `metadata.additional_usage_values` (provider-specific usage such as cache tokens)
- `metadata.attempted_retries`, `metadata.max_retries` (retry rate without prompts)
- `metadata.error_information` (class / code / message), `metadata.cost_breakdown`
- `request_tags`, `user`, `team_id`, `end_user`

Everything else — **`stream`, `reasoning_effort`, `thinking`, `tools`, image parts** — is gone. Those
are the fields to emit.

## The only sanctioned escape hatch: `spend_logs_metadata`

`LiteLLM_SpendLogs.metadata` is not "whatever you passed". The writer filters it against a typed
allowlist (`SpendLogsMetadata` in `litellm/proxy/_types.py`), so arbitrary keys are silently dropped.
The allowlist has exactly one open slot:

```python
spend_logs_metadata: Optional[dict]  # special param to log k,v pairs to spendlogs for a call
```

Put your custom keys there and they are stored as JSON under `metadata->'spend_logs_metadata'`.

## Three ways to send it

**1. JSON body (recommended, no gateway change)**

`ProxyChatCompletionRequest` accepts a `metadata` object, so any client that can add a body field can
send it:

```json
{
  "model": "my-agent",
  "messages": [{"role": "user", "content": "hi"}],
  "stream": true,
  "user": "u-1234",
  "metadata": {
    "tags": ["search-agent", "prod"],
    "spend_logs_metadata": {
      "stream": true,
      "agent": "search-agent",
      "phase": "answer",
      "reasoning_effort": "high",
      "thinking_enabled": true
    }
  }
}
```

**2. From the Python SDK** — the same object, via `extra_body`:

```python
client.chat.completions.create(
    model="my-agent", messages=[...], stream=True,
    extra_body={"metadata": {"spend_logs_metadata": {"stream": True, "phase": "answer"}}},
)
```

**3. When you cannot touch the client** — enrich in a gateway callback (`async_pre_call_hook`):

```python
from litellm.integrations.custom_logger import CustomLogger

class Instrumentation(CustomLogger):
    async def async_pre_call_hook(self, user_api_key_dict, cache, data, call_type):
        if call_type not in ("completion", "acompletion"):
            return data
        meta = data.setdefault("metadata", {}).setdefault("spend_logs_metadata", {})
        meta.setdefault("stream", bool(data.get("stream")))
        # OpenAI-style reasoning control, or Anthropic thinking budget
        if "reasoning_effort" in data:
            meta.setdefault("reasoning_effort", data["reasoning_effort"])
        thinking = data.get("thinking")
        if isinstance(thinking, dict):
            meta.setdefault("thinking_enabled", thinking.get("type") == "enabled")
            meta.setdefault("thinking_budget_tokens", thinking.get("budget_tokens"))
        return data

proxy_handler_instance = Instrumentation()
```

Register it as a proxy callback, then confirm with the verification query below — hook names and the
exact `call_type` values differ between releases, so check against your version.

## Recommended schema

Keep these names stable; every dashboard and every later question depends on them.

| Key | Type | Why |
|---|---|---|
| `stream` | bool | the only reliable stream flag when prompts are off |
| `agent` | str | which agent/product line served the request |
| `phase` | str | `planning` vs `answer` — one user turn is two calls |
| `reasoning_effort` | str | `off`/`low`/`medium`/`high`/`max`, as sent |
| `thinking_enabled` | bool | the on/off switch, independent of effort |
| `thinking_budget_tokens` | int | Anthropic-style `thinking.budget_tokens` |
| `client` | str | caller identity when a key is shared |
| `image_count` | int | 0 for text turns; survives prompt-off |
| `tool_count` | int | tools offered; separates tool-heavy traffic |
| `stream_usage` | bool | whether `include_usage` was requested |

Rules: **flat, small, no PII.** A few dozen bytes per row, never a prompt fragment, never a user name
you would not put in a log.

## Query cookbook

```sql
-- stream vs non-stream, with the thinking switch, without reading any prompts
SELECT COALESCE(metadata->'spend_logs_metadata'->>'stream', 'unknown') AS stream,
       COALESCE(metadata->'spend_logs_metadata'->>'thinking_enabled', 'unknown') AS thinking,
       COUNT(*) AS calls,
       ROUND(AVG(request_duration_ms)::numeric) AS avg_ms
FROM "LiteLLM_SpendLogs"
WHERE "startTime" > now() - interval '24 hours'
GROUP BY 1, 2 ORDER BY calls DESC;
```

```sql
-- cost per reasoning effort, the question every model owner asks
SELECT metadata->'spend_logs_metadata'->>'reasoning_effort' AS effort,
       COUNT(*) AS calls,
       ROUND(SUM(spend)::numeric, 2) AS usd,
       ROUND(AVG(completion_tokens)::numeric) AS avg_out_tokens
FROM "LiteLLM_SpendLogs"
WHERE "startTime" > now() - interval '7 days'
  AND metadata->'spend_logs_metadata' ? 'reasoning_effort'
GROUP BY 1 ORDER BY usd DESC;
```

```sql
-- planning vs answer phase: is the cheap call really cheap?
SELECT metadata->'spend_logs_metadata'->>'phase' AS phase,
       COUNT(*) AS calls, ROUND(SUM(spend)::numeric, 2) AS usd,
       ROUND(AVG(prompt_tokens)::numeric) AS avg_in,
       ROUND(AVG(completion_tokens)::numeric) AS avg_out
FROM "LiteLLM_SpendLogs"
WHERE "startTime" > now() - interval '24 hours'
GROUP BY 1;
```

Grafana: use `${var:sqlstring}` over
`SELECT DISTINCT metadata->'spend_logs_metadata'->>'agent' FROM "LiteLLM_SpendLogs"` so panels can
be filtered by agent without any app change.

## Verification (do this before trusting a panel)

```sql
SELECT request_id,
       metadata->'spend_logs_metadata' AS custom,
       (proxy_server_request IS NULL OR proxy_server_request = '{}'::jsonb) AS prompts_off
FROM "LiteLLM_SpendLogs"
ORDER BY "startTime" DESC LIMIT 5;
```

If `custom` is `null` while the client sends `metadata.spend_logs_metadata`, the field never reached
the logger — check that the client uses `metadata` (not a top-level key), and that no callback
overwrites `data["metadata"]`.

## Pitfalls

1. **Top-level keys are dropped.** `{"agent": "x"}` in the body is not logged; only
   `metadata.spend_logs_metadata` is.
2. **`metadata` must be a dict.** The proxy normalises a non-dict to `{}` before use; a JSON string
   silently becomes empty.
3. **Tags are a separate field.** `request_tags` comes from `metadata.tags` or the `x-litellm-tags`
   header, not from `spend_logs_metadata`.
4. **Retries multiply rows.** `attempted_retries` is logged; join by `request_id` before counting user
   requests.
5. **Stream detection fallback is a heuristic.** Without `stream` in metadata, `completionStartTime`
   earlier than `endTime` usually means streaming — do not build an alert on it.
6. **Metadata is per call, not per turn.** An agent turn is two rows with the same `request_id`-family;
   set `phase` explicitly or you will double-count.
7. **Version drift.** The allowlist and hook signatures move between LiteLLM releases; re-run the
   verification query after every upgrade.
8. **≥1.106 can filter your keys out.** `general_settings.spend_logs_metadata_fields` accepts
   `include` or `exclude` over the `SpendLogsMetadata` field names. An `include` list that forgets
   `spend_logs_metadata` drops everything this page does — only `status` and `cold_storage_object_key`
   are always kept. If instrumentation suddenly stops after a config change, read that setting first.
