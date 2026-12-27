#!/bin/bash
# 📦 K3s 离线包下载脚本
# 在有网络的机器上运行，下载 K3s 二进制和镜像，带到客户现场
set -euo pipefail

VERSION=${1:-"v1.31.2+k3s1"}
ARCH="amd64"
# Cluster join token: generated once per download, shared by master and workers.
K3S_TOKEN="${K3S_TOKEN:-$(head -c 16 /dev/urandom | od -An -tx1 | tr -d " \n")}"
mkdir -p run && printf '%s' "$K3S_TOKEN" > run/k3s-token && chmod 600 run/k3s-token
# images/ 在新克隆的仓库里不存在，先建再取绝对路径
mkdir -p "$(dirname "${BASH_SOURCE[0]}")/images"
OUTPUT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/images" && pwd)"

echo "📦 下载 K3s ${VERSION} 离线部署包"
echo "═══ 输出目录: ${OUTPUT_DIR}"

mkdir -p "${OUTPUT_DIR}"

# 1. K3s 二进制
echo "├── 下载 K3s 二进制..."
curl -L -o "${OUTPUT_DIR}/k3s" \
  "https://github.com/k3s-io/k3s/releases/download/${VERSION}/k3s"
chmod +x "${OUTPUT_DIR}/k3s"
echo "│   ✅ k3s ($(du -h "${OUTPUT_DIR}/k3s" | cut -f1))"

# 2. K3s airgap 镜像
echo "├── 下载 K3s airgap 镜像..."
curl -L -o "${OUTPUT_DIR}/k3s-airgap-images-${ARCH}.tar" \
  "https://github.com/k3s-io/k3s/releases/download/${VERSION}/k3s-airgap-images-${ARCH}.tar"
echo "│   ✅ images.tar ($(du -h "${OUTPUT_DIR}/k3s-airgap-images-${ARCH}.tar" | cut -f1))"

# 3. 官方安装脚本：离线现场不能 curl get.k3s.io，必须随包带走
echo "├── 下载官方安装脚本..."
curl -sfL -o "${OUTPUT_DIR}/install.sh" https://get.k3s.io
chmod +x "${OUTPUT_DIR}/install.sh"
echo "│   ✅ install.sh"

# 4. 节点安装脚本
echo "├── 生成节点安装脚本..."
cat > "${OUTPUT_DIR}/install-k3s-master.sh" << 'INSTALL_MASTER'
#!/bin/bash
# K3s Master 节点安装脚本 (离线)
set -euo pipefail

NODE_IP=$(ip route get 1 | awk '{print $7;exit}')
echo "本机 IP: ${NODE_IP}"

# 脚本里的路径都相对于脚本所在目录（离线包里的 deploy/k3s/images/）
cd "$(dirname "$0")"

# 复制 K3s 二进制和 airgap 镜像
sudo cp k3s /usr/local/bin/
sudo chmod +x /usr/local/bin/k3s
sudo mkdir -p /var/lib/rancher/k3s/agent/images/
sudo cp k3s-airgap-images-*.tar /var/lib/rancher/k3s/agent/images/

