# 现场交付手册：把 Agent 运行时装进客户网络

[English](field-delivery.md) · **简体中文**

> 对应运行时 2.1.1 · 最后更新 2026-12-27

这篇讲从“演示通过”到“客户自己在用”之间的四个阶段。每个阶段都有命令、退出条件和一屏能看完的清单，
最后是按症状查的故障附录。运行时本身怎么工作（架构、管理后台、成本控制）见
[运行时 README](../20-runtime/README.zh-CN.md)。

两条安装路径，出发前先定好走哪条：

| 路径 | 什么时候选 | 状态 |
|---|---|---|
| **A. 单节点 Docker Compose** | 默认；POC、试点、客户只给一台机器 | 可直接使用 |
| **B. 双节点 K3s** | 客户要求高可用，且没有自己的 K8s | 可用，但有三处已知缺口，按本文的补救步骤做 |

客户已经有自己的 K8s 和镜像仓库时，两条都不走，看[在客户内网 K8s 上部署](../30-deploy/airgap-delivery/README.zh-CN.md)。

## 四个阶段

| 阶段 | 在哪里 | 退出条件 |
|---|---|---|
| 1. 打包 | 你的电脑或任意有网的机器 | 一个 `.tar.gz`，里面有所有镜像和部署文件，现场不需要再下载任何东西 |
| 2. 安装 | 客户服务器 | 在客户网络内部 `curl /v1/models` 能拿到 Agent 列表 |
| 3. 配置 | 管理后台或 `agents.yaml` | 一个 Agent 用真实网关回答了**客户自己出的**问题 |
| 4. 交接 | 客户的对话客户端 | 客户的客户端能流式对话，交接文档已经留下 |

---

## 阶段 1：打包（出发前）

```bash
git clone https://github.com/damokuye-ethanhuang/ai-fde-stack
cd ai-fde-stack
```

**只走路径 A**：直接打包。

```bash
bash scripts/build-offline-package.sh          # 默认版本 2.1.1
# → packages/ai-fde-stack_2.1.1_<日期>.tar.gz
```

**要走路径 B**：打包前先准备 K3s 的离线文件和渲染好的清单。打包脚本会把 `30-deploy/k3s/`
整个目录复制进包，所以这些文件都要放在那里，顺序不能反。

```bash
# 1) K3s 二进制、airgap 镜像、安装脚本 → 30-deploy/k3s/images/
bash 30-deploy/k3s/download.sh

# 2) 缺口 1：生成的安装脚本会在现场 curl get.k3s.io，离线环境会失败。先把它下载下来
curl -sfL https://get.k3s.io -o 30-deploy/k3s/images/install.sh

# 3) 现场通常没有 helm，在这里渲染成一个普通 YAML。密钥不放进去（secrets.create=false），
#    现场再单独创建；Postgres 密码会写进渲染结果，所以这个文件按含凭据的文件保管
export PG_PASSWORD="$(openssl rand -hex 16)"     # 记下来，现场还要用
export GATEWAY_URL="https://gateway.example.internal"   # 客户的 OpenAI 兼容网关，不知道就先留着，现场改
helm template ai-fde-stack 30-deploy/helm/ai-fde-stack --namespace ai-fde-stack \
  --set secrets.create=false \
  --set postgresql.password="$PG_PASSWORD" \
  --set agent.env.LITELLM_API_BASE="$GATEWAY_URL" \
  --set ingress.host=agent.local \
  > 30-deploy/k3s/rendered.yaml

# 4) 打包
bash scripts/build-offline-package.sh
```

清单：

- [ ] 包里有 `images/ai-fde-stack.tar` 和 `images/postgres16.tar`
- [ ] `.env.example` 里没有真实的 key
- [ ] 路径 B：`deploy/k3s/images/` 里有 `k3s`、airgap 镜像、`install.sh`、两个安装脚本，`deploy/k3s/rendered.yaml` 存在
- [ ] 已经问到：客户网关地址和端口、网关的 key、能用哪个域名或 IP 访问

**退出条件**：拿着这一个 `.tar.gz`，断网也能完成阶段 2。

---

## 阶段 2：安装

先把包传上去并解压：

```bash
scp packages/ai-fde-stack_*.tar.gz your-user@customer-host:~/
ssh your-user@customer-host
tar xzf ai-fde-stack_*.tar.gz
cd ai-fde-stack_2.1.1_*/
```

### 路径 A：单节点 Docker Compose

