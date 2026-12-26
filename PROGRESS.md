# Progress

Last updated: 26 December 2026, after the Day 15 demo recording. For the exact commit see `git log`.

| Day | Work | Evidence |
|---|---|---|
| 1 | Sample app with metrics and fault toggles | `app/`, `app/tests/` |
| 2 | Container image and kind cluster | `app/Dockerfile`, `infra/kind-config.yaml` |
| 3 | CI: lint, tests, Trivy scan, GHCR publish; security gate proven | `.github/workflows/ci.yaml`, `docs/security-gate-proof.md` |
| 4 | Helm chart, Argo CD GitOps, canary releases | `helm/app/`, `docs/gitops-canary-release.md` |
| 5 | Prometheus, Alertmanager, Grafana, Loki, dashboard | `observability/`, `docs/observability-findings.md` |
| 6 | SLOs, burn-rate alerts, canary analysis with automatic rollback | `docs/canary-auto-rollback-results.md` (49 of 433 requests failed before the auto-abort) |
| 7 | Incident agent: webhook, metrics, logs and cluster collectors, secret scrubbing | `agent/incident_agent/collectors/`, `scrub.py` |
| 8 | GitHub change collector, Gemini diagnosis, simulated approval | `diagnosis.py`, `gemini.py`, `approval.py` |
| 9 | Evidence bundle and grounding check, guarded rollback-PR preparation | `context.py`, `grounding.py`, `remediation.py`, `github_pr.py` |
| 10 | Five chaos scenarios (stub agent); agent image built in CI; real agent deployed with read-only RBAC; canary-aborted alert; live bad-release test | `docs/chaos-results.md`, `docs/live-incident-results.md`, `infra/incident-agent*.yaml` |
| 11 | Postmortem generator and rule-based diagnosis scorer | `postmortem.py`, `scoring.py`, `docs/diagnosis-scoring-results.md` |
| 12 | Incidents and audit log saved to a volume; dashboard API | `store.py`, `main.py`, verified across a pod restart |
| 13 | Dashboard served by the agent (approve or reject with an actor name); five more live runs recorded | `agent/incident_agent/static/`, `chaos/runs/` |
| 14 | Destroy-and-rebuild test, results write-up, README, runbooks, handoff notes | `docs/rebuild-test.md`, `README.md`, `runbooks/` |
| 15 | Demo recorded (run 7); incidents are marked resolved when the alert clears; v1.0.0 released with the demo video linked from the README | `chaos/runs/`, `agent/incident_agent/main.py` |

## Measured results

All from saved files in `chaos/runs/`; recompute with `python3 scripts/summarize-runs.py`.

| Measurement | Value |
|---|---|
| Canary aborted automatically | 80 s median (74-83), 7 runs |
| Alert firing | 133 s median (115-148), 7 runs |
| Agent diagnosis ready | 151 s median (133-171), 7 runs |
| Rollout healthy after revert | 9.5 s median (9-17), 6 runs |
| Alert cleared after revert | 36 s median (33-37), 6 runs |
| Platform rebuilt from scratch | 1015 s (about 16 min), warm Docker cache, 1 run |
| Diagnosis score (rule-based) | 97.5 mean over six clean runs; one easy scenario |
| Tests | 242 in CI (app and agent) |

## Measured versus not measured

Measured: everything in the table above, and the Day 6 user impact (49 of 433 requests).

Not measured and not to be claimed: MTTD or MTTR as a human would experience it (a person decided when to
revert in every run), diagnosis accuracy on harder faults, user impact in the live agent runs, a real
rollback pull request, behaviour on another machine or from a cold Docker cache. The Day 10 chaos results are
one run each, with manual recovery and a stub agent.

## Known gaps

- Approval is the dashboard or a REST call; no Slack; the dashboard has no login (port-forward only).
- No GitHub write token, so the rollback-PR path has never been exercised live.
- No alert rule for the memory-leak scenario; chaos scenarios 1 and 4 not re-run with the real agent.
- Gemini calls are retried on temporary errors but not rate limited.
- Loki time window for the agent is a fixed 30 minutes, not bounded to the release.
- `loki-stack` is a deprecated chart (works, pinned at 2.10.3).
- Dashboard screenshot of the approved state not yet added to the README.