# 应用镜像（离线包根目录的 images/）也放进同一目录：K3s 启动时会自动导入到 containerd，
# 每个节点都要有，否则 Pod 会 ErrImagePull
APP_IMAGES_DIR="${APP_IMAGES_DIR:-../../../images}"
if ls "${APP_IMAGES_DIR}"/*.tar >/dev/null 2>&1; then
  sudo cp "${APP_IMAGES_DIR}"/*.tar /var/lib/rancher/k3s/agent/images/
  echo "应用镜像已放入自动导入目录: $(ls "${APP_IMAGES_DIR}"/*.tar | xargs -n1 basename | tr '\n' ' ')"
else
  echo "⚠️ 没找到应用镜像（${APP_IMAGES_DIR}/*.tar）。设置 APP_IMAGES_DIR 后重跑，或之后手动 k3s ctr images import"
fi

# 安装 Master
cat install.sh | \
  INSTALL_K3S_SKIP_DOWNLOAD=true \
  K3S_TOKEN="__K3S_TOKEN__" \
  INSTALL_K3S_EXEC="server \
    --cluster-init \
    --node-ip=${NODE_IP} \
    --advertise-address=${NODE_IP} \
    --write-kubeconfig-mode=644 \
    --kubelet-arg=--max-pods=50 \
    --etcd-expose-metrics=true \
  " sh -

echo "✅ Master 安装完成"
echo "   kubectl: /usr/local/bin/k3s kubectl"
echo "   加入 token 保存在打包机的 run/k3s-token"
echo "   Kubeconfig: /etc/rancher/k3s/k3s.yaml"
INSTALL_MASTER
chmod +x "${OUTPUT_DIR}/install-k3s-master.sh"

cat > "${OUTPUT_DIR}/install-k3s-worker.sh" << 'INSTALL_WORKER'
#!/bin/bash
# K3s Worker 节点安装脚本 (离线)
set -euo pipefail

if [ $# -lt 1 ]; then
  echo "用法: $0 <MASTER_IP>"
  echo "示例: $0 192.168.1.100"
  exit 1
fi

MASTER_IP=$1
echo "Master IP: ${MASTER_IP}"

# 脚本里的路径都相对于脚本所在目录（离线包里的 deploy/k3s/images/）
cd "$(dirname "$0")"

# 复制 K3s 二进制和 airgap 镜像
sudo cp k3s /usr/local/bin/
sudo chmod +x /usr/local/bin/k3s
sudo mkdir -p /var/lib/rancher/k3s/agent/images/
sudo cp k3s-airgap-images-*.tar /var/lib/rancher/k3s/agent/images/

# 应用镜像（离线包根目录的 images/）也放进同一目录：K3s 启动时会自动导入到 containerd，
# 每个节点都要有，否则 Pod 会 ErrImagePull
APP_IMAGES_DIR="${APP_IMAGES_DIR:-../../../images}"
if ls "${APP_IMAGES_DIR}"/*.tar >/dev/null 2>&1; then
  sudo cp "${APP_IMAGES_DIR}"/*.tar /var/lib/rancher/k3s/agent/images/
  echo "应用镜像已放入自动导入目录: $(ls "${APP_IMAGES_DIR}"/*.tar | xargs -n1 basename | tr '\n' ' ')"
else
  echo "⚠️ 没找到应用镜像（${APP_IMAGES_DIR}/*.tar）。设置 APP_IMAGES_DIR 后重跑，或之后手动 k3s ctr images import"
fi

# 加入集群
cat install.sh | \
  INSTALL_K3S_SKIP_DOWNLOAD=true \
  K3S_URL="https://${MASTER_IP}:6443" \
  K3S_TOKEN="__K3S_TOKEN__" \
  sh -

echo "✅ Worker 节点已加入集群"
INSTALL_WORKER
chmod +x "${OUTPUT_DIR}/install-k3s-worker.sh"

# Inject the generated join token into the two generated installers.
for f in "${OUTPUT_DIR}/install-k3s-master.sh" "${OUTPUT_DIR}/install-k3s-worker.sh"; do
  sed -i "s/__K3S_TOKEN__/${K3S_TOKEN}/g" "$f"
done
chmod 600 "${OUTPUT_DIR}/install-k3s-master.sh" "${OUTPUT_DIR}/install-k3s-worker.sh"

echo "└── ✅ 全部下载完成"
echo ""
echo "📋 客户现场部署:"
echo "   1. 接着运行 scripts/build-offline-package.sh，把这些文件和应用镜像一起打包"
echo "   2. 每个节点解压整个离线包"
echo "   3. Master 节点: bash deploy/k3s/images/install-k3s-master.sh"
echo "   4. Worker 节点: bash deploy/k3s/images/install-k3s-worker.sh <MASTER_IP>"
echo "   5. 部署: 见 10-playbooks/field-delivery.zh-CN.md 阶段 2"
echo ""
echo "   文件清单:"
ls -lh "${OUTPUT_DIR}/"
