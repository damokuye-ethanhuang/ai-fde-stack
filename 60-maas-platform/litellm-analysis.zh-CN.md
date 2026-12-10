# LiteLLM 源码与产品文档分析：改造之前，先弄清它已经有什么

[English](litellm-analysis.md) · **简体中文**

[返回总览](README.zh-CN.md) · [网关域改造范围](gateway-scope.zh-CN.md)

> 状态：评审稿。
> 分析基线：LiteLLM 上游主干，提交 `be0b0c8`（2026-12-10，`pyproject.toml` 版本 1.114.0），以及 docs.litellm.ai 上的产品文档。
> 每条结论都注明出处是**源码**还是**文档**。两者不一致或者没有说清楚的地方，列在第 6 节，实施前要在锁定版本上验证。

## 1. 结论先行

1. **LiteLLM 已经不是一个"薄网关"了。** 预算预留、优先级配额、客户层级与加价、闲时价格、健康检查路由、用量批量写库、按日汇总，这些都已经原生具备。
   改造的重心要从"我们自己写"转向"**选对配置、处理企业版边界、只在缺口处写扩展**"。原来计划自研的好几项可以删掉。
2. **企业版边界是最大的决策点。** 组织层级、IP 白名单、请求大小限制、Key 轮换、Key 上的标签、按 Key 或团队配置护栏、管理界面 SSO、审计日志、按优先级预留配额，
   都要企业版许可证。对"内部服务 + 对外销售"的平台来说，这些几乎都会用到。要么买许可证，要么在扩展层自己补，要么不用。这需要你来定（见第 5.1 节）。
3. **代码规模证实了"不 fork"是对的。** `proxy/proxy_server.py` 一个文件就有 2.4 万行，`proxy/` 目录下有 1000 多个 Python 文件，`utils.py` 有 1.1 万行。fork 之后基本不可能合并上游。
4. **有一个新的风险：Rust 前置转发。** 打开 `LITELLM_RUST_FIRST` 后，Rust 网关监听公网端口，**部分请求由 Rust 直接处理，不经过 Python**，我们写在 Python 钩子里的逻辑对这些请求不生效。
   在我们的扩展覆盖 Rust 路径之前，这个开关必须保持关闭（源码：`proxy/rust_forward/AGENTS.md`）。
5. **错误体系比预想的完整。** 网关自身的错误已经有 `error.type`（如 `budget_exceeded`、`throttling_error`、`key_model_access_denied`），
   限流错误带 `category` 区分网关限流和供应商限流，响应头里有 `rate_limited_by`、`retry-after`。平台错误码应该**建立在这些原生字段上**，而不是去解析错误文本。

## 2. 代码结构速览

| 位置 | 作用 | 与改造的关系 |
|---|---|---|
| `litellm/proxy/proxy_server.py` | 代理服务主体：路由注册、启动、配置加载 | 只读。不改 |
| `litellm/proxy/common_request_processing.py` | 所有推理接口共用的请求处理流程，包括流式、客户端断开后的计费 | 只读。理解断流计费规则 |
| `litellm/proxy/litellm_pre_call_utils.py` | 把鉴权结果、元数据、标签、护栏写进请求 | 只读。我们的 `async_pre_call_hook` 在它之后运行 |
| `litellm/proxy/auth/` | 鉴权全流程：Key、JWT、OAuth2、自定义鉴权、IP 白名单、客户层级、预算拦截 | 我们只通过 `custom_auth` 接入 |
| `litellm/proxy/hooks/` | 内置钩子：并发与限流（`parallel_request_limiter_v3`）、动态限流（`dynamic_rate_limiter_v3`）、优先级分配、批处理限流、会话预算、敏感数据路由 | 先用内置的，不重复写 |
| `litellm/proxy/spend_tracking/` | 计费核心：预算预留、承诺用量、客户加价、成本最终确认、对账、冷数据归档 | 只读。理解计量口径 |
| `litellm/proxy/db/` | 数据库访问：批量写用量、按日汇总、连接池、PgBouncer、只读副本、Redis 事务缓冲 | 通过配置调优 |
| `litellm/proxy/guardrails/` | 护栏框架和 60 多个内置护栏 | 内容安全优先选内置护栏 |
| `litellm/proxy/management_endpoints/` | 管理 API：Key、团队、组织、客户、模型、预算（50 多个模块） | 控制面通过它驱动网关 |
| `litellm/proxy/control_plane/` | 企业版的全局控制面（管理多个网关实例） | 我们的控制面自研，不依赖它 |
| `litellm/proxy/rust_forward/` | Rust 前置转发 | 风险点，见第 1 节第 4 条 |
| `litellm/router_strategy/` | 路由策略：`simple-shuffle`、`least-busy`、`lowest-latency`、`lowest-cost`、按标签路由等 | 选择策略，不写新策略 |
| `litellm/integrations/custom_logger.py` | 所有钩子和回调的基类 `CustomLogger` | 我们的扩展都继承它 |
| `litellm/exceptions.py` | 异常类型，包括 `RateLimitError.category` | 错误映射的依据 |

## 3. 一次请求在 LiteLLM 里经过什么

依据：文档 *Life of a Request*、*Modify / Reject Incoming Requests*，以及上面列出的源码。

