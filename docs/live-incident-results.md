# Live incident test: bad release, canary abort, alert, AI diagnosis

One run on the local kind cluster `aipd`, 25 December 2026. A deliberately bad
release (sample-app 1.0.4, every request fails; commit `a2b40ab`) was pushed to
`main`. The real incident agent (image `9e4751e`, Gemini model
`gemini-3.5-flash-lite`, read-only RBAC) handled the alert. Nothing was mocked.

## Measured timeline (seconds after the push)

| Time | Event |
|---|---|
| +10 s | Argo CD synced the bad release (a manual refresh was requested, so this skips the normal Git polling delay) |
| +11 s | Canary started |
| +81 s | Canary analysis aborted the rollout; phase Degraded |
| +99 s | Alert `SampleAppCanaryAborted` pending |
| +128 s | Alert firing (rule waits 30 s) |
| +151 s | Agent received the alert; its diagnosis was already complete at the next 5 s poll |

Recovery by `git revert` (commit `e5cee1a`), seconds after the revert push:
rollout Healthy +10 s, alert cleared +21 s. These are mechanical times. The 5 min
gap between the bad push and the revert was a human reading the diagnosis, so
no MTTR is claimed.

## What the agent produced

- Severity high, confidence 0.95, root cause "bad release, version 1.0.4 with an
  error-rate fault", evidence from all five sources (Alertmanager, Prometheus,
  Loki, Kubernetes, GitHub), each tied to collected data by the grounding check.
- Proposed only a rollback of `sample-app` in `sample-app`; approval pending.
- Simulated human approval recorded; a second decision on the same incident was
  refused with HTTP 409.
- Resolved webhooks and healthy-system alerts are not sent to the model.

## Bugs found and fixed while building this test

- The agent's Kubernetes client sent no credentials with kubernetes 37 (token
  stored under `BearerToken`), so every call was anonymous and returned 403. Fixed
  in `9e4751e`, with a test that uses the library's real in-cluster loader.
- Gemini once answered 503 and the agent did not retry. Not fixed yet.

## Not measured, not claimed

- One run, no median. Agent timestamps have 5 s resolution.
- No user-impact count (failed requests during the canary) was taken in this run.
- No rollback PR was opened: no GitHub write token is configured.
- No Slack; approval is a REST call.
