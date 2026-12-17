#!/usr/bin/env bash
# Zero-downtime (blue/green) deploy of HumanXai to the EC2 (same pattern as ~/fdedemo).
#   bash deploy/ec2-deploy.sh            build UI locally, ship, start the idle slot, health-check, switch nginx
#   bash deploy/ec2-deploy.sh rollback   switch nginx back to the other (still running) slot
#   bash deploy/ec2-deploy.sh status     show the live slot and both slots
# The live slot is never stopped; the previous slot keeps running for instant rollback.
# Data (knowledge, golden data, model settings) lives in ~/humanxai/data on the EC2, shared by releases.
set -euo pipefail
cd "$(dirname "$0")/.."
MODE="${1:-deploy}"
SSH="${SSH_HELPER:-$HOME/sshaws.sh}"
HOSTNAME_PUBLIC="humanxai.100-31-100-157.sslip.io"

if [ "$MODE" = deploy ]; then
  if [ -n "$(git status --porcelain -- backend frontend/src frontend/package.json start.sh deploy)" ]; then
    echo "Uncommitted changes in the app: commit first (the EC2 gets exactly what is committed)."; exit 1
  fi
  echo "== build UI locally (low priority)"
  (cd frontend && { [ -d node_modules ] || npm install --no-audit --no-fund; } && nice -n 10 npm run build >/dev/null)
  git bundle create /tmp/humanxai.bundle main 2>/dev/null
  tar -C frontend -czf /tmp/humanxai-dist.tgz dist
  echo "== upload"
  "$SSH" 'cat > /tmp/humanxai.bundle' < /tmp/humanxai.bundle
  "$SSH" 'cat > /tmp/humanxai-dist.tgz' < /tmp/humanxai-dist.tgz
fi

{ echo "MODE=$MODE"; echo "REV=$(git rev-parse --short HEAD)"; echo "HOSTNAME_PUBLIC=$HOSTNAME_PUBLIC"; cat deploy/ec2-remote.sh; } | "$SSH" bash -s

if [ "$MODE" != status ]; then
  echo "== verify from outside"
  U="https://$HOSTNAME_PUBLIC"
  curl -s -o /dev/null -w "http  -> %{http_code} %{redirect_url}\n" -m 10 "http://$HOSTNAME_PUBLIC/" || true
  curl -s -m 10 "$U/api/health" | grep -q '"ok"' && echo "health ok" || { echo "PUBLIC HEALTH FAILED"; exit 1; }
  curl -s -m 10 "$U/" | grep -q 'HumanXai' && echo "UI ok" || { echo "PUBLIC UI FAILED"; exit 1; }
  curl -s -m 20 "$U/api/twin/job" | grep -q '"workflow"' && echo "API ok" || { echo "PUBLIC API FAILED"; exit 1; }
  curl -s -m 10 "$U/api/status" | grep -o '"engine": *"[a-z-]*"' || true
  echo "Live: $U   ·   rollback: bash deploy/ec2-deploy.sh rollback"
fi
