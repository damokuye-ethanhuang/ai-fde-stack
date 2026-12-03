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

TAG="${1:-2.1.0}"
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

## 1. Load images (every node)

    for f in images/*.tar; do docker load -i "$f"; done

## 2. Local run (single node)

    cp config/.env.example .env      # fill in gateway key + ADMIN_TOKEN
    docker compose up -d
    curl -s localhost:8000/v1/models

## 3. K3s (2+ nodes, offline)

    # after loading the images above, import them into containerd:
    for f in images/*.tar; do sudo k3s ctr images import "$f"; done

    # then render + apply the chart (replace CHANGE_ME in values.yaml first):
    helm template ai-fde-stack deploy/helm/ai-fde-stack \
      --namespace ai-fde-stack | kubectl apply -f -

    kubectl -n ai-fde-stack get pods

## 4. Verify

    curl -s http://<node-ip>:8000/ | jq
    curl -s http://<node-ip>:8000/v1/models | jq '.data[].id'
EOF

echo "==> package"
tar -C packages -czf "${OUT}.tar.gz" "$(basename "$OUT")"
echo "done: ${OUT}.tar.gz ($(du -h "${OUT}.tar.gz" | cut -f1))"