| 步骤 | 发生什么 | 关键配置或代码 | 我们能插手的地方 |
|---|---|---|---|
| 1 鉴权 | Key 校验：先查本地缓存或 Redis，未命中再查数据库。这是请求路径上**唯一一次**数据库读取 | `auth/user_api_key_auth.py`；`user_api_key_cache_ttl` | `custom_auth` |
| 2 准入 | Key、团队、用户、模型、组织各级预算检查；**按请求的最大可能成本预留预算**；IP 白名单；路由权限 | `spend_tracking/budget_reservation.py`；`fail_closed_budget_enforcement` | — |
| 3 补充请求信息 | 写入元数据、标签、护栏、团队配置 | `litellm_pre_call_utils.py` | — |
| 4 调用前钩子 | 提示词模板、护栏流水线、内置限流钩子、自定义 `async_pre_call_hook` | `ProxyLogging.pre_call_hook`（`proxy/utils.py`） | `async_pre_call_hook` |
| 5 路由 | 按逻辑名取部署，经过健康检查过滤、冷却过滤，再按策略选一个；同组内重试，跨组回退 | `router_settings`；`enable_health_check_routing` | `async_filter_deployments`、`async_pre_call_deployment_hook` |
| 6 供应商调用 | 转换成供应商协议并发出 | — | 部署级成功 / 失败钩子 |
| 7 返回 | 成功时可以改写响应；失败时可以改写错误；注入响应头；流式时逐块经过 | — | `async_post_call_*`、响应头钩子 |
| 8 结算（异步） | 用实际成本替换预留；更新 Redis 计数；用量批量写入 `LiteLLM_SpendLogs`；按日汇总；触发日志回调 | `proxy_batch_write_at`；`use_redis_transaction_buffer` | `async_log_success_event` / `async_log_failure_event` |

客户端中途断开时，源码里有专门的逻辑把已经生成的部分计费（`common_request_processing.py` 中的 `_bill_partial_streamed_spend_on_disconnect`）；
`cancel_on_disconnect` 控制非流式请求是否把取消传到上游。

## 4. 能力盘点：原生、企业版、需要扩展

"许可证"一列：**开源**表示不需要许可证；**企业版**表示文档或源码中有许可证检查；**未说明**表示文档没写，源码里也没找到检查，需要确认。

### 4.1 租户与身份

| 能力 | LiteLLM 现状 | 许可证 | 对我们的意义 |
|---|---|---|---|
| 团队、虚拟 Key、内部用户 | 原生 | 开源 | 内部"事业部 = 团队、应用 = Key"直接可用 |
| 组织（团队之上的一层） | 原生，组织之间数据和 Key 互相隔离 | **企业版**（源码：`organization_endpoints.py`） | 不买许可证就只能用团队作为最顶层 |
| 客户管理（客户组织 → 团队 → 成员，通过请求头识别） | 原生（v1.111 起），可以按客户设预算 | 开源版限制为 5 个客户组织、每个组织 5 个团队、每个团队 5 个成员（文档） | 只适合 B2B2C 场景（我们的应用再服务终端客户）；直接卖给企业客户不需要它 |
| 自定义鉴权 | 原生；`custom_auth_settings.mode` 支持 `on` / `off` / `auto` | 基本功能开源；`auto` 模式回退到虚拟 Key 需要**企业版**（文档） | 对接企业身份可行；`mode: auto` 要看许可证 |
| JWT / OAuth2 鉴权、管理界面 SSO、SCIM | 原生 | **企业版**（文档；源码：`oauth2_check.py`） | 内部员工自助登录如果要 SSO，就要许可证或者在门户侧自己做 |
| 按 Key 的 IP 白名单 | 原生（源码：`auth_utils.enforce_key_ip_allowlist`） | 文档列为**企业版**，源码中未见许可证检查 | 需要确认 |
| 可信代理与真实来源 IP | `trusted_proxy_ranges`、`use_x_forwarded_for` | 开源 | 配合 L4 负载均衡保留来源 IP |

### 4.2 限流、优先级与准入

| 能力 | LiteLLM 现状 | 许可证 | 对我们的意义 |
|---|---|---|---|
| Key、团队、用户、模型级 RPM / TPM、最大并发 | 原生，计数放在 Redis；`token_rate_limit_type` 可选按输入、输出或总量计算 | 开源 | 四层限流直接可用 |
| 多实例协调 | `coordination_redis`；`fail_closed_rate_limit_enforcement` 让 Redis 不可用时返回 503，而不是各实例各自限流 | 开源 | 对外业务应打开 fail-closed，避免 Redis 故障时总限额被放大 |
| 动态配额（空闲时可以借用，饱和时按优先级分配） | `dynamic_rate_limiter_v3`；饱和度按 `max(当前 RPM / 上限, 当前 TPM / 上限)` 计算 | 开源 | 这正是"闲时开放、高峰收回"的机制 |
| 按优先级预留配额（`priority_reservation`，团队或 Key 的 `metadata.priority`） | 原生；可以在优先级内按活跃调用方平分 | 按 Key 优先级预留需要**企业版**（文档） | 内部、外部、闲时三档优先级可以直接配出来，前提是有许可证；没有的话用我们自己的准入钩子替代 |
| 请求优先级队列（`priority` 参数、`x-litellm-priority` 请求头） | 原生 | 文档标注为 Beta，"仅用于测试" | 生产环境不用 |
| 请求、响应大小上限 | `max_request_size_mb`、`max_response_size_mb` | **企业版**；开源版里配置了也**不生效**，只打一条日志（源码：`auth_utils.py`） | 开源版必须在 `custom_auth` 里自己检查请求大小 |

### 4.3 预算、价格与计费

