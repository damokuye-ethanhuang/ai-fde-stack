# 首 token 是三个不同的数字

[English](README.md) · **简体中文**

有人把一个"首 token 时间"写进 PPT，客户说用户等的时间比这个长得多。两边都没撒谎，只是站的位置不同：
一个在网关，一个在浏览器。不先说清楚站在哪测的，这个争论不会有答案。

这篇讲的是同一次请求在三个位置怎么测，以及那些"你以为是首 token、用户其实还没看到"的情况。

![请求时间轴拆成排队、预填充、解码、网络四段，并标出三个观测点](diagram.svg)

## 三个观测点

| 位置 | 怎么测 | 能说明什么 |
|---|---|---|
| 引擎 | 推理引擎自己的指标 | 机器内部的排队和预填充 |
| 网关 | `LiteLLM_SpendLogs` 里的 `completionStartTime − startTime` | 网关能看到的一切，包括上游耗时 |
| 客户端 | 首字节或首个可见 delta 减去发起时间 | 坐在键盘前的人真正等多久 |

拿网关的数字去比客户端的数字，讲的是网络和代理，不是模型。这个对比很有用，但别把它当成模型对比来汇报。

还有一件事要先说清楚：**非流式响应没有首 token 时间。** LiteLLM 在缓冲响应完成时才写
`completionStartTime`，所以 `completionStartTime − startTime` 是整次请求。同一段 SQL 跑在缓冲行上，
会得到一个很像首 token 时间、但完全不是的数。所以在信 TTFT 和 TPOT 之前，先过滤 `stream = 'true'`。

## 把一次请求拆成两段

对一条流式请求，`completionStartTime` 把时间轴切成两半：

```
等待 = completionStartTime − startTime     -- 排队、预填充、首 token
生成 = endTime − completionStartTime       -- 解码
```

这个拆分通常是整块看板上最有用的东西，因为两段的解法完全不同。等待占大头，加副本、缩短排队有用，
换更快的模型几乎没用；生成占大头，那是解码速度和输出长度的问题，解法在模型或 prompt 一侧。

我见过为了一个端到端数字优化模型好几周的团队，那个数字其实几乎全是排队。先拆一刀，半天就能指到容量上。

顺带一句：`endTime − startTime` 在库里也存成了 `request_duration_ms`，误差在 1 毫秒内。报一个就行，
别把两个当成不同指标并排放。

## 三种被叫作"首 token"的东西

**思考模型。** 第一个 delta 是推理内容，不是答案。用户盯着空白屏幕等模型想完。如果你在这种模型上量
TTFT，最好同时定义第二个数：第一个真正内容的 delta 到达时间，和 TTFT 一起报。两者之间的差值，就是用户
实际感受到的那段等待，而它在任何网关看板上都不存在。

**工具调用。** 第一个 delta 可能是 `tool_calls` 的片段，一个字的正文都没有。聊天 UI 什么都不渲染，
Agent 循环已经开始干活。字节一样，含义不一样。先决定你要量哪个，然后写下来。

**缓冲代理。** 网关已经写完，客户端几秒后才看到首字节。这段差值在 spend logs 里没有任何痕迹，只有
客户端测量才能发现，也就是下一节。

## 自己测一遍

两条命令能解决大部分争论。先看网关侧：

```bash
curl -sN -o /dev/null -w 'ttfb=%{time_starttransfer}s total=%{time_total}s\n' \
  -H "Authorization: Bearer $KEY" -H 'Content-Type: application/json' \
  -d '{"model":"my-agent","stream":true,"messages":[{"role":"user","content":"hi"}]}' \
  "$BASE/v1/chat/completions"
```

再看客户端，逐事件测。[`probe_sse.py`](probe_sse.py) 是个纯标准库的小脚本，记录六个时间戳：请求发出、
线上第一个字节、第一个完整 SSE 事件、第一个推理 delta、第一个内容 delta、流结束。

```bash
python probe_sse.py --url "$BASE/v1/chat/completions" --key "$KEY" \
       --model my-agent --runs 5
```

单次运行是抛硬币，所以它跑多轮并打印中位数。首字节那一列专门用来抓缓冲：如果它比请求晚了一大截，
问题在代理，不在模型。

确认是缓冲之后，通常就那几个嫌疑：nginx（`proxy_buffering off`，或由应用返回 `X-Accel-Buffering: no`）、
对 `text/event-stream` 开了 gzip、负载均衡合并小 chunk、应用没有每个事件后 flush。一个个排除，因为每个
的负责人不一样。

## TPOT 和不该被平均的那些行

TPOT 是逐序列的解码速度：首 token 之后每个 token 花了多久。公式很简单：

```
TPOT = (endTime − completionStartTime) / completion_tokens
```

麻烦的从来不是公式，是要剔掉哪些行。四条过滤基本够用：

- `stream = 'true'` —— 缓冲行只有一个生成窗口，算出来的 TPOT 会离谱到没有意义。
- `completionStartTime > startTime` —— 有些厂商不报首 token 时间，相减会得到 0 或负数。
- 生成窗口至少一秒 —— 窗口太短，时间戳抖动会被放大。
- `status = 'success'` 且 `completion_tokens > 0` —— 失败行 token 恒为 0，混进来会把均值拉低。

就算行是干净的，TPOT 仍然是逐序列指标。回答变短会让均值上升，而引擎什么都没变；所以下"性能回归"的
结论之前，先按输出长度分桶比。另外它按定义排除了首 token，拿它当"答案出现在屏幕上的速度"也不合适。

## 该对什么告警

我不太会单独给网关 TTFT 设阈值：高峰期排队多一点是正常的，这个数字会跟着动。下面这些信号更值得告警，
阈值按你们自己的 SLO 定，不要照抄别人博客里的数字：

- 客户端 TTFT p95 —— 唯一用户真正经历的延迟；
- 按 model group 的 TPOT p95，只看足够长的回答 —— 抓 TTFT 看不出来的引擎和负载回归；
- 客户端与网关 p95 的差值 —— 让网络和代理那部分成本显性化；
- TTFT 超过客户端开始超时那条线的请求占比。

## 引用一个 TTFT 之前

- 这是三个位置里的哪一个？
- 这条是流式吗？缓冲行没有 TTFT。
- 加了 `status = 'success'` 吗？
- 算 TPOT 的话，生成窗口够一秒吗？
- 模型会先输出推理吗？如果是，首个内容时间是多少？
- 第一个 delta 是内容，还是工具调用？
- 用 `curl -N` 和探测脚本验过代理吗？
- 这是 p50、p95 还是均值，对应的输出长度结构是什么？
