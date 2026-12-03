# 评测

[English](README.md) · **简体中文**

这是本仓库里唯一能改变别人看法的东西。关于 Agent 好坏的观点是免费的，可复现的数字不是。

设计约束：**零依赖、只用标准库**。需要 Python 环境的评测集，不会在出问题的那台机器上被运行。

## 跑起来

```bash
python 40-evals/run_evals.py 40-evals/cases/web-search.json \
  --endpoint http://localhost:8000 --out 40-evals/results/baseline.json
```

输出：逐条 PASS/FAIL 与原因，然后是通过率、p50/p95 延迟、总 token。
有任何一条失败，退出码非 0 —— 可以直接进 CI。

## 没有模型时的自检

运行器自带冒烟测试，所以没有网关时 CI 也能证明"打分逻辑是好的"：

```bash
python 40-evals/tests/mock_openai_server.py &
python 40-evals/run_evals.py 40-evals/cases/web-search.json --endpoint http://127.0.0.1:8100
```

它返回固定答案；5/5 通过说明运行器健康，与模型无关。

## 该测什么

| 指标 | 为什么重要 | 坑 |
|---|---|---|
| 通过率 | 标题数字 | 随便就能过的评测集没有价值 |
| p50 / p95 延迟 | 用户体验 | 报 p95；平均值会藏住长尾 |
| 每次回答的 token | 成本代理 | 要算**整轮**：规划 + 回答 |
| 搜索触发率 | 成本驱动 | "多常决定要搜"本身就是一等指标 |
| 引用率 | 可信度 | 没有 URL 的答案无法验证 |

## 这套评测存在的理由

[ADR-002](../00-architecture/adr/002-single-search-cost-cap.zh-CN.md) 把每轮搜索限制为一次。
这个上限是一次交换：更便宜，但多跳问题更差。让这个交换**可见**：

```bash
# 基线（上限 = 1）
python 40-evals/run_evals.py 40-evals/cases/web-search.json --out results/cap1.json

# 上限 = 3：把 agents.yaml 里 max_search_rounds 改成 3（热重载，不用重启）
python 40-evals/run_evals.py 40-evals/cases/web-search.json --out results/cap3.json
```

然后对比 `pass_rate`、`p95`、`total_tokens`。三个都要公开 ——
**只有成本没有质量的数字，是观点，不是证据。**

## 怎么写用例

一条用例就是一个 JSON 对象：

```json
{
  "id": "search-with-citation",
  "query": "…",
  "must_include": ["http"],
  "must_not_include": ["I searched"],
  "min_length": 80
}
```

让评测集保持诚实的规则：

1. **断言必须可被证伪。** 断言一句模型每次都会说的话，是装饰。
2. **永远不要断言措辞。** 断言事实、URL、或者"确实拒绝了"。
3. **时间敏感的用例每月重定基线**（当前版本号、价格），否则会变成假警报。
4. **保留一条 prompt 注入用例。** 它迟早会失败，这正是重点。
5. **10–30 条用例好过 300 条。** 每次提交都跑的评测集，好过你仰望的基准。

## 结果目录

`results/` 已加入 gitignore。挑几轮结果做成表格发在专题页里 ——
博客里的数字，胜过私人文件夹里的数字。
