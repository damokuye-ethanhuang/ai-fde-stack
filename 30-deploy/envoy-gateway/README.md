# Who owns the load balancer: Ingress or Envoy Gateway

**English** · [简体中文](README.zh-CN.md)

When an AI gateway goes into a customer VPC, the first architectural question is not the model
routing. It is who creates the internal load balancer, and which data plane sees the request. On
Huawei Cloud CCE there are three answers, and they behave differently in ways the documentation
does not spell out.

This note compares them, then goes deep on the Envoy Gateway path — because that is the one that
lets you rewrite the response on the way out, and the one where a bad policy turns every route into
a 500.

## Three ways to get an internal address

| Mode | Who creates the ELB | Data plane | TLS | Source restriction |
|---|---|---|---|---|
| Ingress | CCE ELB Ingress controller, from annotations | ingress-nginx-equivalent controller → Service | ELB listener | ELB listener ACL |
| Gateway | CCE Envoy Gateway add-on, from the `Gateway` | Envoy → HTTPRoute → Service | Gateway TLS (chart-dependent) | VPC-level only |
| Standalone | Terraform, separately | whatever Service is bound to it | per listener | per listener |

The choice is not cosmetic. It decides where TLS terminates, whether you can restrict source IPs at
the load balancer, and whether you get a place to rewrite headers.

## The Ingress path

The controller creates a dedicated internal ELB from the annotations, and the ELB's lifetime is the
Ingress object's lifetime.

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

It is the boring option, and boring is a feature here: listener ACLs work, TLS is a listener
setting, and the ELB is an L7 flavor so the controller can do path routing later if it is needed.

## The Envoy Gateway path

The CCE Envoy Gateway add-on reconciles four objects. The `Gateway` is the entry point; the
`HTTPRoute` is the routing rule; the `EnvoyProxy` carries the ELB parameters; the
`EnvoyExtensionPolicy` is where the interesting part happens.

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
        type: LoadBalancer          # the add-on turns this into an internal ELB
        annotations:
          kubernetes.io/elb.envoy.autocreate: |
            {"type":"inner","elb_virsubnet_ids":["<frontend-subnet>"],
             "l4_flavor_name":"<l4-flavor>"}
```

One route is enough: everything goes to the LiteLLM Service. Model selection happens inside
LiteLLM, not in the gateway, so there is no per-model path.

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

## The reason to use Envoy at all: the response header allow-list

LiteLLM returns a lot of headers a caller should never see: `x-litellm-model-api-base` is an
internal URL, `x-litellm-*` exposes model ids, cost and retry counts, and upstream providers add
their own `llm_provider-*` headers. If the gateway is a shared service, those headers are a leak.

A deny-list rots. LiteLLM adds headers between releases, and each new one leaks until someone
notices. The allow-list drops anything not explicitly kept, so a new header is dropped by default.

```lua
-- envoy_on_response, simplified
local KEEP = { ["content-type"]=true, ["content-length"]=true,
               ["transfer-encoding"]=true, ["content-encoding"]=true,
               ["location"]=true, ["retry-after"]=true }

local drop = {}
for key in pairs(headers) do            -- NOT forEach(): that method does not exist
  local name = string.lower(key)
  if name:sub(1, 1) ~= ":" and not KEEP[name]
     and name ~= "x-litellm-call-id" then
    drop[#drop + 1] = key
  end
end
for _, key in ipairs(drop) do headers:remove(key) end
headers:add("x-hwc-call-id", call_id)   -- the one header worth keeping, renamed
```

Three practical notes from getting this wrong:

- **Envoy's Lua header map is not a plain table.** `forEach()` and `size()` are not available in the
  validator; using them makes the policy `Invalid`, and an invalid policy makes Envoy Gateway
  answer every route with a 500. Use `pairs(headers)`.
- **Keep the framing headers.** Dropping `content-length`, `transfer-encoding` or
  `content-encoding` breaks SSE, gzip and redirects; dropping `retry-after` breaks a 429 client.
- **Keep the UI path different.** `/ui`, `/login` and `/sso` need the cookie and clickjacking
  headers; the JSON API does not. Branch on `:path` and keep two allow-lists.

The measured result of the filter on a test deployment: a call straight to the Service returned
21 `x-litellm-*` headers; the same call through Envoy returned no `x-litellm-*` header at all, and
the correlation id as `x-hwc-call-id`.

## What you give up

- **No listener ACL.** The add-on's ELB has no `elb.acl-*` listener annotations; source restriction
  is a VPC security group or NACL decision, not a load balancer one.
- **TLS on the Gateway is chart work, not a flag.** In this chart the Gateway listener is HTTP; the
  Ingress path is where TLS terminates today.
- **One more hop and one more deployment.** The Envoy data plane runs in the cluster and consumes
  capacity.
- **An L4 ELB flavor, not L7.** The Envoy Service is a TCP `LoadBalancer`, so the region validates
  the L4 flavor name.
- **Fail-closed policy.** A broken Lua policy takes every route down with a 500. Check the
  `EnvoyExtensionPolicy` status is `Accepted`, not just that the ELB answers.

## How to choose

Choose Ingress when TLS is terminated at the load balancer, when source restriction must be
enforced there, or when you have no need to touch the response. Choose Envoy Gateway when the
gateway is shared by teams and the response has to be sanitised, and when you can accept VPC-level
source control. Choose a separate ELB when something outside the cluster needs to own the address.

The mistake I see most often is choosing the Envoy path for the header rewriting and then being
surprised that TLS and ACLs stopped being load balancer features. Those capabilities do not move
between modes; you have to know which ones you are trading.
