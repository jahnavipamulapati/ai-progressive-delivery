#!/usr/bin/env bash
# Rebuilds the local platform from scratch. Safe to run more than once.
set -euo pipefail

CLUSTER=reliantops
IMAGE=sample-app:dev
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

echo "==> Cluster"
if kind get clusters 2>/dev/null | grep -x "$CLUSTER" >/dev/null; then
  echo "cluster $CLUSTER already exists, skipping"
else
  kind create cluster --name "$CLUSTER" --config "$ROOT/infra/kind-config.yaml"
fi
kubectl wait --for=condition=Ready nodes --all --timeout=180s

echo "==> App image"
docker build -t "$IMAGE" "$ROOT/app"
kind load docker-image "$IMAGE" --name "$CLUSTER"

echo "==> Done. Later days will add Argo CD, Argo Rollouts and monitoring here."
