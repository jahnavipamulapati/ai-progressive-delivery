#!/usr/bin/env bash
# Rebuilds the local platform from scratch. Safe to run more than once.
set -euo pipefail

CLUSTER=aipd
ARGO_ROLLOUTS_VERSION=v1.11.0
ARGOCD_VERSION=v3.6.6
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

echo "==> Cluster"
if kind get clusters 2>/dev/null | grep -x "$CLUSTER" >/dev/null; then
  echo "cluster $CLUSTER already exists, skipping"
else
  kind create cluster --name "$CLUSTER" --config "$ROOT/infra/kind-config.yaml"
fi
kubectl config use-context "kind-$CLUSTER" >/dev/null
kubectl wait --for=condition=Ready nodes --all --timeout=180s

# Server-side apply is required: these CRDs are too large for a plain apply.
echo "==> Argo Rollouts $ARGO_ROLLOUTS_VERSION"
kubectl create namespace argo-rollouts --dry-run=client -o yaml | kubectl apply -f -
kubectl apply -n argo-rollouts --server-side --force-conflicts \
  -f "https://github.com/argoproj/argo-rollouts/releases/download/${ARGO_ROLLOUTS_VERSION}/install.yaml"
kubectl rollout status deployment/argo-rollouts -n argo-rollouts --timeout=180s

echo "==> Argo CD $ARGOCD_VERSION"
kubectl create namespace argocd --dry-run=client -o yaml | kubectl apply -f -
kubectl apply -n argocd --server-side --force-conflicts \
  -f "https://raw.githubusercontent.com/argoproj/argo-cd/${ARGOCD_VERSION}/manifests/install.yaml"
kubectl rollout status deployment/argocd-server -n argocd --timeout=300s
kubectl rollout status deployment/argocd-repo-server -n argocd --timeout=300s
kubectl rollout status statefulset/argocd-application-controller -n argocd --timeout=300s

echo "==> App (GitOps)"
kubectl apply -f "$ROOT/gitops/app.yaml"

echo "==> Done. Later days add monitoring here. The app image comes from GHCR."
