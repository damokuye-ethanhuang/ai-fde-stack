# Playbooks（操作手册）

[English](README.md) · **简体中文**

Playbook 是凌晨两点在客户现场翻开的东西。每篇都是"阶段 + 退出条件 + 检查清单"，
不是概念科普。

## 索引

| 手册 | 什么时候用 | English |
|---|---|---|
| [现场交付](field-delivery.zh-CN.md) | 把运行时装进客户网络：单节点 Compose 或双节点 K3s | [field delivery](field-delivery.md) |
| [飞书作为对话入口](integrations/feishu.zh-CN.md) | 客户想在飞书里直接提问（目前需要另做桥接服务） | [English](integrations/feishu.md) |

计划中（见 [TOPICS.zh-CN.md](../TOPICS.zh-CN.md) 待写清单）：

- 不停机换模型 —— 灰度在网关层做，不在应用层
- 多租户 Key 隔离 —— 虚拟 Key、团队预算、泄露路径
- 升级一个正在跑的部署 —— 升级前后各查什么

## 什么样的手册才可用

1. **每个阶段都有退出条件。** "装好了"不是退出条件；从客户网络内部 `curl /v1/models` 拿到模型列表才是。
2. **命令可以直接复制。** 不要留下需要凌晨两点去猜的占位符。
3. **有故障附录。** 五件会出事的事，**先写症状** —— 你会按症状搜索，而不是按原因。
4. **清单能一屏放下。** 要滚动才能看完的清单，会被跳过。

## 怎么写新的一篇

先在 [TOPICS.zh-CN.md](../TOPICS.zh-CN.md) 加行，再在这里建 `X.zh-CN.md` + `X.md`，
保持结构：阶段 → 命令 → 退出条件 → 故障附录。
