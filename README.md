# AI-Assisted Progressive Delivery on Kubernetes

Work in progress. Canary releases with automatic rollback, SLO burn-rate alerts,
and an AI agent that diagnoses incidents and drafts postmortems.

## Progress

- [x] Day 1: sample app with metrics and fault toggles
- [x] Day 2: container and kind cluster
- [x] Day 3: CI pipeline (lint, tests, Trivy scan, GHCR publish, security gate proven)
- [x] Day 4: Helm chart, Argo CD GitOps and canary releases (see docs/gitops-canary-release.md)
- [x] Day 5: Prometheus, Alertmanager, Grafana and Loki, with a dashboard (see docs/observability-findings.md)
- [x] Day 6: SLOs, burn-rate alerts, canary analysis with automatic rollback (see docs/canary-auto-rollback-results.md)
- [ ] Day 7: AI agent, part 1: alert webhook and context collectors

## Rebuild the platform from scratch

Requires Docker, kind, kubectl and Helm (`bash scripts/check-tools.sh` verifies them):

```bash
bash infra/bootstrap.sh
```

This creates the `aipd` cluster, installs Argo Rollouts and Argo CD (pinned
versions), and deploys the app from this repo through GitOps.

## Observability

`bootstrap.sh` also installs Prometheus, Alertmanager and Grafana
(kube-prometheus-stack 96.5.0), Loki with Promtail (loki-stack 2.10.3) and the
dashboard in `observability/dashboards/`.

Open Grafana:

    kubectl port-forward -n monitoring svc/monitoring-grafana 3000:80
    kubectl get secret -n monitoring monitoring-grafana -o jsonpath='{.data.admin-password}' | base64 -d; echo

Then browse to http://localhost:3000 (user `admin`) and open the dashboard
"Sample app: requests, errors, latency".
