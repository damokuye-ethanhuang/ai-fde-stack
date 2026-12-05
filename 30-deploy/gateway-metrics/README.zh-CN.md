# AI 网关监控指标

[English](README.md) · **简体中文**

企业 AI 栈的钱和时间，大多是在网关层花掉和丢掉的。应用层指标会骗你，原因很简单：
应用只知道"我什么时候发起了请求"，不知道"模型什么时候开始吐字"。这一页是我在用的指标体系、
每个数字的来源，以及这类看板最常见的四种错法。

## 五层真相

```
客户端 ──► 网关（LiteLLM / APISIX / nginx）──► 模型运行时（vLLM / 厂商）──► 应用 ──► ...
   ▲            ▲                                   ▲
   │            │  花费、token、状态码、TTFT          │  队列深度、KV cache、prefill/decode
   └── 用户实际感受到的 E2E 延迟 ────────────────────┘
```

一个数字可信的前提是：你能说出它属于哪一层。"延迟 p95 = 40s" 不是指标，是一场即将发生的争论。

## 指标集

| # | 指标 | 定义 | 真相来源 | 常见错误 |
|---|---|---|---|---|
| 1 | 请求速率 | 每分钟请求数，按 `model`、`api_key` 拆 | 网关日志 / SpendLogs | 把所有模型加在一起看 |
| 2 | 错误率 | 4xx / 429 / 5xx / 超时，**分开算** | 网关日志 | 一个笼统的"错误率"会藏住 429 风暴 |
| 3 | E2E 延迟 | 发起 → 最后一个 token，p50/p95/p99 | 客户端或网关 | 用平均值 |
| 4 | **TTFT** | 发起 → 第一个 token | 网关（`completionStartTime`） | 在有缓冲的代理之后测量 |
| 5 | **TPOT / ITL** | (末 token − 首 token) / (输出 token − 1) | 网关时间戳 + usage | 有 usage 还按 chunk 数除 |
| 6 | Token 进出 | 每请求，另加 `cache_hit` 占比 | SpendLogs | 只统计成功的调用 |
| 7 | **花费** | `sum(spend)`，按 key / 团队 / 模型 / 天 | SpendLogs | 把重试和 fallback 漏掉 |
| 8 | 饱和度 | 并发数、队列深度、KV cache 使用率 | vLLM `/metrics`、应用 gauge | 盯着 CPU 看 |
| 9 | 重试 / fallback 率 | 重试调用 / 总调用 | 网关元数据 | 把重试后成功的 200 当成一次成功 |
| 10 | 流完成率 | 走到 `[DONE]` 的流 / 发起的流 | 网关 + 客户端 | 错误率里完全看不见 |
| 11 | 用户请求 vs LLM 调用 | 行数 ÷ 每轮调用次数（一个 Agent 轮次 = 2 次） | SpendLogs + 应用知识 | 把调用数当请求数报 |
| 12 | 思考强度 / 开关 | `metadata->'spend_logs_metadata'`（没有对应列） | 网关打点 | 提示词不落盘时还指望从 `proxy_server_request` 取 |

> 我实测过的一个部署里，**约 90% 的 E2E 花在首 token 之前的排队上**，不是生成。
> 只看 E2E 的看板会让整个团队去优化错误的那一层。优化任何东西之前，先把 TTFT 和 TPOT 拆开。

> 这一页都是在网关这一侧度量。客户端侧、排队与解码的拆分、以及把三个 TTFT 分开的探测脚本，见
> **[端到端 TTFT/TPOT](../latency/README.zh-CN.md)**。

## 数据从哪来

**LiteLLM SpendLogs（Postgres）** —— 最便宜的来源，网关本来就在写。列名是驼峰的，查询要加引号。
已核实的列：`request_id, api_key, spend, total_tokens, prompt_tokens, completion_tokens,
startTime, endTime, completionStartTime, model, model_group, cache_hit, status,
request_duration_ms, metadata`。**没有 `stream` 列** —— 要判断流式，读
`proxy_server_request->>'stream'`。

