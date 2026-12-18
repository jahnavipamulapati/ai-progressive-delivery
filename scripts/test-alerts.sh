#!/usr/bin/env bash
# Unit-tests the SLO alert rules with promtool, using the same Prometheus image
# the cluster runs. Needs Docker, Helm and the cluster (to read the image name),
# or PROMETHEUS_IMAGE set by hand.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PY="$ROOT/app/.venv/bin/python"; [ -x "$PY" ] || PY=python3

if [ -z "${PROMETHEUS_IMAGE:-}" ]; then
  PROMETHEUS_IMAGE=$(kubectl get pod -n monitoring prometheus-monitoring-kube-prometheus-prometheus-0 \
    -o jsonpath='{.spec.containers[?(@.name=="prometheus")].image}')
fi
echo "promtool from: $PROMETHEUS_IMAGE"

TMP=$(mktemp -d); trap 'rm -rf "$TMP"' EXIT
# Render the rules exactly as the chart deploys them, then keep only the rule groups.
helm template sample-app "$ROOT/helm/app" -s templates/prometheusrule.yaml | "$PY" -c '
import sys, yaml
doc = yaml.safe_load(sys.stdin)
yaml.safe_dump({"groups": doc["spec"]["groups"]}, open(sys.argv[1], "w"), sort_keys=False)
' "$TMP/rules.yaml"
cp "$ROOT/observability/tests/slo-alerts-test.yaml" "$TMP/"

run() { docker run --rm --user "$(id -u):$(id -g)" -v "$TMP":/work -w /work --entrypoint promtool "$PROMETHEUS_IMAGE" "$@"; }
run check rules rules.yaml
run test rules slo-alerts-test.yaml