| 能力 | LiteLLM 现状 | 许可证 | 对我们的意义 |
|---|---|---|---|
| 全局、团队、团队成员、Key、用户预算，多窗口预算（`budget_limits`） | 原生 | 开源 | 预付费余额可以直接映射为团队预算 |
| **预算预留** | 默认开启：调用前按最大可能成本预留，调用后用实际成本替换；`disable_budget_reservation` 可以关闭 | 开源（文档未标注企业版） | **原文档"预算有延迟、挡不住突发"的说法要更正**：并发超支已经由预留机制处理 |
| 预算强一致检查 | `fail_closed_budget_enforcement`：准入前查数据库，查不到就返回 503 | 开源 | 预付费的外部客户建议打开 |
| 超预算返回码 | 默认 422；`budget_exceeded_status_code` 可以改为 429 | 开源 | 对外文档要固定一种 |
| 按 Key 的模型预算（`model_max_budget`）、标签预算、临时提额、预算软提醒 | 原生 | **企业版**（文档） | 按需评估 |
| 部署成本价（按 token、按秒、缓存、长上下文分段） | 原生，写在 `model_info` 里 | 开源 | 成本价按部署配置 |
| **闲时价格**（`model_info.off_peak_pricing`，UTC 时段，可以按星期） | 原生（v1.101 起）；按**请求完成时间**计价；只影响写在它上面的那个部署 | 文档未说明 | 闲时折扣可以原生实现，不用自己写 |
| 加价与折扣（`cost_margin_config`、`cost_discount_config`，可以按全局或供应商设比例，也可以每次请求加固定金额） | 原生；加价的金额会出现在响应头里 | 文档未说明 | 统一加价可以原生实现；**按合同、按客户定价仍然不支持** |
| 按应用的客户加价（`customer_margin`） | 原生（客户管理的一部分） | 受客户管理的数量限制 | 仅 B2B2C 场景有用 |
| 计费系统对接（Lago 回调） | 原生 | 文档未说明 | 如果选用 Lago，可以直接对接；否则用我们自己的计量回调 |
| 用量明细与按日汇总表 | `LiteLLM_SpendLogs` 批量写入；`LiteLLM_Daily*Spend` 按实体按日汇总 | 开源 | 对账和报表读汇总表，不扫明细表 |
| 用量报表接口 `/spend/report` | 原生 | **企业版**（源码） | 用我们自己的计量管道出报表 |

### 4.4 路由与可靠性

| 能力 | LiteLLM 现状 | 许可证 | 对我们的意义 |
|---|---|---|---|
| 健康检查驱动的路由 | `background_health_checks` + `enable_health_check_routing`；按失败类型设置容忍次数（`allowed_fails_policy`）；`cooldown_time` | 开源 | 坏部署在用户请求到达之前就被摘掉 |
| 兜底行为 | 如果所有部署都被过滤掉，会返回全部部署，让流量继续 | 开源 | 需要知道：这时请求仍然可能失败 |
| 重试与回退 | `retry_policy` 按异常类型设置重试次数；`fallbacks`、`context_window_fallbacks`、`content_policy_fallbacks` | 开源 | 直接配置 |
| 按标签路由 | `enable_tag_filtering`；请求元数据里带标签 | 开源；但通过管理 API 给 **Key 打标签需要企业版**（源码） | 档位标签由我们的 `async_pre_call_hook` 写进请求，不依赖 Key 上的标签 |
| 取消传递 | `cancel_on_disconnect`（非流式）；流式请求在等待上游时客户端断开，一律取消 | 开源 | 打开 |

### 4.5 错误与可观测

| 能力 | LiteLLM 现状 | 许可证 | 对我们的意义 |
|---|---|---|---|
| 网关错误类型 | `error.type`：`token_not_found_in_db`、`expired_key`、`key_model_access_denied`、`budget_exceeded`、`throttling_error` 等 | 开源 | 平台错误码按 `error.type` 映射 |
| 区分网关限流和供应商限流 | `RateLimitError.category`；网关限流时带 `retry-after`、`rate_limited_by` 等响应头 | 开源 | 不需要解析错误文本 |
| 错误体里带调用 ID | `include_call_id_in_error_body` | 开源 | 打开；客户提工单时可以给出请求 ID |
| 隐藏路由细节 | `expose_router_debug_in_errors` 默认开启，会在错误里暴露回退目标的名称 | 开源 | **生产环境要关掉** |
| 供应商原始报文 | 错误文本里会带 `<Provider>Exception` 和供应商返回的内容 | — | 这一部分仍然需要我们在失败钩子里改写 |
| Prometheus 指标、日志回调 | 原生 | 部分回调需要企业版 | 指标直接用 |

### 4.6 部署与运维

| 能力 | LiteLLM 现状 | 许可证 | 对我们的意义 |
|---|---|---|---|
| 表结构迁移 | 启动时默认执行 `prisma migrate deploy`；`DISABLE_SCHEMA_UPDATE=true` 可以关闭，改由 Helm 迁移任务执行 | 开源 | 和我们的设计一致 |
| 后台任务与服务分离 | `LITELLM_JOB_ROLE`：`worker` 跑后台任务，`serving` 只处理请求 | 开源 | **这就是原计划里"业务面与管理面分离"的一部分**，原生就有 |
| 连接池、只读副本、PgBouncer | `database_connection_pool_limit`；`DATABASE_URL_READ_REPLICA`；源码里有 PgBouncer 适配 | 开源 | 直接配置 |
| 高并发下的写库 | `use_redis_transaction_buffer`（文档建议在超大规模时打开）；`disable_pre_routing_error_logs` 防止被拒请求刷库 | 开源 | 直接配置 |
| 进程与扩缩容 | K8s 上每个 Pod 一个 worker，靠加 Pod 扩容；HPA 建议加入每秒请求数和每秒 token 数作为指标 | 开源 | 和我们的设计一致 |
| 盐值密钥 | `LITELLM_SALT_KEY` 设置后**永远不能改**，否则已存的凭据无法解密 | 开源 | 放进密钥托管，写进运维规范 |
| 全局控制面 | 管理多个网关实例的 Key、团队、预算和用量汇总 | **企业版** | 我们的控制面自研，不依赖它 |