```bash
for f in images/*.tar; do docker load -i "$f"; done

cp config/.env.example .env      # docker compose 读的是当前目录的 .env
vi .env
#   LITELLM_API_BASE   客户网关地址（必填）
#   LITELLM_API_KEY    网关要求鉴权时必填
#   ADMIN_TOKEN        要用管理后台就必填，不填 /admin 返回 503
#   POSTGRES_PASSWORD  改掉 change-me（compose 会用它拼出 DATABASE_URL）
#   TAVILY_API_KEY     可不填；不填时把 Agent 的搜索工具关掉，见阶段 3

docker compose up -d
curl -s http://127.0.0.1:8000/              # → {"service":"AI FDE Stack · Agent Runtime","version":"2.1.1",...}
curl -s http://127.0.0.1:8000/v1/models     # → Agent 列表
```

### 路径 B：双节点 K3s

三处已知缺口，下面的命令已经包含补救：

1. 安装脚本会在线下载 get.k3s.io（阶段 1 已下载 `install.sh`，这里改成读本地文件）。
2. master 安装脚本带了 `--disable=traefik`，而清单里的 Ingress 用的正是 traefik，不改就从集群外访问不到。
3. 打包脚本只用 `docker save` 导出镜像，K3s 用的是 containerd，要在**每个节点**单独导入。

```bash
# —— master 节点 ——
cd deploy/k3s/images
sed -i 's#curl -sfL https://get.k3s.io |#cat install.sh |#' install-k3s-*.sh   # 缺口 1
sed -i '/--disable=traefik/d' install-k3s-master.sh                            # 缺口 2
bash install-k3s-master.sh
cd ../../..

# —— 每个 worker 节点：把整个解压目录拷过去，同样执行两条 sed，然后 ——
#   cd deploy/k3s/images && bash install-k3s-worker.sh MASTER_IP && cd ../../..

# —— 每个节点（master 和 worker 都要）——                                       缺口 3
for f in images/*.tar; do sudo k3s ctr images import "$f"; done

# —— 回到 master：应用清单，再创建密钥 ——
sudo k3s kubectl apply -f deploy/k3s/rendered.yaml
export PG_PASSWORD="阶段 1 记下的密码"
export ADMIN_TOKEN="$(openssl rand -hex 24)"
export LITELLM_API_KEY="网关的 key"
sudo k3s kubectl -n ai-fde-stack create secret generic ai-fde-stack-secrets \
  --from-literal=LITELLM_API_KEY="$LITELLM_API_KEY" \
  --from-literal=DATABASE_URL="postgresql://agent:${PG_PASSWORD}@ai-fde-stack-postgres:5432/agent" \
  --from-literal=ADMIN_TOKEN="$ADMIN_TOKEN" \
  --from-literal=TAVILY_API_KEY=""
sudo k3s kubectl -n ai-fde-stack rollout status deploy/ai-fde-stack

# 验证
export NODE_IP="任一节点 IP"
sudo k3s kubectl -n ai-fde-stack get pods -o wide        # 两个 ai-fde-stack Pod 在不同节点
curl -s -H 'Host: agent.local' "http://${NODE_IP}/v1/models"
```

清单：

- [ ] 路径 A：`docker compose ps` 两个容器都是 healthy
- [ ] 路径 B：两个应用 Pod 都是 Running，且 `NODE` 列不同（看实际调度结果，不看清单）
- [ ] 不带 token 访问 `/admin/agents` 返回 401（设了 `ADMIN_TOKEN`）或 503（没设）
- [ ] 网关端口在放行范围内：清单里的 NetworkPolicy 默认只放行 DNS、Postgres 和 **443**

**退出条件**：在客户网络内的另一台机器上 `curl /v1/models` 能拿到 Agent 列表。

---

## 阶段 3：配置

用管理后台（`http://主机:8000/admin`，打开时弹窗输入 `ADMIN_TOKEN`）可以改 Prompt、模型、温度、
搜索开关，新建或删除 Agent，在“在线测试”里对话。保存后运行时会按文件变化自动重载，不用重启。

**但保存的内容存在哪里，决定了它能活多久：**

| 环境 | 管理后台改的是 | 什么时候会丢 | 正确的改法 |
|---|---|---|---|
| 路径 A | 容器里的 `/app/config/agents.yaml` | 容器被重建时（改了 `.env` 再 `docker compose up -d` 就会重建） | 改完立刻备份：`docker compose cp app:/app/config/agents.yaml ./agents.yaml.bak` |
| 路径 B | **接到这次请求的那一个 Pod** 自己的副本 | 另一个 Pod 不会变；任何 Pod 重启都会恢复成 ConfigMap 的内容 | 后台只用来试；定稿后改 ConfigMap 并重启，见下 |

```bash
# 路径 B 改配置的正确方式
sudo k3s kubectl -n ai-fde-stack edit configmap ai-fde-stack-config
sudo k3s kubectl -n ai-fde-stack rollout restart deploy/ai-fde-stack
```

