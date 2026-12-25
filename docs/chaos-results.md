# Chaos testing results (Day 10)

Five faults were injected into the running `sample-app` Rollout (5 replicas) on
the local kind cluster `aipd`. Recovery was **manual** in every scenario: these
runs show detection and alert delivery, not AI diagnosis or automated
remediation. The alert webhook went to the incident-agent **stub**, not the full
agent. Each scenario was run once.

Times are approximate, taken from the moment the fault was applied.

| # | Fault | Injected as | Detected by | Time to alert | Recovery |
|---|---|---|---|---|---|
| 1 | HTTP 5xx spike | ERROR_RATE=1 on all 5 replicas | Fast burn-rate alert | ~2 min 44 s | Manual reset, HTTP 200 verified, alert resolved |
| 2 | High latency | LATENCY_MS=800 on all 5 replicas | Latency p95 alert | ~3 min 32 s | Manual reset, p95 back to ~47.5 ms, alert resolved |
| 3 | Memory leak | LEAK_KB_PER_REQUEST=64 on all 5 replicas | Observed in Prometheus cAdvisor metrics. **No alert rule exists.** | not alerted | Leak disabled, pods replaced one at a time |
| 4 | Database connectivity failure | DB_PORT 5432 -> 5433 on all 5 replicas | Fast burn-rate alert | ~2 min 40 s | Manual reset, HTTP 200 verified, alert resolved after the window decreased |
| 5 | Startup crash | CRASH_ON_START=true in an isolated test pod (same image as the Rollout) | Kubernetes restarts and BackOff events | n/a | Test pod deleted. The 5 real replicas were not touched. |

## Measured details

- Scenario 1: the alert reached the webhook; faults reset by hand; HTTP 200 verified.
- Scenario 2: a direct request took ~812 ms; Prometheus p95 rose to ~975 ms and returned to ~47.5 ms after recovery.
- Scenario 3: baseline memory averaged ~42.23 MiB per pod; growth was visible on all 5 pods after ~60 s; the container limit is 128 MiB.
- Scenario 5: logs show `SystemExit: 1`; the container exit code was 3 (uvicorn exits that way after a startup failure); restart count reached 3; BackOff events were generated.

## Not measured (do not quote as results)

- MTTR was **not recorded** in any scenario, so no recovery time is claimed.
- Time to alert in scenarios 1, 2 and 4 is one run each, so it is not a median.
- There is no memory alert rule, so scenario 3 has no detection time.
- No AI diagnosis, approval or rollback ran during these five experiments.

## Follow-ups

1. Add a memory alert (the leak is only visible by looking at metrics).
2. Rerun at least scenarios 1 and 4 with the real agent deployed, recording timestamps for alert, diagnosis and recovery.