## 5. 对应用层改造的建议

### 5.1 先做企业版取舍

这是所有改造的前提。下表列出平台会用到、而又需要企业版许可证的能力：

| 能力 | 用在哪 | 不买许可证时的替代方案 | 建议 |
|---|---|---|---|
| 组织 | 外部客户的多层级管理 | 用团队作为签约主体，层级扁平化 | 先扁平化 |
| 请求、响应大小限制 | 入口防护 | 在 `custom_auth` 里检查请求大小（响应大小较难替代） | 自研请求大小检查 |
| IP 白名单 | 外部 Key 绑定来源 IP | 在 `custom_auth` 里自己检查 | 先确认是否真的需要许可证 |
| Key 轮换 | 外部 Key 的安全 | 控制面签发新 Key、过渡期后吊销旧 Key | 自研 |
| 按 Key 优先级预留配额 | 内部、外部、闲时三档优先级 | 自研准入钩子（`async_pre_call_hook` 读取池负载） | **重点评估**：原生方案更成熟 |
| 管理界面 SSO、JWT | 员工自助登录 | 门户侧做 SSO，网关只认 Key | 自研门户 |
| 审计日志 | 合规 | 控制面记录所有管理操作 | 自研 |
| 按 Key / 团队配置护栏 | 外部租户强制开启内容安全 | 在 `async_pre_call_hook` 里按 `tenant_class` 决定是否调用审核 | 自研 |

**建议**：对外销售之前，正式评估一次企业版许可证的成本，和上表中自研替代方案的工作量放在一起比较。内部上线阶段可以先用开源版加替代方案。

### 5.2 删掉不必自研的项

| 原计划 | 现在的做法 | 依据 |
|---|---|---|
| 自己解决"预算有延迟、挡不住突发" | 用原生的预算预留；预付费客户打开 `fail_closed_budget_enforcement` | 文档 *Budgets, Rate Limits* |
| 自研闲时价格 | 部署上配置 `off_peak_pricing` | 文档 *Off-Peak Pricing* |
| 自研统一加价 | 用 `cost_margin_config`；只有按合同、按客户的差异化定价才放到计量管道 | 文档 *Fee/Price Margin* |
| 自研健康检查和摘除 | 用健康检查驱动的路由加 `allowed_fails_policy` | 文档 *Health Check Driven Routing* |
| 业务面与管理面分离 | 先用 `LITELLM_JOB_ROLE` 分离后台任务；管理接口的网络暴露另外处理 | 文档 *Production best practices* |
| 闲时准入 | 有许可证就用 `dynamic_rate_limiter_v3` 加优先级预留；没有就自研准入钩子 | 文档 *Dynamic TPM/RPM Allocation* |

### 5.3 仍然要写的扩展

| 扩展 | 为什么原生不够 |
|---|---|
| `custom_auth`：请求大小检查、企业身份、（可能的）IP 白名单 | 开源版的大小限制不生效；IP 白名单的许可证要求需要确认 |
| `async_pre_call_hook`：请求 ID、按 `tenant_class` 写档位标签、外部租户强制护栏、（无许可证时的）闲时准入 | Key 上的标签和按 Key 的护栏需要企业版 |
| `async_post_call_failure_hook`：平台错误码 | 原生的 `error.type` 不覆盖供应商错误，错误文本里仍然有供应商原始报文 |
| `async_filter_listed_models`：按租户过滤模型目录 | 原生只有按权限访问控制，目录展示需要按 `tenant_class` 过滤 |
| 计量回调：计费级事件推送到自有管道 | 按合同、按客户的差异化定价不支持；需要和供应商账单、GPU 成本对账 |
| 部署级失败钩子：分段归因 | 原生没有"第几跳、哪一段"的归因视图 |

### 5.4 写钩子时要注意的源码行为

| 行为 | 出处 | 怎么处理 |
|---|---|---|
| `litellm_settings.callbacks` 必须指向**实例**，指向类会导致配置加载失败 | 文档 *Modify / Reject Incoming Requests* | 每个模块导出一个实例 |
| `async_pre_call_hook` 返回字符串时，对聊天接口来说这个字符串会**作为模型的回答**返回给用户，而不是一个错误 | 同上 | 拒绝请求一律抛 `HTTPException`，不返回字符串 |
| `async_moderation_hook` 必须作为护栏注册，模式为 `during_call`，并且使用新的签名 | 同上 | 内容安全用 `CustomGuardrail` |
| 多个回调都实现 `async_filter_listed_models` 时按注册顺序串行执行，模型名必须通过所有回调 | 同上 | 目录过滤只写一个回调 |
| 部署级失败钩子对**每一次尝试**都会触发，包括重试和回退的每一跳；拿到的异常是副本，修改它不影响返回给客户的错误 | 源码 `custom_logger.py` | 归因在这里做，改写错误在请求级失败钩子里做 |
| Rust 前置转发打开时，部分请求不经过 Python 钩子 | 源码 `rust_forward/AGENTS.md` | 保持 `LITELLM_RUST_FIRST` 关闭 |
| 部分配置（Key 标签、护栏、日志等元数据字段）在开源版里通过管理 API 设置会被拒绝 | 源码 `_types.py` 中的 `LiteLLM_ManagementEndpoint_MetadataFields_Premium` | 控制面不要依赖这些字段 |

