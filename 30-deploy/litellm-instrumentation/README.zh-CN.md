# LiteLLM 打点：把指标送进 metadata

[English](README.md) · **简体中文**

网关只能报出它存下来的东西。客户一旦要求"提示词不要落盘"——企业交付里迟早会提——`LiteLLM_SpendLogs`
里就会消失一整类指标，因为它们原本藏在请求体里。

这一页是我在用的方案：**保持提示词不落盘，同时照样拿到思考强度、思考开关、流式开关、Agent 阶段、
图片数、客户身份**，并且都能用 SQL 查。

本页已按 LiteLLM **1.106.x** 的实际源码核对过（`proxy/spend_tracking/spend_tracking_utils.py`、
`proxy/_types.py`）；1.9x 存在同样的机制，但 ≥1.106 多了一层 metadata 过滤，别忘了（见坑 8）。

## 关掉落盘后还剩什么

在 `general_settings` 里设 `store_prompts_in_spend_logs`（或环境变量 `STORE_PROMPTS_IN_SPEND_LOGS`）。
只要它不是 `true`，写库时就会删改这些字段：

| 字段 | 落盘开启 | 落盘关闭 |
|---|---|---|
| `proxy_server_request`（请求体） | 完整 JSON | **不写** |
| `messages`、`response` | JSON | `{}` |
| `metadata.guardrail_information` 里的提示词字段 | 保留 | 打码 |
| `metadata.error_information.error_message` / `traceback` | 详细 | 提示词片段被打码 |

**能留下**的（来自列或厂商 usage，不来自请求体）：

- `request_id, call_type, api_key, spend, total_tokens, prompt_tokens, completion_tokens`
- `startTime, endTime, completionStartTime, request_duration_ms, model, model_group, status`
- `metadata.usage_object`（厂商 usage，含 `prompt_tokens_details.cached_tokens`）
- `metadata.additional_usage_values`（厂商特有的 usage，例如缓存 token）
- `metadata.attempted_retries`、`metadata.max_retries`（不靠提示词也能算重试率）
- `metadata.error_information`（class / code / message）、`metadata.cost_breakdown`
- `request_tags`、`user`、`team_id`、`end_user`

**消失**的正是要补的：`stream`、`reasoning_effort`、`thinking`、`tools`、图片片段。

## 唯一的合法出口：`spend_logs_metadata`

`LiteLLM_SpendLogs.metadata` 不是"你传什么就存什么"。写库时它会按 `SpendLogsMetadata`
（`litellm/proxy/_types.py`）这个白名单过滤，**未声明的键会被静默丢弃**。这个白名单里只开了一个口子：

```python
spend_logs_metadata: Optional[dict]  # special param to log k,v pairs to spendlogs for a call
```

自定义键放进它，就会以 JSON 形式落在 `metadata->'spend_logs_metadata'`。

## 三种送法

**1. JSON 请求体（推荐，不用改网关）**

`ProxyChatCompletionRequest` 接受 `metadata` 对象，任何能加请求体字段的客户端都能送：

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

**2. Python SDK** —— 同一个对象，走 `extra_body`：

```python
client.chat.completions.create(
    model="my-agent", messages=[...], stream=True,
    extra_body={"metadata": {"spend_logs_metadata": {"stream": True, "phase": "answer"}}},
)
```

**3. 改不了客户端时** —— 在网关回调里补（`async_pre_call_hook`）：

```python
from litellm.integrations.custom_logger import CustomLogger

class Instrumentation(CustomLogger):
    async def async_pre_call_hook(self, user_api_key_dict, cache, data, call_type):
        if call_type not in ("completion", "acompletion"):
            return data
        meta = data.setdefault("metadata", {}).setdefault("spend_logs_metadata", {})
        meta.setdefault("stream", bool(data.get("stream")))
        if "reasoning_effort" in data:
            meta.setdefault("reasoning_effort", data["reasoning_effort"])
        thinking = data.get("thinking")
        if isinstance(thinking, dict):
            meta.setdefault("thinking_enabled", thinking.get("type") == "enabled")
            meta.setdefault("thinking_budget_tokens", thinking.get("budget_tokens"))
        return data

proxy_handler_instance = Instrumentation()
```

注册成 proxy callback 即可。**hook 名字和 `call_type` 取值在不同 LiteLLM 版本间会变**，
落地前用下面的验证查询确认一遍。

## 建议的字段约定

名字要稳定 —— 每个面板、以后每个追问都依赖它。

