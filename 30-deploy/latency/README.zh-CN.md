# 端到端 TTFT/TPOT：一个数字藏了四个问题

[English](README.md) · **简体中文**

每次 AI 交付里的延迟争论都是这样开始的：有人在 PPT 上写"TTFT 0.8s"，客户说"我们的用户看到的是 3 秒"，
接下来两周都在解释一个没人能复现的数字。数字本身没错 —— 它只在三个观测点中的某一个测过，却被当成
三个点共同的结论。

这一页定义这三个点，给出能扛住真实数据行数的公式，并附一个能直接对着任意 OpenAI 兼容端点跑的探测脚本。

![手绘风格：请求时间轴拆成排队、预填充、解码、网络四段，并标出三个观测点](diagram.svg)

## 一次请求的五段

```
t0 ── 排队 ──▶ t_prefill ──▶ t_first_token ──▶ t_last_token ──▶ t_client_done
     └── 网关在途 ──┘        └──── 解码 ─────┘  └ 网络/渲染 ┘
```

| 阶段 | 归属 | 出问题时的样子 |
|---|---|---|
| 排队 | 网关 / 推理服务 | 并发升高时 TTFT 涨，TPOT 不变 |
| 预填充 | 引擎 | 输入变长时 TTFT 涨，TPOT 不变，GPU 忙 |
| 解码 | 引擎 | TPOT 涨，TTFT 正常，输出"很慢" |
| 网络 / 缓冲 | 代理、客户端 | 网关说 0.8s，客户端说 3s |
| 渲染 | 客户端应用 | 字节按时到，屏幕延迟刷新 |

**任何单一测量都无法区分这五段。** 这就是全文的主旨。

## 三个 TTFT，三个责任人

| 名称 | 在哪测 | 公式（仅流式行） |
|---|---|---|
| 引擎 TTFT | vLLM / SGLang 指标 | 首 token 时间戳 − 引擎收到请求的时间 |
| 网关 TTFT | `LiteLLM_SpendLogs` | `completionStartTime − startTime` |
| 客户端 TTFT | 调用方 | 首字节或首个可见 delta − 发起时间 |

三条不可妥协的规矩：

- **非流式行没有 TTFT。** 缓冲响应的 `completionStartTime` 是在完成时写入的，`completionStartTime − startTime`
  是整次请求，不是首 token 时间。把它当 TTFT 上报，不夸大任何东西，但把所有结论带偏。
- **`E2E ≡ request_duration_ms`**（`endTime − startTime`，误差在 1ms 内）。不要把两者当成不同指标并列展示。
- **只在同一观测点内比较。** 拿网关 TTFT 比客户端 TTFT，讲的是网络故事，不是模型故事。

## TPOT，以及让它诚实的守卫

TPOT 是逐序列的解码速度：首 token 之后，每多出一个 token 花了多久。

```sql
-- 按 model group 的 TPOT，带上所有必要的守卫
SELECT model_group,
       percentile_cont(0.50) WITHIN GROUP (ORDER BY tpot_ms) AS p50,
       percentile_cont(0.95) WITHIN GROUP (ORDER BY tpot_ms) AS p95
FROM (
  SELECT model_group,
         (EXTRACT(EPOCH FROM ("endTime" - "completionStartTime")) * 1000)
           / NULLIF(completion_tokens, 0) AS tpot_ms
  FROM "LiteLLM_SpendLogs"
  WHERE "startTime" > now() - interval '24 hours'
    AND status = 'success'                              -- 失败行 token 恒为 0
    AND proxy_server_request->>'stream' = 'true'        -- 缓冲行不是 TTFT
    AND "completionStartTime" > "startTime"
    AND EXTRACT(EPOCH FROM ("endTime" - "completionStartTime")) >= 1  -- 窗口 ≥1s
    AND completion_tokens > 0
) t;
```

每条守卫都对应一次真实翻车：