### 5.5 建议打开的原生配置

| 配置 | 值 | 解决什么问题 |
|---|---|---|
| `general_settings.include_call_id_in_error_body` | `true` | 错误体里带请求 ID |
| `litellm.expose_router_debug_in_errors` | `false` | 错误里不暴露回退目标的名称 |
| `litellm_settings.budget_exceeded_status_code` | 按对外文档统一 | 预算超限的返回码一致 |
| `general_settings.fail_closed_rate_limit_enforcement` | 对外业务开启 | Redis 故障时不放大总限额 |
| `general_settings.fail_closed_budget_enforcement` | 预付费客户开启 | 余额不会被透支 |
| `general_settings.disable_pre_routing_error_logs` | `true` | 被拒绝的重试风暴不刷库 |
| `general_settings.enable_health_check_routing` | `true`，配合 `allowed_fails_policy` | 坏部署提前摘除 |
| `general_settings.cancel_on_disconnect` | `true` | 客户端断开后不再浪费算力 |
| `DISABLE_SCHEMA_UPDATE` | 业务 Pod 上设为 `true` | 迁移由独立任务执行 |
| `LITELLM_JOB_ROLE` | `worker` 和 `serving` 分开部署 | 后台任务不影响请求处理 |
| `LITELLM_RUST_FIRST` | 关闭 | 保证所有请求都经过我们的钩子 |
| `turn_off_message_logging`，并检查 `store_prompts_in_spend_logs` | 不落内容 | 合规 |

## 6. 需要在锁定版本上验证的点

1. 按 Key 的 IP 白名单是否需要许可证：文档列为企业版，源码里没找到许可证检查。
2. `off_peak_pricing`、`cost_margin_config`、Lago 计费回调是否需要许可证：文档没有说明。
3. 按 Key 优先级预留配额的许可证范围：文档只说按 Key 预留需要企业版，没说借用和平分是否也需要。
4. 预算预留对流式请求和批处理请求的实际行为，尤其是批处理接口（文档说批处理提交时不预留整个任务）。
5. 闲时价格按请求**完成时间**计价，跨越窗口边界的长请求会整体按完成时的价格计费，要写进对外的计费规则。
6. 删除 `x-litellm-*` 内部响应头：源码里没有关闭开关，钩子也只能添加响应头。方案见第 7.2 节（自定义启动入口加 ASGI 中间件），流式响应经过中间件的行为要验证。
7. 失败钩子返回的 `HTTPException`，最终的 JSON 结构是什么样子，要用契约测试固定下来。

## 7. 商业化去指纹：对外要抹掉哪些 LiteLLM 痕迹

**目标**：外部客户从接口返回里看不出平台用的是什么网关、什么版本、内部拓扑是什么样。
这既是品牌问题，也是安全问题：版本号和内部地址会让攻击者直接对照已知漏洞。

**合规边界**：LiteLLM 主体是 MIT 许可证，MIT 不要求在运行时的接口返回里保留任何标识，所以抹掉运行时的指纹是允许的。
但 MIT 要求在**软件副本**中保留版权和许可声明：镜像和交付物里的 `LICENSE` 不能删，对客户本地化交付时要放进第三方组件声明（见第 8 节）。

### 7.1 指纹清单（来自源码）

| 类别 | 指纹 | 出处 | 风险 | 处理方式 |
|---|---|---|---|---|
| 响应头 | `x-litellm-version` | `common_request_processing.py` 的 `get_custom_headers` | **高**：暴露版本号 | 删除 |
| 响应头 | `x-litellm-model-api-base`、`x-litellm-model-region`、`x-litellm-model-id`、`x-litellm-model-name` | 同上 | **高**：暴露后端地址和内部部署名 | 删除 |
| 响应头 | `x-litellm-key-spend`、`x-litellm-key-max-budget`、`x-litellm-key-rpm-limit`、`x-litellm-key-tpm-limit` | 同上 | 中：暴露计费和配额信息 | 删除，需要的话用平台自己的头替代 |
| 响应头 | `x-litellm-response-cost*`（含成本、加价、折扣金额） | 同上 | **高**：对外销售时暴露成本价和毛利 | 删除 |
| 响应头 | `x-litellm-response-duration-ms`、`x-litellm-overhead-duration-ms`、`x-litellm-timing-*`、`x-litellm-attempted-fallbacks`、`x-litellm-cache-key` 等 | 同上 | 中：暴露内部耗时和回退情况 | 删除 |
| 响应头 | `x-litellm-call-id` | 同上 | 低：只是请求 ID，但名字带品牌 | 改名为平台的 `x-request-id` |
| 错误文本 | `litellm.RateLimitError:`、`litellm.BadRequestError:`、`litellm.Timeout:` 等前缀 | `exceptions.py`：每个异常类都把 `litellm.<类名>:` 拼在消息前面 | 中 | 失败钩子里按错误码目录整体替换文案 |
| 错误文本 | `LiteLLM Retried: N times`、回退目标名称 | 路由器；`expose_router_debug_in_errors` 默认开启 | 中：暴露重试和回退策略 | 关闭 `expose_router_debug_in_errors`，再整体替换文案 |
| 错误文本 | `<Provider>Exception`、供应商原始报文、内网地址 | 供应商适配层 | **高** | 整体替换文案，原始报文只进日志 |
| 错误文本 | `No LiteLLM Virtual Key pass`、`docs.litellm.ai` 文档链接等鉴权提示 | `auth/` | 中 | 整体替换文案 |
| 错误字段 | `error.type` 的取值（如 `token_not_found_in_db`）、Anthropic 路由的 `litellm_error_type`、`provider_specific_fields` | 错误体 | 中：取值本身就是 LiteLLM 特有的 | 映射为平台错误码，去掉这些字段 |
| 接口 | `/docs`、`/redoc`、`/openapi.json`（标题 "LiteLLM API"）、`/` 根路径 | `proxy_server.py`；自定义文档标题（`DOCS_TITLE`）是**企业版**能力 | 中：直接暴露产品 | 外部入口只放行 `/v1/*`；设置 `NO_DOCS` 关闭文档页 |
| 接口 | 管理界面 `/ui`、管理 API（`/key/*`、`/team/*`、`/model/info` 等） | `proxy_server.py`、`management_endpoints/` | **高** | 外部入口不放行；内部也只在管理网段开放；可以设置 `DISABLE_ADMIN_UI` |
| 接口 | `/health/*`（就绪检查会返回 `litellm_version`）、`/metrics`（指标名以 `litellm_` 开头） | `health_endpoints/`、Prometheus | 中 | 只对集群内开放 |
| 接口 | `/v1/models` 返回内容 | 模型列表 | 低 | 用 `async_filter_listed_models` 只返回逻辑名 |
| 请求头 | `x-litellm-api-key`、`x-litellm-trace-id`、`x-litellm-priority` 等客户端可以发送的头 | 鉴权与路由 | 低：外部文档里不要提 | 对外文档只写标准的 `Authorization` |
| Key 格式 | 虚拟 Key 默认以 `sk-` 开头 | Key 生成 | 低：和多家平台相同 | 可以由控制面签发带平台前缀的 Key |

