#!/usr/bin/env bash
# Build the runtime image and assemble an offline delivery bundle.
#
#   bash scripts/build-offline-package.sh [TAG]
#
# Output: packages/ai-fde-stack_<TAG>_<date>.tar.gz
#   images/*.tar        docker images (app + postgres)
#   deploy/             helm + k3s assets
#   .env.example        reference config
#   README.md           field instructions
set -euo pipefail

TAG="${1:-2.1.1}"
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

STAMP="$(date +%Y%m%d_%H%M%S)"
OUT="packages/ai-fde-stack_${TAG}_${STAMP}"
mkdir -p "$OUT"/{images,deploy,config}

echo "==> build image ai-fde-stack:${TAG}"
docker build -t "ai-fde-stack:${TAG}" 20-runtime/agent-platform/

echo "==> pull runtime images"
docker pull -q postgres:16-alpine

echo "==> save images"
docker save "ai-fde-stack:${TAG}" -o "$OUT/images/ai-fde-stack.tar"
docker save postgres:16-alpine -o "$OUT/images/postgres16.tar"

echo "==> copy deploy assets"
cp -r 30-deploy/helm "$OUT/deploy/helm"
cp -r 30-deploy/k3s "$OUT/deploy/k3s"
cp -r 30-deploy/security "$OUT/deploy/security"
cp docker-compose.yml "$OUT/"
cp .env.example "$OUT/config/"

cat > "$OUT/README.md" <<'EOF'
# AI FDE Stack — offline delivery bundle

## 1. Load images (Docker Compose only)

    for f in images/*.tar; do docker load -i "$f"; done

## 2. Local run (single node)

    cp config/.env.example .env      # fill in gateway key + ADMIN_TOKEN
    docker compose up -d
    curl -s localhost:8000/v1/models

## 3. K3s (2+ nodes, offline)

    # skip step 1 on K3s nodes; the installers import the app images themselves
    bash deploy/k3s/images/install-k3s-master.sh             # master
    bash deploy/k3s/images/install-k3s-worker.sh MASTER_IP   # each worker

    # apply the manifest rendered before packing, then create the secret
    sudo k3s kubectl apply -f deploy/k3s/rendered.yaml
    # see 10-playbooks/field-delivery.md, stage 2, for the secret and the checks

## 4. Verify

    curl -s http://<node-ip>:8000/ | jq
    curl -s http://<node-ip>:8000/v1/models | jq '.data[].id'
EOF

echo "==> package"
tar -C packages -czf "${OUT}.tar.gz" "$(basename "$OUT")"
echo "done: ${OUT}.tar.gz ($(du -h "${OUT}.tar.gz" | cut -f1))"
