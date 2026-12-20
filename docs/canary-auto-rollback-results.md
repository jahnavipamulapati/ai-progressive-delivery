# Automatic canary rollback: measured results (Day 6)

Setup: 5 replicas, canary steps 20% then 50%, each followed by an analysis step.
Each analysis queries Prometheus for the canary pods only (using the Argo Rollouts
pod hash label) and checks two metrics every 15 seconds after a 45 second delay:
canary error ratio below 5%, canary p95 latency below 500 ms. One failed
measurement is tolerated; the second aborts the rollout. Missing data counts as a
failure. Traffic comes from an always-on generator at about 4 requests per second.

## 1. Healthy release through the analysis

- Both analysis runs finished Successful, with 10 passed measurements each
  (5 per metric), 0 failures and 0 errors.
- Canary error ratio 0, p95 latency reported as 47.5 ms. That value is a
  histogram artifact: every request finished inside the first 50 ms bucket.
- Push to fully promoted: **240 seconds**, against 94 seconds with fixed
  30 second pauses (Day 4). The extra time is the cost of measuring.

## 2. Bad release (every request fails), no human action

| Event | Time after the push |
|---|---|
| Canary pods receiving traffic (20%) | about 18 s |
| Analysis run created | about 13 s |
| First failed measurement (error ratio 1.0) | about 56 s |
| Second failed measurement, rollout aborted (Degraded) | 76 s |

- Requests that failed for users: **49 of 433** in the 96 second window.
- Peak 5 minute error ratio 3.4% and peak 1 hour ratio 1.3%, both below the 7.2%
  fast-burn threshold, so no burn-rate alert fired. The canary stopped the damage
  before the SLO alerts would have needed to.
- The p95 latency check passed (failing requests return quickly). The error ratio
  check is the one that caught this release.
- After the abort the stable image kept serving. Argo CD showed Synced but
  Degraded, because Git still contained the bad release.
- Recovery: `git revert` of the bad commit. The rollout returned to Healthy with
  no new canary, because the reverted spec matches the stable ReplicaSet.

## Comparison with no analysis (Day 4)

With fixed pauses, the same kind of release served errors from the canary
(9 of 40 test requests failed) and nothing detected it. It would have continued
to 50% and 100% unless a person aborted it.

## Measurement notes

- Single run. Day 10 repeats each scenario 3 times and reports the median.
- The first version of my watcher reported the analysis start from old,
  finished AnalysisRuns. The reliable start time is the age of the new run.
- Polling resolution is roughly 6 seconds, so times are accurate to about that.
