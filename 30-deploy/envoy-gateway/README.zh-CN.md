# 入口归谁：Ingress 还是 Envoy Gateway

[English](README.md) · **简体中文**

AI 网关进客户 VPC 时，第一个要定的不是模型路由，而是：内网负载均衡由谁创建，请求经过哪个数据面。
在华为云 CCE 上有三种答案，它们的行为差异，文档里并不会讲清楚。

这篇先对比三条路径，再展开 Envoy Gateway —— 因为只有它能改写响应，也只有它会让一份坏策略把
所有路由变成 500。

## 三种拿到内网地址的方式

| 模式 | ELB 由谁创建 | 数据面 | TLS | 来源限制 |
|---|---|---|---|---|
| Ingress | CCE ELB Ingress 控制器，按注解创建 | Ingress 控制器 → Service | ELB 监听器 | ELB 监听器 ACL |
| Gateway | CCE Envoy Gateway 插件，按 `Gateway` 创建 | Envoy → HTTPRoute → Service | Gateway TLS（取决于 chart） | 仅 VPC 级 |
| Standalone | Terraform 单独创建 | 绑定到它的任意 Service | 按监听器 | 按监听器 |

这不是个装饰性的选择。它决定了 TLS 在哪里终止、能不能在负载均衡层限来源、以及有没有一个地方
可以改响应头。

## Ingress 路径

控制器按注解创建独享的内网 ELB，ELB 的生命周期跟着 Ingress 走。

```yaml
apiVersion: networking.k8s.io/v1
kind: Ingress
metadata:
  name: litellm
  annotations:
    kubernetes.io/elb.class: performance
    kubernetes.io/elb.port: "443"
    kubernetes.io/elb.autocreate: |
      {"type":"inner","elb_virsubnet_ids":["<frontend-subnet>"],
       "l7_flavor_name":"<l7-flavor>"}
spec:
  ingressClassName: cce
  rules:
    - http:
        paths:
          - path: /
            pathType: Prefix
            backend:
              service: { name: litellm, port: { number: 4000 } }
```

这是最朴素的一条路，而朴素在这里是优点：监听器 ACL 可用，TLS 是监听器设置，ELB 是 L7 规格，
以后真需要按路径分流也不用换方案。

## Envoy Gateway 路径

CCE 的 Envoy Gateway 插件会协调四个对象：`Gateway` 是入口，`HTTPRoute` 是路由，
`EnvoyProxy` 承载 ELB 参数，`EnvoyExtensionPolicy` 才是真正有意思的地方。

```yaml
apiVersion: gateway.networking.k8s.io/v1
kind: Gateway
metadata: { name: litellm-gateway }
spec:
  gatewayClassName: envoy-gateway
  infrastructure:
    parametersRef: { group: gateway.envoyproxy.io, kind: EnvoyProxy, name: litellm-proxy }
  listeners:
    - name: http
      port: 80
      protocol: HTTP
      allowedRoutes: { namespaces: { from: Same } }
---
apiVersion: gateway.envoyproxy.io/v1alpha1
kind: EnvoyProxy
metadata: { name: litellm-proxy }
spec:
  provider:
    type: Kubernetes
    kubernetes:
      envoyService:
        type: LoadBalancer          # 插件据此创建内网 ELB
        annotations:
          kubernetes.io/elb.envoy.autocreate: |
            {"type":"inner","elb_virsubnet_ids":["<frontend-subnet>"],
             "l4_flavor_name":"<l4-flavor>"}
```

一条路由就够了：所有请求都进 LiteLLM 的 Service。模型选择发生在 LiteLLM 内部（`config.yaml`），
不在网关，所以没有按模型分路径。

```yaml
apiVersion: gateway.networking.k8s.io/v1
kind: HTTPRoute
metadata: { name: litellm }
spec:
  parentRefs: [{ name: litellm-gateway }]
  rules:
    - matches: [{ path: { type: PathPrefix, value: / } }]
      backendRefs: [{ kind: Service, name: litellm, port: 4000 }]
```

## 用 Envoy 的真正理由：响应头白名单

LiteLLM 会返回一批调用方不该看到的头：`x-litellm-model-api-base` 是内网地址，`x-litellm-*`
暴露模型 id、成本、重试次数，上游厂商还会加上自己的 `llm_provider-*`。网关如果是共享服务，
这些头就是泄漏。

黑名单会腐烂。LiteLLM 每个版本都会加头，新加的那个会一直漏，直到有人发现。白名单反过来：
不在名单里的一律丢弃，新增的头默认就被挡住。

```lua
-- envoy_on_response，简化版
local KEEP = { ["content-type"]=true, ["content-length"]=true,
               ["transfer-encoding"]=true, ["content-encoding"]=true,
               ["location"]=true, ["retry-after"]=true }

local drop = {}
for key in pairs(headers) do            -- 不是 forEach()：Envoy 没有这个方法
  local name = string.lower(key)
  if name:sub(1, 1) ~= ":" and not KEEP[name]
     and name ~= "x-litellm-call-id" then
    drop[#drop + 1] = key
  end
end
for _, key in ipairs(drop) do headers:remove(key) end
headers:add("x-hwc-call-id", call_id)   -- 唯一值得保留的头，改名后透出
```

踩过之后值得记下的三点：

- **Envoy 的 Lua header map 不是普通 table。** 校验器里没有 `forEach()` 和可调用的 `size()`；
  用了它们，策略会变成 `Invalid`，而无效策略会让 Envoy Gateway 对所有路由回 500。用 `pairs(headers)`。
- **框架头必须保留。** 丢掉 `content-length`、`transfer-encoding`、`content-encoding` 会破坏 SSE、
  gzip 和重定向；丢掉 `retry-after` 会破坏 429 客户端。
- **UI 路径要单独放行。** `/ui`、`/login`、`/sso` 需要 cookie 与防点击劫持头，JSON API 不需要。
  按 `:path` 分支，维护两份白名单。

在一次测试部署里量到的效果：直接调 Service 返回了 21 个 `x-litellm-*` 头；同样一次调用经过
Envoy 后，`x-litellm-*` 一个都没有，只留下改名后的 `x-hwc-call-id`。

## 你会失去什么

- **没有监听器 ACL。** 插件创建的 ELB 没有 `elb.acl-*` 注解，来源限制变成 VPC 安全组/NACL 的事。
- **Gateway 上的 TLS 是 chart 工作量，不是一个开关。** 这套 chart 的 Gateway 监听器是 HTTP；
  今天的 TLS 终止在 Ingress 路径。
- **多一跳、多一个部署。** Envoy 数据面跑在集群里，占容量。
- **L4 规格，不是 L7。** Envoy 的 Service 是 TCP `LoadBalancer`，区域校验的是 L4 规格名。
- **策略失败是关闭的。** 一份坏掉的 Lua 策略会让所有路由 500。要检查 `EnvoyExtensionPolicy`
  状态是不是 `Accepted`，而不是只看 ELB 有没有响应。

## 怎么选

要在负载均衡层终止 TLS、要在那里限来源、或者根本不需要改响应 —— 选 Ingress。网关被多个团队共享、
响应必须净化，并且能接受 VPC 级来源控制 —— 选 Envoy Gateway。地址必须由集群外的系统管理 ——
选独立 ELB。

我见过最多的错误是：为了改响应头选了 Envoy 路径，然后发现 TLS 和 ACL 不再是负载均衡的能力。
这些能力不会在模式之间迁移，你得先知道自己在换掉什么。
