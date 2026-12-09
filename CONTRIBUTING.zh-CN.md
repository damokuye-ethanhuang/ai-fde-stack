# 贡献指南

[English](CONTRIBUTING.md) · **简体中文**

这个仓库是"公开的个人积累框架"，所以有几条自己的规矩。

## 语言配对（强制）

每篇文档都是两个文件：

```
X.zh-CN.md    简体中文
X.md          English（默认，GitHub 渲染的那份）
```

每个文件第 3 行是语言切换：

```markdown
**English** · [简体中文](X.zh-CN.md)      <!-- X.md 里 -->
[English](X.md) · **简体中文**            <!-- X.zh-CN.md 里 -->
```

两种语言同时写。只有一种语言的文档算草稿，在 [TOPICS.zh-CN.md](TOPICS.zh-CN.md) 里标 `📝`，
直到配对完成。翻译可以更短，但**不能与原文矛盾**：英文文件是契约，中文文件是解释。

## 新增一个专题

1. 在 [TOPICS.zh-CN.md](TOPICS.zh-CN.md) 里按所属层（L1 模型 … L8 成本）加一行，状态 `📝`，
   中英两个索引都加。
2. 写配对文档。**专题不必有代码** —— 笔记才是产品，运行时代码只是"笔记在真实部署里活下来"的证据。
3. 两个索引文件里的状态一起改成 `✅`。

## 写作规则

- **数字胜过形容词。** 写"p95 降了 40%"，不写"快了很多"。
- **写清放弃了什么。** 每篇设计说明都有代价；没有代价的就是宣传材料。
- **命令要能直接复制**，占位符要显眼。
- **不出现客户名、IP、密钥** —— 代码、截图、日志里都不行。
- 演示数据保持通用：产品名里不要出现雇主相关的品牌。

## 提交

```
<type>: <改了什么>

type ∈ feat | fix | docs | chore | eval | adr
```

例如：`adr: 新增 004 流式可恢复性的取舍`。

## 推送前自检

```bash
python -m compileall -q 20-runtime/agent-platform
python scripts/check-docs.py                          # 中英配对、链接、TOPICS 状态
python -m unittest discover -s 20-runtime/tests       # 运行时测试，不需要模型
docker compose config -q
bash scripts/deploy-local.sh          # 构建、启动、冒烟测试
python 40-evals/run_evals.py 40-evals/cases/web-search.json --endpoint http://localhost:8000
```

如果某项检查在这台机器上跑不了（比如没有 Docker），在 PR 描述里写明 —— 不要假装打勾。