### 7.2 怎么抹

响应头和错误体是指纹的主要来源，但 LiteLLM 没有关闭这些响应头的配置项，钩子也只能**添加**响应头，不能删除。
在不改源码、不加第二个网关的前提下，推荐的做法是：

**用我们自己的启动入口，在同一个进程里包一层 ASGI 中间件。** 平台镜像不用 `litellm` 命令启动，而是用 `uvicorn maas_ext.entry:app` 启动。
`maas_ext.entry` 导入 LiteLLM 的 `app`，包上一层中间件，负责三件事：

1. 删除所有 `x-litellm-*` 响应头，改写为平台的白名单头（`x-request-id`、限流剩余量等）；
2. 兜底改写错误体：如果失败钩子漏掉了某个错误，这一层确保对外的错误里没有 `litellm` 字样和供应商原始报文；
3. 外部入口只放行 `/v1/*`。

这一层和 LiteLLM 在同一个进程里，请求不多经过一跳，所以不违反单网关原则。LiteLLM 支持通过 `CONFIG_FILE_PATH` 环境变量加载配置，用自定义入口启动是可行的。
代价是放弃 LiteLLM 自带的启动器（包括 Rust 前置转发，这一项本来就要关），而且要在锁定版本上验证流式响应经过这一层时行为正确。

**错误文案的处理分两层**：失败钩子负责按错误码目录生成正式的错误体（第 5.4 节）；中间件只做兜底检查，发现漏网的指纹就替换为通用错误，并告警。

## 8. 许可证合规与企业版价格

> 以下是根据许可证原文做的工程判断，**不构成法律意见**。对外销售和对客户本地化交付之前，要请法务审一遍。

**业务前提**：平台本身不对外出售或交付，只对外出售 token（以 API 服务的形式）。这意味着 LiteLLM 的软件副本不会交到客户手里，
MIT 关于"在副本中保留声明"的义务只在内部镜像和代码仓库层面适用；企业版许可证的问题则变成"是否允许用它向外部客户**提供服务**"。

### 8.1 许可证原文怎么说

仓库根目录的 `LICENSE` 把代码分成两部分：

| 部分 | 许可证 | 允许 | 限制 |
|---|---|---|---|
| `litellm/enterprise/` 目录之外的全部代码 | MIT | 商用、修改、再分发、销售，都可以 | 软件副本里必须保留版权和许可声明 |
| `litellm/enterprise/` 目录 | BerriAI 企业许可证 | 开发和测试时可以复制、修改 | **生产使用必须持有有效许可证**；对它的修改归 BerriAI 所有，没有许可证也不能使用；禁止复制、合并、发布、分发、再许可或销售 |

### 8.2 自己重写企业版功能，会不会违规

分三种情况：

| 做法 | 判断 | 理由 |
|---|---|---|
| 按公开的产品文档，**独立**实现同样的功能，例如自己写组织层级、请求大小检查、Key 轮换、审计日志 | 一般不违规 | 著作权保护的是代码的表达，不保护功能和思路。前提是独立实现：负责实现的人不读 `litellm/enterprise/` 的源码，需求只来自公开文档，并保留设计和开发记录以备举证 |
| 参照或翻译 `litellm/enterprise/` 的源码来写 | **违规** | 这属于复制或改编受企业许可证保护的代码 |
| 修改 MIT 部分代码里的许可证检查（例如删掉 `premium_user` 判断），让企业版功能在开源版里生效 | 法律上有争议，工程上不建议 | 如果这项功能的代码本身在 MIT 部分，MIT 允许修改；但如果功能实际调用了 `enterprise/` 目录的代码，就是在没有许可证的情况下生产使用企业版代码，属于违规。同时这和"不改源码"的原则冲突，每次升级都要重新打补丁，客户做技术尽调时也是一个明显的风险点 |

**建议**：

