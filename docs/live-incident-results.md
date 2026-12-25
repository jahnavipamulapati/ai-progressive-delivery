# Live incident test: bad release, canary abort, alert, AI diagnosis

Seven runs on the local kind cluster `aipd` on 25 December 2026. Runs 1 to 5 used the
original cluster; runs 6 and 7 used the cluster after it was deleted and rebuilt from
scratch (`docs/rebuild-test.md`). Run 7 was recorded for the demo video, with a screen
recorder running on the same machine. Each run pushed a
deliberately bad release (sample-app 1.0.4, every request fails) to `main` and let
the real pipeline react: Argo CD, Argo Rollouts canary analysis, Prometheus,
Alertmanager and the incident agent (Gemini model `gemini-3.5-flash-lite`,
read-only RBAC). Nothing was mocked. The agent image changed between runs as
features were added; each run's record is in `chaos/runs/`.

## Measured timeline (seconds after the bad push)

The table is produced by `python3 scripts/summarize-runs.py`, which reads the saved
`chaos/runs/*-timeline.txt` files, so it can be re-checked at any time.

| Step | Runs | Median (s) | Range (s) |
|---|---|---|---|
| Argo CD synced the bad release | 7 | 10 | 9-13 |
| Canary started | 7 | 11 | 10-17 |
| Canary analysis aborted the rollout | 7 | 80 | 74-83 |
| Alert pending | 7 | 104 | 86-118 |
| Alert firing | 7 | 133 | 115-148 |
| Agent received the alert and finished its diagnosis | 7 | 151 | 133-171 |
| After revert: rollout Healthy again | 6 | 9.5 | 9-17 |
| After revert: alert cleared | 6 | 36 | 33-37 |

How to read it:

- The canary aborted itself about 80 s after the push, with no human involved.
- The alert fires about 50 s after the abort (the rule waits 30 s, plus Prometheus
  and Alertmanager delays). The agent has its diagnosis about 17 s after that.
- Run 6, on the rebuilt cluster, was the slowest run (agent at +168 s) and its canary
  started at +17 s against 10 to 13 s before. The cause was not investigated, so no
  claim is made about it. In that run a second alert, `SampleAppErrorBudgetSlowBurn`,
  went pending at +81 s and never fired; the agent's record lists it as another alert.
- Run 7 (demo recording) was the slowest of all: diagnosis at +171 s and rollout recovery
  17 s after the revert, against 9 to 11 s before. The screen recorder was running, which
  may have added load, but this was not tested, so it is only a possible explanation.
- Argo CD sync times use a manual refresh, which skips the normal Git polling delay
  of up to about 3 minutes.
- The agent's "received" and "diagnosis completed" times are the same because the
  test polls every 5 s and the diagnosis was always already done at the next poll.
- Recovery times are from runs 1 to 4, 6 and 7, where the script reverted the release. In
  run 5 the revert was done by hand: the rollout was Healthy about 12 s after the
  push, checked every 5 s, so it is not in the table.
- These are mechanical times, not MTTR. In every run a human decided when to revert.

## What the agent produced

- Severity high in every run, confidence 0.95 to 1.0, with root cause "version 1.0.4
  set `faults.errorRate` to 1". Evidence came from all five sources (Alertmanager,
  Prometheus, Loki, Kubernetes, GitHub) in runs 1 to 4, four in run 5 (no Loki) and
  three in run 6 (no Prometheus or Loki). In run 6 the collectors did return data from
  every source with no errors (checked in the saved record); the model chose to cite
  fewer. Each cited item is tied to collected data by the grounding check.
- It proposed only a rollback of `sample-app`, which needs human approval.
- All seven runs were scored by the rule-based scorer: 100, 95, 95, 100, 100, 95, 100
  (`docs/diagnosis-scoring-results.md`). Run 1's commit message named the cause, so
  its score is not counted as evidence.
- The approval gate was tested: the first decision is recorded and a second one on
  the same incident is refused with HTTP 409.
- Resolved webhooks and healthy-system alerts are not sent to the model.

## Bugs found and fixed while building this test

- The agent's Kubernetes client sent no credentials with kubernetes 37 (token
  stored under `BearerToken`), so every call was anonymous and returned 403. Fixed
  in `9e4751e`, with a test that uses the library's real in-cluster loader.
- Gemini once answered 503 and the agent did not retry. Fixed in `1144ccb`: retries
  after 2 s and 6 s for 429 and 5xx answers; no retry was needed in later runs.
- The first run's incident record was lost when the agent pod was replaced, because
  incidents lived only in memory. The script now exports each run, and since Day 12
  the agent saves incidents and an audit log to a volume (verified across a restart).
- Run 1's commit message ("BAD release on purpose") told the model the cause. Later
  runs use the neutral message "Release 1.0.4".

## Not measured, not claimed

- One scenario (a bad config in a release) on one machine. This is not a general
  accuracy figure: the diff names `errorRate`, so the diagnosis is easy.
- Agent timestamps have 5 s resolution.
- No user-impact count (failed requests during the canary) was taken. The canary
  received roughly 7 to 12 percent of traffic.
- No rollback pull request was opened: no GitHub write token is configured.
- No Slack; approval is a REST call or the dashboard.
