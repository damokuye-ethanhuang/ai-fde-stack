#!/usr/bin/env bash
# Start the stack locally and prove it answers.
#
#   bash scripts/deploy-local.sh
#
# Idempotent: re-running rebuilds and restarts. Exits non-zero if the smoke
# test fails, so it is usable as the repo's "does it actually run" check.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

if [ ! -f .env ]; then
  cp .env.example .env
  echo "created .env from .env.example — fill in LITELLM_API_KEY / ADMIN_TOKEN if you need them"
fi

echo "==> docker compose up"
docker compose up -d --build

echo "==> waiting for the app"
for i in $(seq 1 60); do
  if curl -fsS -m 2 http://127.0.0.1:8000/ >/dev/null 2>&1; then
    break
  fi
  sleep 1
  if [ "$i" -eq 60 ]; then
    echo "app did not become ready in 60s; recent logs:"
    docker compose logs --tail 50 app
    exit 1
  fi
done

echo "==> smoke test"
curl -fsS http://127.0.0.1:8000/ | tee /tmp/ai-fde-root.json; echo
echo "-- /v1/models"
curl -fsS http://127.0.0.1:8000/v1/models | tee /tmp/ai-fde-models.json; echo

echo "-- /admin without token (expect 401/503)"
code="$(curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:8000/admin/agents)"
echo "   HTTP ${code}"
case "$code" in
  401|503) echo "   ok: admin is closed by default" ;;
  *) echo "   WARNING: admin answered ${code} without a token" ;;
esac

echo
echo "ready: http://127.0.0.1:8000/docs"
echo "admin: http://127.0.0.1:8000/admin  (set ADMIN_TOKEN in .env; the UI asks for it once)"