```sql
-- E2E vs 纯生成，近 24 小时（用分位数，不用平均值）
select model,
       count(*) as reqs,
       round(percentile_cont(0.5) within group (order by request_duration_ms)::numeric) as p50_ms,
       round(percentile_cont(0.95) within group (order by request_duration_ms)::numeric) as p95_ms,
       round(percentile_cont(0.95) within group (
         order by extract(epoch from ("endTime" - "completionStartTime")) * 1000)::numeric) as p95_gen_ms
from "LiteLLM_SpendLogs"
where "startTime" > now() - interval '24 hours'
group by model
order by reqs desc;
```

```sql
-- 每个 key 每天的花费：财务同事真正会看的那张图
select api_key, date_trunc('day', "startTime") as day, sum(spend) as usd, sum(total_tokens) as tokens
from "LiteLLM_SpendLogs"
where "startTime" > now() - interval '7 days'
group by 1, 2
order by usd desc;
```

**LTS / 网关访问日志** —— 状态码、429、以及**根本没进 SpendLogs 的被拒请求**都要靠它。
被拒的调用没有 spend 行，所以只看 SpendLogs 的错误率永远是偏乐观的。

**vLLM `/metrics`** —— 引擎侧真相：排队请求数、GPU KV cache 占用、prefix cache 命中率。
用来回答"慢是我们的问题，还是队排满了"。

**应用指标**（本仓库 `20-runtime`）—— TTFT/TPOT 直方图与并发 gauge，按请求模型打标签。
它能反映客户端体验，但不能代替网关侧的真相。


## 提示词不落盘时（企业环境的常态）

多数客户部署里 `store_prompts_in_spend_logs` 是 `false`。一旦关掉，原先从请求体里读的东西就没了：
`proxy_server_request`、`messages`、`response` 不写（或写成 `{}`）。这些面板会**悄悄坏掉**，不报错：

| 面板 / 指标 | 依赖 | 关掉后 |
|---|---|---|
| 流完成率 | `proxy_server_request->>'stream'` | 流式标记读不到 |
| 流式/非流式的延迟拆分 | 同上 | 两种模式无法区分 |
| 图片处理量 | `image_stat_metadata` **或**请求体里的 `image_url` 探测 | 兜底路径失效（metadata 路径仍可用） |
| 工具 / 工具调用次数 | 请求体 `tools` | 读不到 |
| 思考强度、思考开关 | 请求体参数 | 读不到 —— 表里根本没有这两列 |

**保持不落盘，同时还能拿到数字**：把这些字段打点进 `spend_logs_metadata`。只有
`SpendLogsMetadata` 白名单里的键会留存，所以 `metadata.spend_logs_metadata` 是自定义键唯一的落点。
完整方案、回调片段与 SQL：**[LiteLLM 打点](../litellm-instrumentation/README.zh-CN.md)**。

一句话判断：**列和 `usage_object` 会留下，请求体不会。** 任何 SQL 里出现 `proxy_server_request`
或 `messages` 的面板，都应当标注"仅提示词落盘开启时有效"，并在看板描述里写明。

## 一张真实看板到底在面板什么

下面这套面板是跑在生产 LiteLLM SpendLogs 上的 —— 只有 Postgres 一个数据源，没有 Prometheus。
值得照抄的原因是：它回答的是业务问题，不是基础设施问题。

### 1. 归因：`model_group` 不是客户

一个 `model_group` 可能服务多个客户，一次用户请求可能是两次计费调用（规划 + 回答）。
三条是迭代出来的规矩：

- **用业务标签，不用物理模型名**：用 `CASE` 把几个模型 id 收敛成一条产品线，再给专属 `api_key`
  一个显式覆盖。
- **请求数 ≠ 行数。** 每轮调两次模型的 Agent，请求面板要除以二 —— `FLOOR(COUNT(*) / 2.0)`。
  把行数当"请求数"报，流量会虚高 2 倍。