1. 企业版功能要么买许可证，要么在扩展层**独立实现**，不走"改许可证检查"的路。
2. 平台镜像在没有许可证时，不安装、不启用 `litellm/enterprise/` 里的代码（它在 pip 上是单独的 `litellm-enterprise` 包），并在构建流水线里检查这一点。
3. 负责实现替代功能的工程师不读 `litellm/enterprise/` 的源码。本文档的分析只读了 MIT 部分的代码和公开文档。
4. 产品名称和对外宣传里不使用 "LiteLLM" 商标；内部镜像和代码仓库保留 LiteLLM 的 MIT 许可声明。平台不对外交付，所以不涉及向客户提供第三方组件声明。
5. 如果申请软件著作权，只申请自研的部分（控制面、扩展层），不要把 LiteLLM 的代码算进去（见 8.4）。

### 8.3 企业版要多少钱

**官方没有公开价格。** 官方定价页的说法是：按年签约，价格取决于**每年的网关请求量、部署架构和支持要求**，从不按 token 收费，量大有折扣；
可以申请 30 天的试用许可证；可以直接采购，也可以通过 AWS 或 Azure Marketplace 走私有报价（AWS 上的标价是占位用的 0.01 美元）。

第三方文章里的估算，仅供参考：

| 来源 | 说法 | 日期 |
|---|---|---|
| Forgebench | Standard 版"起价每年 30,000 美元"；Scale 版按请求量、架构和支持要求定制报价 | 2026-10 |
| TrueFoundry | Premium 约每年 30,000 美元（每月 2,500 美元）；Basic 每月 250 美元；作者注明这是"公开引用的估算"，LiteLLM 没有标准价格 | 2026-10 更新 |

**对我们这种规模的判断**：内部大规模使用加对外销售，多半落在需要定制报价的档位：请求量大、可能多区域部署，还要 7×24 支持和 SLA。
每年 30,000 美元只能当**下限**来看，实际价格要拿到报价才知道。

**询价时要问清楚的事**：

1. 计价依据：每年的请求量怎么计算，超出后怎么收费。
2. **许可证是否允许用它向外部客户提供 token 服务。** 平台本身不卖，但外部客户的请求会经过它，这一点必须写进合同。
3. 部署形态：多集群、多区域、内网隔离部署是否额外收费。
4. 用户数和团队数的上限（源码里的许可证校验包含用户数和团队数上限）。
5. 支持等级和响应时间。

**决策方法**：把第 5.1 节里需要企业版的功能逐项估算自研工作量，和报价放在一起比较。自研的不只是开发成本，还有每次 LiteLLM 升级后的回归成本。

### 8.4 内部自研系统要不要申请软件著作权

依据《计算机软件保护条例》：

- 软件著作权**自开发完成之日起自动产生**，不论是否发表（第五条、第十四条）。**登记是自愿的**，不登记也受保护（第七条）。
- 登记证书是权属的**初步证明**：发生侵权或权属纠纷时，举证会容易很多。
- 员工为完成工作任务开发的软件，著作权归单位（第十三条）。外包或合作开发的部分，权属按合同约定，所以合同里要有明确的权属条款。

所以，**内部使用的系统不是必须申请**。值得申请的情况：

| 情况 | 为什么 |
|---|---|
| 公司要申报高新技术企业，或者做软件企业认定 | 知识产权是评分项，软著是最常用的一类 |
| 要享受软件产品增值税即征即退等税收优惠 | 需要软著和检测报告（对外销售的软件产品才适用；只卖 token 的服务一般不适用） |
| 参加政府项目申报、招投标 | 常被列为资质材料 |
| 担心核心模块被离职员工或合作方带走 | 登记证书是举证材料；同时配合商业秘密保护措施 |

注意事项：

1. 只登记**自研**的部分。LiteLLM 是第三方开源代码，不能作为自己的作品登记。
2. 登记要提交部分源代码。涉及商业秘密的，可以按规定做例外交存，减少源代码公开。
3. 内部系统更常用的保护方式是**商业秘密**：访问控制、保密协议、代码仓库审计。软著和商业秘密可以同时使用。

### 8.5 对外卖 token 要办哪些资质（中国境内，待法务确认）

> 依据：《生成式人工智能服务管理暂行办法》《互联网信息服务深度合成管理规定》《人工智能生成合成内容标识办法》《互联网信息服务管理办法》，
> 以及律所和合规机构 2026 年的公开解读。其中一部分来自合规咨询机构的文章，属于行业惯例口径，**不是监管部门的正式答复**。
> 具体以属地网信办、通信管理局的口径为准，办理前请法务或专业机构确认。

**先回答三个判定问题**，它们决定了要办哪些：

1. **是否面向境内公众提供服务？** 只卖给签约的企业客户，和在网上公开让任何人注册购买，适用的义务不同。
2. **模型是谁的、有没有实质性训练？** 自研或者微调过的模型，和原样部署开源模型或转售别人的模型，走的程序不同。
3. **卖的是什么？** 卖 token（API 调用）和出租 GPU 算力，需要的电信资质不同。

**资质清单**

