# AI-assisted progressive delivery and incident response on Kubernetes

[![Watch the demo video](docs/images/dashboard-approved.png)](https://youtu.be/B87wmxWPKMQ)

**Demo video:** [watch the bad release get caught, rolled back and diagnosed on YouTube](https://youtu.be/B87wmxWPKMQ)

A small platform on a local Kubernetes cluster that releases software safely and
handles the failure case. A bad release is stopped by an automatic canary analysis,
an alert fires, and an incident agent collects evidence, asks an AI model for a
diagnosis, checks that diagnosis against the evidence, and proposes a fix that only a
human can approve. Everything runs on a laptop (kind), and every number below was
measured and is reproducible from files in this repository.

![Incident dashboard showing a bad release, the verified facts and the diff](docs/images/dashboard-incident.png)

A named person approves the proposed rollback, and the incident is marked resolved once the alert clears:

![Approved incident with the audit log](docs/images/dashboard-approved.png)

## What was measured

Bad release (every request fails) pushed to `main`, seven runs, medians:

| Step | Median | Range | Runs |
|---|---|---|---|
| Canary analysis aborts the rollout on its own | 80 s | 74-83 s | 7 |
| Alert `SampleAppCanaryAborted` firing | 133 s | 115-148 s | 7 |
| Agent has a diagnosis ready | 151 s | 133-171 s | 7 |
| Rollout Healthy again after `git revert` | 9.5 s | 9-17 s | 6 |
| Alert cleared after `git revert` | 36 s | 33-37 s | 6 |

Seconds after the push. Recompute the table from the saved runs with
`python3 scripts/summarize-runs.py`. Details and caveats:
[docs/live-incident-results.md](docs/live-incident-results.md).

- With no human involved, the canary stopped the damage in 76 s. 49 of 433 requests
  failed for users in that window ([docs/canary-auto-rollback-results.md](docs/canary-auto-rollback-results.md)).
- The whole platform was deleted and rebuilt from this repository in about 16 minutes
  (warm Docker cache), then passed the same end-to-end test
  ([docs/rebuild-test.md](docs/rebuild-test.md)).
- The agent's diagnosis was scored against a ground-truth file by a rule-based
  scorer: mean 97.5 over six runs with a neutral commit message
  ([docs/diagnosis-scoring-results.md](docs/diagnosis-scoring-results.md)).
  This is one easy scenario: the Git diff names the faulty setting. It is not a general
  accuracy figure.
- Five chaos scenarios (error spike, latency, database failure, memory leak, startup
  crash) were run once each against an earlier stub agent: [docs/chaos-results.md](docs/chaos-results.md).
- CI runs lint, 242 tests, and a Trivy image scan that blocks CRITICAL findings
  (the gate was proven to block a vulnerable build: [docs/security-gate-proof.md](docs/security-gate-proof.md)).

## How it works

```mermaid
flowchart LR
  dev["Push to main"] --> ci["CI: lint, tests, Trivy scan, publish images"]
  dev --> argo["Argo CD syncs the Helm chart"]
  argo --> rollout["Argo Rollouts canary: 20%, 50%, 100%"]
  rollout -->|"analysis queries"| prom["Prometheus"]
  app["sample-app + load generator"] -->|metrics| prom
  app -->|logs| loki["Loki"]
  prom --> am["Alertmanager"]
  am -->|webhook| agent["Incident agent"]
  agent -->|reads| prom
  agent -->|reads| loki
  agent -->|"reads, read-only"| k8s["Kubernetes API"]
  agent -->|reads| gh["GitHub commits"]
  agent -->|diagnosis| gemini["Gemini"]
  agent --> dash["Dashboard + audit log"]
  dash -->|"human approves"| pr["Rollback pull request, guarded"]
```

1. **Release.** Argo CD deploys the app from `helm/app`. Argo Rollouts shifts 20% of
   traffic to the new version and checks Prometheus (canary error ratio under 5%,
   p95 latency under 500 ms), then 50%, then 100%. Two failed measurements abort the
   rollout and traffic returns to the stable version.
2. **Detect.** SLO burn-rate alerts and a `SampleAppCanaryAborted` alert go to
   Alertmanager, which sends alerts that carry an `slo` label to the agent.
3. **Investigate.** The agent collects evidence from Prometheus, Loki, the Kubernetes
   API and GitHub, scrubs secrets from it, and asks Gemini for a structured diagnosis.
4. **Check.** Every item the model cites must point to evidence that was actually
   collected, or the diagnosis is rejected (grounding check).
5. **Decide.** The only action the agent may propose is `rollback`, and it needs a
   named human to approve it on the dashboard or through the REST endpoint. A second
   decision on the same incident is refused (HTTP 409). Every step is written to an
   audit log, and when the alert clears the incident is marked resolved.
6. **Fix.** A guarded step can open a rollback pull request to Git; GitOps then does
   the rollback. The agent never changes the cluster itself.

Safety choices: the agent runs as a non-root user with a read-only filesystem and
read-only RBAC in two namespaces; its API keys live only in Kubernetes Secrets,
entered through hidden prompts; the audit log holds ids, statuses and actor names, never
evidence or secrets; the dashboard loads nothing from outside and never builds HTML
from incident text.

## Run it yourself

Needs Docker, kind, kubectl, Helm, Python 3.10+ and a Gemini API key.
`bash scripts/check-tools.sh` checks the tools. About 10 GB of memory for Docker is
comfortable.

```bash
bash infra/bootstrap.sh                        # about 16 minutes: cluster, Argo, monitoring, app
bash scripts/create-agent-secret.sh            # hidden prompts; the Gemini key is required
kubectl apply -f infra/incident-agent.yaml     # replaces the placeholder with the real agent
kubectl -n ops port-forward svc/incident-agent 18081:8080
```

Open <http://localhost:18081/dashboard>. In another terminal, release a bad version and
watch the incident appear:

```bash
RECOVER=1 bash scripts/live-bad-release.sh     # pushes to main, then reverts; needs a clean tree
```

The script commits to this repository's `main`. If you fork the project, point
`gitops/app.yaml` (and the image names in `helm/app/values.yaml`) at your fork first.
Step-by-step guides are in [runbooks/](runbooks/).

## Repository map

| Path | What it holds |
|---|---|
| `app/` | Sample FastAPI service with metrics and fault toggles |
| `helm/app/` | Helm chart: Rollout, AnalysisTemplate, alert rules, load generator |
| `gitops/app.yaml` | Argo CD Application |
| `observability/` | Prometheus, Loki and Grafana values, dashboard, alert-rule tests |
| `infra/` | Cluster config, bootstrap script, agent manifests and RBAC |
| `agent/` | Incident agent: collectors, diagnosis, grounding, approval, postmortems, scoring, dashboard |
| `scripts/` | Tool check, secret creation, live bad-release test, results summary |
| `chaos/` | Ground truth for scoring and the saved live runs |
| `docs/` | Measured results, findings and the troubleshooting log |

## Not done, on purpose or not yet

- Approval is a REST call or the dashboard. There is no Slack integration, and the
  dashboard has no login: reach it with `kubectl port-forward` only.
- A rollback pull request has not been opened live: that needs a GitHub token with
  write access to this one repository, which is not configured.
- The memory-leak chaos scenario has no alert rule, and the chaos scenarios were not
  re-run with the real agent.
- Gemini calls are retried on temporary errors but not rate limited.
- Measured on one machine with one fault type; user-impact figures exist only for the
  Day 6 canary test.