| 键 | 类型 | 为什么 |
|---|---|---|
| `stream` | bool | 提示词不落盘时唯一的可靠流式标记 |
| `agent` | str | 哪条 Agent / 产品线 |
| `phase` | str | `planning` 还是 `answer` —— 一个用户轮次是两次调用 |
| `reasoning_effort` | str | `off`/`low`/`medium`/`high`/`max`，按实传值 |
| `thinking_enabled` | bool | 思考开关，独立于强度 |
| `thinking_budget_tokens` | int | Anthropic 式 `thinking.budget_tokens` |
| `client` | str | 共用 Key 时的调用方身份 |
| `image_count` | int | 纯文本轮次为 0；不落盘也能留 |
| `tool_count` | int | 提供了多少工具，区分工具密集型流量 |
| `stream_usage` | bool | 是否请求了 `include_usage` |

规矩：**扁平、小、无 PII**。每行几十字节，绝不塞提示词片段，也不写进日志里不该出现的用户名。

## 查询速查

```sql
-- 流式/非流式 × 思考开关，完全不碰提示词
SELECT COALESCE(metadata->'spend_logs_metadata'->>'stream', 'unknown') AS stream,
       COALESCE(metadata->'spend_logs_metadata'->>'thinking_enabled', 'unknown') AS thinking,
       COUNT(*) AS calls,
       ROUND(AVG(request_duration_ms)::numeric) AS avg_ms
FROM "LiteLLM_SpendLogs"
WHERE "startTime" > now() - interval '24 hours'
GROUP BY 1, 2 ORDER BY calls DESC;
```

```sql
-- 每种思考强度花了多少钱：模型 owner 必问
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
-- 规划 vs 回答：便宜那次真的便宜吗
SELECT metadata->'spend_logs_metadata'->>'phase' AS phase,
       COUNT(*) AS calls, ROUND(SUM(spend)::numeric, 2) AS usd,
       ROUND(AVG(prompt_tokens)::numeric) AS avg_in,
       ROUND(AVG(completion_tokens)::numeric) AS avg_out
FROM "LiteLLM_SpendLogs"
WHERE "startTime" > now() - interval '24 hours'
GROUP BY 1;
```

Grafana 变量用 `${var:sqlstring}` 配
`SELECT DISTINCT metadata->'spend_logs_metadata'->>'agent' FROM "LiteLLM_SpendLogs"`，
就能不改应用按 Agent 过滤面板。

## 验证（信面板之前先跑这个）

```sql
SELECT request_id,
       metadata->'spend_logs_metadata' AS custom,
       (proxy_server_request IS NULL OR proxy_server_request = '{}'::jsonb) AS prompts_off
FROM "LiteLLM_SpendLogs"
ORDER BY "startTime" DESC LIMIT 5;
```

客户端明明送了 `metadata.spend_logs_metadata` 而 `custom` 是 `null`，说明字段没到 logger ——
检查客户端用的是 `metadata`（不是顶层键），以及有没有回调把 `data["metadata"]` 覆盖掉。

## 坑

1. **顶层键会被丢。** 请求体里的 `{"agent": "x"}` 不会被记录，只有 `metadata.spend_logs_metadata` 会。
2. **`metadata` 必须是 dict。** 非 dict 会被规范成 `{}`；传 JSON 字符串会静默变空。
3. **tags 是独立字段。** `request_tags` 来自 `metadata.tags` 或 `x-litellm-tags` 头，不是 `spend_logs_metadata`。
4. **重试会产生多行。** `attempted_retries` 有记录；统计用户请求前先按 `request_id` 归并。
5. **流式兜底判断只是启发式。** metadata 里没有 `stream` 时，`completionStartTime` 早于 `endTime`
   通常意味着流式 —— 别拿它做告警。
6. **metadata 是"每次调用"，不是"每个轮次"。** 一个 Agent 轮次是两行；不显式写 `phase` 就会重复计数。
7. **版本会漂。** 白名单和 hook 签名随 LiteLLM 版本变化；每次升级后重跑验证查询。
8. **≥1.106 能把你的键过滤掉。** `general_settings.spend_logs_metadata_fields` 支持按
   `SpendLogsMetadata` 字段名做 `include` / `exclude`。`include` 列表里漏掉 `spend_logs_metadata`，
   本页所有打点就都没了 —— 只有 `status` 和 `cold_storage_object_key` 是永远保留的。打点上线后
   突然消失，先查这个配置。