| 资质或程序 | 什么情况下要办 | 受理部门 | 对我们 |
|---|---|---|---|
| 增值电信业务经营许可证（B25 信息服务业务，俗称 ICP 经营许可证） | 通过互联网**收费**提供信息服务；预充值、按量计费都算。只做 ICP 备案不够 | 省级通信管理局 | **基本必办**。注意它对外资持股比例有限制，要看由哪个主体来经营 |
| 生成式人工智能服务**备案** | 自研模型，或者对开源模型做了微调、继续训练等实质性训练，并面向公众提供服务 | 属地网信办初审，国家网信办复审 | 如果对开源模型做了微调再对外卖，**大概率要办**；材料最重（训练语料来源、安全评估、测试题库等） |
| 生成式人工智能服务**登记** | 调用已经备案的模型，对外提供应用或功能，没有实质性训练 | 属地省级网信办 | 转售已备案模型（包括通过 API 接入的国内模型）时办 |
| 算法备案（深度合成） | 深度合成服务提供者，以及**技术支持者**。对企业提供模型 API，通常被认定为技术支持者 | 网信办备案系统 | **基本必办**。2026 年 11 月 9 日起，生成式 AI、算法、深度合成等备案已经合并到"互联网新技术新应用信息服务备案系统"统一入口 |
| 安全评估 | 具有舆论属性或者社会动员能力的服务 | 网信办 | 纯企业 API 一般不涉及，由法务判断 |
| 网络安全等级保护 | 对外提供服务的信息系统 | 属地公安网安部门 | **必办**。建议核心系统按三级做 |
| 生成合成内容标识 | 2025 年 9 月 1 日起施行的《人工智能生成合成内容标识办法》，以及配套国家标准 | — | 不是许可，是持续义务。纯 API 场景下怎么落实（例如在响应里加元数据标识、在协议里约定由客户落实显式标识）要和法务确定 |
| 数据出境安全评估或标准合同 | 把境内数据传到境外，例如路由到境外模型 | 网信办 | 不接境外模型就不涉及 |
| 互联网数据中心业务许可证（B11，含互联网资源协作服务） | 对外**出租 GPU 裸金属或云主机** | 通信管理局 | 只卖 token 一般不需要；如果以后要卖算力，就要办 |
| 在线数据处理与交易处理业务许可证（B21） | 平台撮合第三方买卖双方并自动分账 | 通信管理局 | 自营卖 token 不需要 |

**三种模型来源对应的路径**

| 模型来源 | 生成式 AI 程序 | 其他 |
|---|---|---|
| 自建部署开源模型并做了微调 | 备案 | ICP 经营许可证、算法备案、等保、内容标识 |
| 自建部署开源模型，原样使用、不微调 | **口径不统一**：公开解读里没有一致结论，有的按备案、有的按登记处理。**需要向属地网信办确认** | 同上 |
| 转售通过 API 接入的、已经备案的国内模型 | 登记 | 同上 |

**只卖给企业客户是否可以豁免？** 《生成式人工智能服务管理暂行办法》适用于"向境内公众提供"服务，只在企业内部使用、不对外的服务可以不适用。
但公开解读普遍把"对外公开的企业服务"也当作面向公众。所以如果平台在网上公开售卖 token，**不要指望按企业客户豁免**；
只对少数签约客户定向提供时能否豁免，要由法务和属地网信办确认。

**建议的办理顺序**

1. 先确定经营主体（集团本身，还是新设或已有的子公司），因为增值电信许可证和各项备案都要落在同一个主体上。
2. 并行启动等保测评和 ICP 经营许可证申请，这两项周期长，而且是其他程序的常见前置材料。
3. 确定模型策略（是否微调、用哪些开源模型、是否转售），然后向属地网信办确认走备案还是登记，同时办理算法备案。
4. 内容标识、用户协议、可接受使用政策、违规内容处置流程，在开放售卖之前落实到平台和合同里。

在平台设计上，这些资质要求会落到：内容安全护栏对外部租户强制开启（第 5.8 节）、不落内容和数据保留期限、审计日志、按客户的用量举证。

## 9. 参考

- 源码：<https://github.com/BerriAI/litellm>（提交 `be0b0c8`）
- Life of a Request：<https://docs.litellm.ai/docs/proxy/architecture>
- Modify / Reject Incoming Requests：<https://docs.litellm.ai/docs/proxy/call_hooks>
- Custom Auth：<https://docs.litellm.ai/docs/proxy/custom_auth>
- Budgets, Rate Limits：<https://docs.litellm.ai/docs/proxy/users>
- Dynamic TPM/RPM Allocation：<https://docs.litellm.ai/docs/proxy/dynamic_rate_limit>
- Multi-Tenant Architecture：<https://docs.litellm.ai/docs/proxy/multi_tenant_architecture>
- Customer Management：<https://docs.litellm.ai/docs/proxy/customers>
- Off-Peak Pricing：<https://docs.litellm.ai/docs/proxy/off_peak_pricing>
- Fee/Price Margin：<https://docs.litellm.ai/docs/proxy/provider_margins>
- Custom LLM Pricing：<https://docs.litellm.ai/docs/proxy/custom_pricing>
- Error Reference：<https://docs.litellm.ai/docs/proxy/error_reference>
- Health Check Driven Routing：<https://docs.litellm.ai/docs/proxy/health_check_routing>
- Production best practices：<https://docs.litellm.ai/docs/proxy/prod>
- What is stored in the DB：<https://docs.litellm.ai/docs/proxy/db_info>
- Enterprise：<https://docs.litellm.ai/docs/enterprise>
- 官方定价页：<https://www.litellm.ai/pricing>
- 许可证原文：仓库根目录 `LICENSE`、`litellm/enterprise/LICENSE.md`
- 合规参考：<https://jianshenlaw.com/articles/generative-ai-filing-data-2026-jul-aug/>、<https://zhongsenqifu.com/posts/damoxing-juhe-maas-pingtai-hegui>、<https://cloud.tencent.com/developer/article/2670337>、<https://www.cac.gov.cn/2025-03/14/c_1743654685899683.htm>
- 第三方价格估算：<https://forgebench.ai/blog/litellm-enterprise-in-production-architecture-cost-and-governance>、<https://www.truefoundry.com/blog/litellm-enterprise-pricing-tco-vs-truefoundry>
