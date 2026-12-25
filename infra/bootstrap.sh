#!/usr/bin/env bash
# Rebuilds the local platform from scratch. Safe to run more than once.
set -euo pipefail

CLUSTER=aipd
ARGO_ROLLOUTS_VERSION=v1.11.0
ARGOCD_VERSION=v3.6.6
KUBE_PROM_STACK_VERSION=96.5.0
LOKI_STACK_VERSION=2.10.3
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

# Network calls (chart downloads) can time out, so try up to 3 times.
retry() {
  local n
  for n in 1 2 3; do
    "$@" && return 0
    echo "attempt $n failed: $*"; sleep 15
  done
  return 1
}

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

echo "==> Incident agent placeholder (replaced by the real agent below)"
kubectl apply -f "$ROOT/infra/incident-agent-stub.yaml"
kubectl rollout status deployment/incident-agent -n ops --timeout=180s

# Monitoring goes before the app: the app chart contains a ServiceMonitor,
# which needs the Prometheus Operator CRDs to exist first.
echo "==> Prometheus, Alertmanager, Grafana (kube-prometheus-stack $KUBE_PROM_STACK_VERSION)"
helm repo add prometheus-community https://prometheus-community.github.io/helm-charts --force-update >/dev/null
helm repo add grafana https://grafana.github.io/helm-charts --force-update >/dev/null
retry helm repo update >/dev/null
retry helm upgrade --install monitoring prometheus-community/kube-prometheus-stack \
  --version "$KUBE_PROM_STACK_VERSION" -n monitoring --create-namespace \
  -f "$ROOT/observability/kube-prometheus-stack-values.yaml" --wait --timeout 10m

echo "==> Loki and Promtail (loki-stack $LOKI_STACK_VERSION)"
retry helm upgrade --install loki grafana/loki-stack \
  --version "$LOKI_STACK_VERSION" -n monitoring \
  -f "$ROOT/observability/loki-stack-values.yaml" --wait --timeout 5m

echo "==> Dashboard"
kubectl create configmap grafana-dashboard-app-overview -n monitoring \
  --from-file=app-overview.json="$ROOT/observability/dashboards/app-overview.json" \
  --dry-run=client -o yaml | kubectl label --local -f - grafana_dashboard=1 -o yaml | kubectl apply -f -

echo "==> Scrape the Argo Rollouts controller"
kubectl apply -f "$ROOT/observability/argo-rollouts-servicemonitor.yaml"

echo "==> App (GitOps)"
kubectl apply -f "$ROOT/gitops/app.yaml"
kubectl wait --for=jsonpath='{.status.sync.status}'=Synced application/sample-app -n argocd --timeout=300s
kubectl wait --for=jsonpath='{.status.health.status}'=Healthy application/sample-app -n argocd --timeout=300s

echo "==> Incident agent (real, read-only RBAC)"
kubectl apply -f "$ROOT/infra/incident-agent-rbac.yaml"
if kubectl get secret incident-agent-secrets -n ops >/dev/null 2>&1; then
  kubectl apply -f "$ROOT/infra/incident-agent.yaml"
  kubectl rollout status deployment/incident-agent -n ops --timeout=180s
else
  echo "WARNING: secret incident-agent-secrets is missing, so the placeholder stays."
  echo "         Run: bash scripts/create-agent-secret.sh   then: kubectl apply -f infra/incident-agent.yaml"
fi

echo "==> Done."
echo "Grafana:  kubectl port-forward -n monitoring svc/monitoring-grafana 3000:80   (then open http://localhost:3000)"
echo "Password: kubectl get secret -n monitoring monitoring-grafana -o jsonpath='{.data.admin-password}' | base64 -d; echo"