- **客户来自 `request_tags->>0`**，去掉 `User-Agent:` 前缀：一把 Key 服务多个调用方时，这是唯一
  能把流量分开的地方。

### 2. 运维能据以行动的错误率

直接看 `status='failure'` 比例，会为**客户自己的参数错误**报警。生产版把客户端错误剔除 ——
`BadRequestError`、`UnsupportedParamsError`、`AuthenticationError`，400/401/403，以及对已知报错
（"invalid model name"、"not a multimodal model"、"at most N image"…）的正则匹配 ——
只对剩下部分算成功率。客户端错误仍出现在**失败明细**里，只是不动标题数字。

### 3. 换模型也不会失效的延迟面板

- **TTFT / 输入 token**（ms/输入 token）：把 prompt 长度归一掉，周环比才有意义。
- **TPOT / 输出 token**（ms/输出 token）：解码速度；近似公式要写在标题里，因为
  `(末 − 首) / (n − 1)` 把首 token 的等待藏起来了。
- **非流式请求没有 TTFT。** 单独面板、按每 1k token 归一，否则两种模式会悄悄平均成一个
  谁都不描述的数字。
- **E2E 只统计 `prompt_tokens >= 500`** —— 否则成千上万的单行探活会把均值拉低，把真正难受的
  负载藏起来。

### 4. 负载与成本

| 面板 | 表达式 | 为什么 |
|---|---|---|
| Token 进 / 出 | 按业务标签 `SUM(prompt_tokens)`、`SUM(completion_tokens)` | 两半单价不同 |
| 单请求最大输出 | `MAX(completion_tokens) WHERE status='success'` | 失败请求 token 恒为 0，会藏住真实峰值 |
| 长上下文负载 | `AVG(prompt_tokens) WHERE prompt_tokens >= 800 AND status='success'` | 短请求说明不了上下文压力 |
| 缓存命中率 | `SUM(cached_tokens) / SUM(prompt_tokens)` | 账单上最便宜的杠杆 |
| 业务数据表 | 总量 + 平均/最大进出（K token） | 财务真正会看的那张表 |

### 5. 多模态与容量

- **图片**：优先 `metadata->'spend_logs_metadata'->'image_stat_metadata'->>'image_count'`，
  退化为对请求体里 `{"type":"image_url"}` 的 JSONPath 探测，再退化为 0。
- **峰值时段**：按运维所在时区 `EXTRACT(hour FROM ...)` 分组统计请求与 token。这是唯一告诉你
  什么时候该扩容的面板，也是唯一必须用本地时间的面板。

### 6. 不只是看板，还要能排查

最近 200 条失败（`error_class`、`error_code`、`error_message`）+ 最近 500 条图片请求
（客户、模型、图片数）。没有"把坏行列出来"面板的看板，等于把人赶回去 `grep`。

## 值得直接抄的查询

```sql
-- 剔除客户端参数错误后的成功率（标题数字）
SELECT 100.0 * COUNT(*) FILTER (WHERE status = 'success')
       / NULLIF(COUNT(*) FILTER (
           WHERE status = 'success'
              OR NOT (metadata->'error_information'->>'error_class'
                      IN ('BadRequestError','UnsupportedParamsError','AuthenticationError')
                      OR metadata->'error_information'->>'error_code' IN ('400','401','403'))
         ), 0) AS success_rate
FROM "LiteLLM_SpendLogs"
WHERE "startTime" > now() - interval '24 hours';
```

```sql
-- 每轮调两次模型的 Agent：用户请求数
SELECT FLOOR(COUNT(*) / 2.0) AS user_requests
FROM "LiteLLM_SpendLogs"
WHERE "startTime" > now() - interval '24 hours'
  AND model_group = 'model';          -- 该 Agent 的 model_group
```

