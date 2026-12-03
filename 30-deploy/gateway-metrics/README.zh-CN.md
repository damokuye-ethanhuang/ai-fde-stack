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

> 我实测过的一个部署里，**约 90% 的 E2E 花在首 token 之前的排队上**，不是生成。
> 只看 E2E 的看板会让整个团队去优化错误的那一层。优化任何东西之前，先把 TTFT 和 TPOT 拆开。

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

## 这类看板骗人的四种方式

1. **平均值。** LLM 延迟是双峰的（命中缓存/未命中、排队/未排队），只能用分位数。
2. **把重试算成成功。** 一次用户请求可能是两次计费调用。求和花销前先按 `request_id` 归并重试。
3. **在有缓冲的地方测 TTFT。** nginx `proxy_buffering on`、会检查 SSE 的 WAF、
   或者把 chunk 聚合后再转发的负载均衡，都会把 TTFT 抬高，而模型其实很快。
4. **流式响应丢 usage。** 网关不转发 `stream_options.include_usage` 时，completion token 会是 0，
   成本曲线会安静地少报。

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
