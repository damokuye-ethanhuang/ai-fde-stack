# 模型接入与发布

[English](model-lifecycle.md) · **简体中文**

[返回总览](README.zh-CN.md)

目标：新模型从"算法说可以用"到"业务能调"不超过 3 个工作日；任何一次发布都能在 5 分钟内回滚。

## 状态机

```
registered ──▶ validated ──▶ canary ──▶ ga ──▶ deprecated ──▶ retired
                  │             │        │
                  └─ 失败 ──────┴────────┴──▶ rolled-back（回到上一个 ga 版本）
```

| 状态 | 谁能调用 | 进入条件 |
|---|---|---|
| registered | 无人 | 注册表里有一条合法记录 |
| validated | 平台测试租户 | 通过门禁 1–3 |
| canary | 指定租户，或全部流量的一小部分 | 通过门禁 4 |
| ga | 所有被授权的租户 | 通过门禁 5 |
| deprecated | 存量调用方（新租户不能再申请） | 有替代模型处于 ga；提前 30 天通知 |
| retired | 无人；调用返回 404 并提示替代模型 | 用量连续 14 天为 0，或到达公告日期 |

## 注册表：一个模型一条记录

```yaml
# models/qwen3-8b.yaml —— 设计示例
name: qwen3-8b                 # 逻辑名 = 对业务的契约，发布后不改
version: 2026-11-30            # 部署版本：权重 + 引擎 + 参数的组合
owner: ai-infra
source: self-hosted            # self-hosted | external
capabilities: {mode: chat, context_window: 32768, max_output: 8192, tools: true}
serving:                       # 只对 self-hosted 有意义
  engine: vllm
  image: vllm/vllm-openai:<pinned-tag>
  weights: obs://models/qwen3-8b/2026-11-30/   # 内网对象存储，不从公网拉
  profile: interactive         # interactive | long-context | batch，见 inference.md
  gpus_per_replica: 1
  replicas: {min: 2, max: 8}
pricing:                       # 内部结算价，单位与网关一致
  input_per_1m: 0.2
  output_per_1m: 0.8
access: {default: deny, tenants: [rd, mfg, scm]}
release:
  canary: {strategy: weighted, steps: [5, 25, 50, 100], hold_minutes: 30}
```

两条硬规则：

1. **改 `name` 等于发布一个新模型。** 注册表检查会拒绝对已发布模型改名，必须新增一条记录并走弃用流程。
2. **`version` 不可变。** 换权重、换引擎版本、改 `max_num_seqs` 都是新版本，不允许"原地改参数"，
   否则回滚不知道回到哪里。

外部 API 用同一份 schema，`source: external`，`serving` 换成 `endpoint` 和密钥引用；门禁 2、3 同样适用。

## 五道门禁

![](diagrams/release.zh.svg)

| # | 门禁 | 检查什么 | 不通过怎么办 |
|---|---|---|---|
| 1 | 静态检查 | schema 合法；名字未被占用；镜像和权重地址是内网的；价格已填 | 拒绝合并 |
| 2 | 冒烟 | 部署到验证命名空间；`/v1/models` 可见；chat、流式、工具调用（若声明）各通一次；`usage` 字段存在 | 留在 registered |
| 3 | 质量与性能 | 评测集通过率不低于上一 ga 版本 − 容差（见 [评测](../40-evals/README.zh-CN.md)）；在目标档位下压测 TTFT / TPOT / 吞吐达标（口径见 [推理与容量](inference.zh-CN.md#压测口径)） | 留在 registered，附报告 |
| 4 | 容量 | 按[容量规划](inference.zh-CN.md#容量规划)算出的副本数在 GPU 池内有余量；不挤占 gold 档位的保底 | 等扩容或降档位 |
| 5 | 灰度 | 每一步保持 `hold_minutes`，期间错误率、P95 TTFT、评测抽样分数都不劣于基线 | 自动回滚 |

## 灰度怎么做

网关层的灰度用 LiteLLM 同一逻辑名下多个部署 + 权重实现：

```yaml
model_list:
  - model_name: qwen3-8b
    litellm_params: {model: openai/qwen3-8b, api_base: http://qwen3-8b-v20261101.inference.svc:8000/v1, weight: 95}
  - model_name: qwen3-8b
    litellm_params: {model: openai/qwen3-8b, api_base: http://qwen3-8b-v20261130.inference.svc:8000/v1, weight: 5}
```

两种灰度对象，按风险选：

| 方式 | 适用 | 代价 |
|---|---|---|
| 按流量比例（上面的权重） | 版本差异小：换量化、调引擎参数 | 同一个业务会同时打到新旧版本，回答风格可能不一致 |
| 按租户（灰度版本发布为临时逻辑名，只授权给试点租户） | 版本差异大：换基座模型 | 需要试点租户配合改 `model` 名，或网关按租户做别名映射 |

## 回滚

**自动回滚条件**（任一满足，在一个 `hold_minutes` 窗口内）：

- 新版本 5xx 比例 > 旧版本的 2 倍，且绝对值 > 1%；
- 新版本 P95 TTFT > SLO 的 1.2 倍；
- 评测抽样分数低于基线 − 容差。

**回滚动作**：把新版本权重置 0 并滚动网关配置。只改配置、不删部署，所以回滚是一次配置发布（分钟级），
而不是一次重新部署（取决于拉镜像和加载权重的时间，大模型可能要十几分钟）。新版本部署保留 24 小时供排查。

## 私有模型与外部 API 统一接入

| | 自建（self-hosted） | 外部（external） |
|---|---|---|
| 对业务 | 一样：逻辑名 + 同一个 Key | 一样 |
| 计量 | 后端 `usage` | 后端 `usage`；与供应商账单每月对账 |
| 健康 | 引擎健康检查 + 引擎指标 | 只能在网关侧看错误率和延迟 |
| 数据合规 | 数据不出内网 | 需要逐租户授权（[`examples/tenants.yaml`](examples/tenants.yaml) 里 `mfg` 不允许外部模型就是这个意思） |
| 在降级链中的位置 | 主 | 兜底或溢出 |

## 度量这条流水线本身

| 指标 | 定义 | 目标 |
|---|---|---|
| 上线周期 | 注册表合并 → ga 的时间中位数 | ≤ 3 个工作日 |
| 门禁拦截率 | 被门禁 2–5 拦下的版本比例 | 有记录即可；长期为 0 说明门禁形同虚设 |
| 回滚时长 | 触发回滚 → 旧版本承接 100% 流量 | ≤ 5 分钟 |
| 灰度逃逸 | ga 后 7 天内因质量问题回滚的次数 | 0 |
