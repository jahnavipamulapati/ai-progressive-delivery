# GitOps canary release: measured results (Day 4)

## 1. Release through Git (no manual cluster commands)

Changed two lines in `helm/app/values.yaml` (image tag and app version),
committed and pushed. Argo CD detected the change and Argo Rollouts released it
in stages:

| Step | Weight | What happened |
|---|---|---|
| 1 | 20% | 1 of 5 pods on the new version, 30 second pause |
| 2 | 50% | pause for 30 seconds |
| 3 | 100% | new version stable, old ReplicaSet kept scaled down for rollback |

Push to fully promoted: **94 seconds**, with Argo CD ending Synced and Healthy.

## 2. Baseline: a bad release with no automated analysis

Released a version where every request fails (`faults.errorRate=1`).

- At the 20% canary step, **9 of 40 test requests failed**.
- Nothing detected this. The rollout simply sat paused and would have continued
  to 50% and 100% if a person had not stepped in.
- Aborting by hand restored service: 40 of 40 requests succeeded afterwards.

This manual process is the baseline that Day 6 (automatic canary analysis
against Prometheus metrics) and the AI agent will be compared with.