```sql
-- 缓存命中率：账单上最便宜的杠杆
SELECT 100.0 * SUM((metadata->'usage_object'->'prompt_tokens_details'->>'cached_tokens')::numeric)
       / NULLIF(SUM(prompt_tokens), 0) AS cache_hit_pct
FROM "LiteLLM_SpendLogs"
WHERE "startTime" > now() - interval '24 hours'
  AND (metadata->'usage_object'->'prompt_tokens_details'->>'cached_tokens') IS NOT NULL;
```

```sql
-- 每天的图片处理量，没有 metadata 的行用请求体兜底
SELECT COALESCE(SUM(COALESCE(
         (metadata->'spend_logs_metadata'->'image_stat_metadata'->>'image_count')::int,
         CASE WHEN proxy_server_request->'messages' @? '$[*].content[*] ? (@.type == "image_url")'
              THEN 1 ELSE 0 END,
         0)), 0) AS images
FROM "LiteLLM_SpendLogs"
WHERE "startTime" > now() - interval '24 hours';
```

**命中率的覆盖率是"按上游"的，不是全局的。** `cached_tokens` 由厂商填充：合并组里可能一个模型每行都有、
另一个一行都没有。此时按合并组算的命中率只除以"有值的行"，看起来就像缓存崩了。先按物理
`model_group` 查填充率，并把填充率写进面板描述。

## 两条时间规矩

1. **按运维所在时区分桶，不要用 UTC。** "今天"在本地时间凌晨 3 点结束的看板，永远被读错。
   分桶表达式和日期边界都要对齐站点时区。
2. **说清按哪个时间戳分组。** `startTime` 按请求开始时间分组（对流量正确），
   不是结束时间（对"延迟加权成本"正确）。

## 这类看板骗人的五种方式


1. **平均值。** LLM 延迟是双峰的（命中缓存/未命中、排队/未排队），只能用分位数。
2. **把重试算成成功。** 一次用户请求可能是两次计费调用。求和花销前先按 `request_id` 归并重试。
3. **在有缓冲的地方测 TTFT。** nginx `proxy_buffering on`、会检查 SSE 的 WAF、
   或者把 chunk 聚合后再转发的负载均衡，都会把 TTFT 抬高，而模型其实很快。
4. **流式响应丢 usage。** 网关不转发 `stream_options.include_usage` 时，completion token 会是 0，
   成本曲线会安静地少报。
5. **把调用数当请求数。** 一个 Agent 轮次是两次 LLM 调用；把行数当请求数，流量翻倍、
   单请求成本减半 —— 两个都是错的，两个都看起来很合理。

## 告警起点

阈值因部署而异，下面是**形状**，不是标准答案。

| 告警 | 条件（起点） | 原因 |
|---|---|---|
| 网关 5xx | 5 分钟内 > 1% | 上游/模型坏了 |
| 429 率 | 5 分钟内 > 5% | 配额或容量问题，不是 bug |
| TTFT p95 | > 7 天基线的 2 倍 | 排队压力或厂商降级 |
| 流完成率 | 15 分钟内 < 99% | 静默截断，比报错更糟 |
| 日花费 | > 预算的 120% | 唯一能让业务方听懂的告警 |

## 信任一张看板之前

- [ ] 每个面板都标了所属层（网关 / 引擎 / 应用 / 客户端）。
- [ ] 延迟面板同时有 p50 **和** p95，没有平均值。
- [ ] 错误按 4xx / 429 / 5xx / 超时拆开。
- [ ] 花费图注明了是否含重试。
- [ ] TTFT 测在用户实际经过的那一跳上。
- [ ] 至少有一个面板能回答"是模型慢，还是队列长"。

## 参考实现

- 网关花费/token/流式看板：`litellm-operation-dashboard`
- 引擎侧（vLLM）基于 LTS 日志的可观测：`vllm-om-dashboard-dev`
- 应用侧 TTFT/TPOT/并发：[`20-runtime/`](../../20-runtime/README.zh-CN.md)