没有 Tavily key 时，把 Agent 的 `tools` 清空（后台里取消勾选“Tavily 搜索”）。不清空的话，模型仍会决定去搜，
拿到的是一条“Key 未配置”的提示文字，回答可能看起来像是查过资料，其实没有。

清单：

- [ ] 用客户写的问题测，不用你的演示问题
- [ ] 一个需要搜索的问题和一个常识问题都测过（搜索开着时）
- [ ] 这次回答的 token 消耗能在网关看板上看到
- [ ] 定稿的配置已经写回持久位置（路径 A 的备份文件，或路径 B 的 ConfigMap）

**退出条件**：一个 Agent 通过真实网关，回答了客户自己出的问题。

---

## 阶段 4：交接

给客户 IT 的客户端配置：

```
提供商：OpenAI 兼容
API 地址：http://主机:8000/v1        （路径 B：http://agent.local/v1，需要 DNS 或 hosts 指向节点）
API Key：任意非空字符串
模型：web-search（或管理后台里的 Agent 名）
```

**API Key 目前不校验，这是风险，不是配置说明。** 任何能连到这个端口的人都能调用，并消耗客户网关的额度。
交接时把它写进已知风险，并约定访问限制：只开放给指定网段，或放到客户已有的、带鉴权的 API 网关后面。

多轮对话：Chatbox、Cherry Studio 这类客户端每次都会带上完整历史，运行时直接使用。
自己开发的客户端可以带 `X-Session-Id` 请求头，只发最新一条消息，历史由服务端从 Postgres 读取。

交接文档至少包含：

| 项 | 内容 |
|---|---|
| 现场负责人 | 姓名或工号 |
| 值班通道 | 群、电话或工单系统 |
| 升级路径 | 一线 → 二线 → 厂商 |
| 访问地址与访问限制 | 地址，以及谁能访问 |
| 配置存放位置 | 备份文件路径或 ConfigMap 名 |
| 已知风险 | API Key 不校验、流式不可续传等，指向 [50-postmortems](../50-postmortems/README.zh-CN.md) |
| 环境凭据 | 托管在客户的密钥管理系统，不写进任何文档 |

清单：

- [ ] 在**客户的**客户端里确认流式能逐字显示（很多客户端或代理会缓冲 SSE）
- [ ] 访问限制已经落实，不只是写在文档里
- [ ] 安装过程中你手输过的 key 都已经轮换
- [ ] 一页运维说明已留下：怎么重启、日志在哪、出问题找谁

**退出条件**：客户的客户端能流式对话，交接文档已经交给客户。

---

## 故障附录（按症状查）

| 症状 | 原因 | 处理 |
|---|---|---|
| 安装卡在下载，最后超时 | 现场没有外网；路径 B 的安装脚本默认会 curl get.k3s.io | 所有东西进包；按阶段 2 的 sed 改成读本地 `install.sh` |
| Pod 一直 `ErrImagePull` / `ImagePullBackOff` | 镜像没导入**这个节点**的 containerd | 在该节点执行 `sudo k3s ctr images import`；不要用 `imagePullPolicy: Always` |
| 模型调用超时，看起来像模型慢 | NetworkPolicy 没放行 DNS 或网关端口（默认只放行 443，LiteLLM 常用 4000） | 让网关走 443，或在 `rendered.yaml` 的 egress 里加上网关端口后重新 apply |
| 后台显示保存成功，之后改动不见了，或同一个问题两次答法不同 | 多副本各存一份配置；或容器、Pod 被重建 | 按阶段 3 的表格写回持久位置 |
| Pod 被拒绝创建，提示违反 PodSecurity `restricted` | 改过 securityContext，或换了以 root 运行的镜像 | 按 [安全基线](../30-deploy/security/baseline.zh-CN.md) 恢复 |
| 从集群外访问 Ingress 连不上或返回 404 | traefik 被安装脚本禁用；或请求没带对 Host | 按阶段 2 删掉 `--disable=traefik`；用 `-H 'Host: agent.local'` 或配好 DNS |
| curl 能流式，客户的客户端却一次性显示 | 中间代理缓冲了 SSE | 运行时已经返回 `X-Accel-Buffering: no`；还要在客户的代理或网关上关掉缓冲 |
| 问“最新”类问题，回答像编的 | Tavily key 没配，提示文字被当成搜索结果交给了模型 | 配上 key，或把该 Agent 的搜索工具关掉 |
| `/admin` 返回 503 | 没设 `ADMIN_TOKEN` | 设置后重启；返回 401 则是弹窗里输入的 token 不对 |