- **`stream = 'true'`** —— 缓冲响应只有一个生成窗口；不加这条，TPOT 能到 10⁴–10⁵ token/s，均值直接失真。
- **`completionStartTime > startTime`** —— 有些厂商不报首 token 时间，相减会得到 0 或负数。
- **窗口 ≥ 1s** —— 窗口太短会把时间戳抖动放大几个数量级。
- **`status = 'success'`** —— 失败行 `prompt_tokens = completion_tokens = 0`，混进去会把所有 token 指标拉低。
- **短输出** —— 20 个 token 的回答，TPOT 由首 token 主导；跨时段比较前先按输出长度分桶，否则"结构变化"
  会被读成"性能回归"。

网关 TTFT 用同样的纪律：

```sql
SELECT model_group,
       percentile_cont(0.50) WITHIN GROUP (ORDER BY ttft_ms) AS p50_ms,
       percentile_cont(0.95) WITHIN GROUP (ORDER BY ttft_ms) AS p95_ms
FROM (
  SELECT model_group,
         EXTRACT(EPOCH FROM ("completionStartTime" - "startTime")) * 1000 AS ttft_ms
  FROM "LiteLLM_SpendLogs"
  WHERE "startTime" > now() - interval '24 hours'
    AND status = 'success'
    AND proxy_server_request->>'stream' = 'true'
    AND "completionStartTime" > "startTime"
) t;
```

> 提示词不落盘时，两条 `proxy_server_request` 过滤都会失效 —— 见
> [LiteLLM 打点](../litellm-instrumentation/README.zh-CN.md)，把流式标记打进 `spend_logs_metadata`。

## 拆账：时间到底花在哪

`completionStartTime` 把每个流式请求切成"等待"和"生成"：

```
等待 = completionStartTime − startTime      （排队 + 预填充 + 首 token）
生成 = endTime − completionStartTime        （解码）
```

某个生产网关 7 天窗口里的拆分（匿名量级）：

| 占比 | 阶段 | 怎么读 |
|---|---|---|
| 约 90% | 首 token 之前的等待 | 排队主导：加 GPU 有用，换更快的模型没用 |
| 约 10% | 生成 | 用户感知的"打字"部分 |

两个值得记住的推论：

1. **E2E 是排队指标，不是打字速度。** 用 E2E 做容量评估，会把"文字出现在屏幕上的时间"高估一个量级。
2. **打字耗时要只用解码段算**：`completion_tokens × TPOT`，绝不用 E2E。同一部署实测解码均值约
   **34ms/输出 token**。

还有一条：标题指标变化时，先查口径再看模型。同一天，把 500 token 以下的请求剔除后，平均 E2E 从
12.2s 变成 17.3s —— 服务什么都没变，只是指标不再统计那批"小而快"的流量。

## "首 token"骗人的三种方式

**1. 思考模型。** 第一个 token 是推理内容，不是答案。用户盯着空白屏幕，直到推理块结束。所以要同时报
**TTFT-Visible**（第一个真正内容的 delta）：

```
TTFT-Visible = 首个内容 delta − 请求开始
```

在"先发推理块"的流式端点上，TTFT 与 TTFT-Visible 之间的差值就是用户全部的感知等待，而它在任何网关
看板上都看不见。

**2. 工具调用。** 第一个 delta 可能是 `tool_calls`，一个字的正文都没有。聊天 UI 什么都不渲染，Agent 循环
却已经开始干活。同样的字节，不同的含义 —— 先决定你要量哪个，再写口径。

**3. 缓冲代理。** 字节离开网关，客户端几秒后才看到。这段差值在 `LiteLLM_SpendLogs` 里根本不存在，只有
客户端探测才能发现。

## 代理缓冲排查清单

典型症状：网关 TTFT 0.8s，用户感知 3s，两边都"没错"。

- **nginx**：SSE 的 location 上 `proxy_buffering off;`，`proxy_read_timeout` 大于回答时长；或由应用返回
  `X-Accel-Buffering: no`。
