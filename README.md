# AI-Assisted Progressive Delivery on Kubernetes

Work in progress. Canary releases with automatic rollback, SLO burn-rate alerts,
and an AI agent that diagnoses incidents and drafts postmortems.

## Progress

- [x] Day 1: sample app with metrics and fault toggles
- [x] Day 2: container and kind cluster
- [x] Day 3: CI pipeline (lint, tests, Trivy scan, GHCR publish, security gate proven)
- [x] Day 4: Helm chart, Argo CD GitOps and canary releases (see docs/gitops-canary-release.md)
- [ ] Day 5: Prometheus, Grafana and Loki

## Rebuild the platform from scratch

Requires Docker, kind, kubectl and Helm (`bash scripts/check-tools.sh` verifies them):

```bash
bash infra/bootstrap.sh
```

This creates the `aipd` cluster, installs Argo Rollouts and Argo CD (pinned
versions), and deploys the app from this repo through GitOps.