- **gzip**：压缩流会延迟 flush；要么对 `text/event-stream` 关掉，要么接受缓冲。
- **负载均衡上的 HTTP/2**：部分 LB 会合并小 chunk；加与不加各测一次。
- **应用**：每个事件后 flush，不要中间夹 `StringIO`；带 `Cache-Control: no-cache`、`Connection: keep-alive`，
  流式响应不要 `Content-Length`。
- **客户端**：`curl -N`（不缓冲）、不会攒满整个 body 才吐出的 SDK。

两条命令定案：

```bash
# 网关侧（看板看到的时间）
curl -sN -o /dev/null -w 'ttfb=%{time_starttransfer}s total=%{time_total}s\n' \
  -H "Authorization: Bearer $KEY" -H 'Content-Type: application/json' \
  -d '{"model":"web-search","stream":true,"messages":[{"role":"user","content":"hi"}]}' \
  "$BASE/v1/chat/completions"

# 客户端侧逐事件的首内容时间（用户感受到的）
python probe_sse.py --url "$BASE/v1/chat/completions" --key "$KEY" --model web-search
```

## 探测脚本：`probe_sse.py`

纯标准库（无 SDK、无依赖），流式发一次请求，记录五个时间戳：

| 时间戳 | 含义 |
|---|---|
| `t_sent` | 请求写入 socket |
| `t_first_byte` | 线上第一个字节 —— 缓冲问题在这里现形 |
| `t_first_event` | 第一个完整 SSE 事件 —— 分帧延迟在这里现形 |
| `t_first_reasoning` | 第一个 `reasoning_content` delta（思考模型） |
| `t_first_content` | 第一个真正的 `content` delta —— **TTFT-Visible** |
| `t_done` | 收到 `[DONE]` 或连接关闭 |

```bash
python probe_sse.py --url http://localhost:8000/v1/chat/completions \
       --key "$KEY" --model web-search --runs 5
```

每次运行打一张表，最后给多轮的中位数 —— 单次运行就是抛硬币。它只回答延迟争议里唯一重要的问题：
**时间是在哪一段花掉的？**

## 会改变结论的 TPOT 坑

1. **TPOT 是逐序列指标，不是部署级指标。** 回答变短会让均值上升，引擎没变。先按输出长度分桶。
2. **首 token 被定义排除了。** `(末 − 首) / (n − 1)` 把等待藏起来 —— 对"解码"正确，对"用户感知速度"错误。
3. **聚合值证明不了回归。** TPOT 告警是"去看引擎 `running`/`waiting`/`kv_cache` 和输出长度分桶"的提示，
   不是结论。
4. **长上下文拖慢的是预填充，不是解码。** 若 TPOT 平稳而 TTFT 随输入变长上升，你付的是预填充的钱；
   杠杆是缓存与切分，不是换模型。

## 该对什么告警

| 信号 | 起始阈值 | 为什么是它 |
|---|---|---|
| 客户端 TTFT p95 | 你的 SLO，按产品定 | 唯一用户真正经历的指标 |
| TPOT p95（按 model group，输出 ≥100 token） | 7 天基线的 2 倍 | 抓引擎与负载回归 |
| 网关 TTFT p95 − 客户端 TTFT p95 | > 500ms | 把网络/缓冲的"税"显式化 |
| TTFT > 30s 的请求占比 | 任何持续上升 | 超时与客户端重试从这里开始 |

不要只对网关 TTFT 告警：它会随高峰期的正常排队一起动。

## 引用 TTFT 之前的检查清单

- [ ] 这是哪个观测点 —— 引擎、网关还是客户端？
- [ ] 这是流式行吗？（非流式没有 TTFT）
- [ ] 加了 `status = 'success'` 吗？
- [ ] TPOT 的窗口 ≥ 1s 了吗？
- [ ] 模型会先输出推理吗？如果是，TTFT-Visible 是多少？
- [ ] 首个 delta 是内容，还是工具调用？
- [ ] 用 `curl -N` 和探测脚本验过代理缓冲吗？
- [ ] 报的是 p50、p95 还是均值 —— 对应的输出长度结构是什么？
