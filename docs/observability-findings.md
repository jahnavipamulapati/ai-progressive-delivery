# Observability findings (Day 5)

## A short burst of errors can be invisible to rate()

The app creates the `status="500"` counter only when the first 500 happens.
`rate()` measures the increase between samples, and the first sample of a brand
new series has nothing before it to compare with. So errors that happen before
Prometheus first scrapes the series are never counted.

Evidence from a controlled test (one of five pods failing for about 100 seconds):

- The first recorded value of the 5xx counter was already 9, so the first
  9 errors were invisible to `rate()`.
- A first test with a short burst (60 requests in a few seconds) produced an
  error ratio of 0 even though Loki logged the errors.
- A sustained fault was visible: the error ratio peaked at 0.23 (about one pod
  in five), with a delay of roughly 40 seconds from the first error. Part of the
  delay is the 1-minute rate window plus the 15-second scrape interval.

Decision: create the `status="500"` series at startup with a value of 0, so the
first error is counted (done at the start of Day 6). Multi-window burn-rate
alerts are designed to cope with the remaining delay.

## Dashboard design

The error-ratio and p95 latency panels are grouped by the label
`rollouts_pod_template_hash`, which Argo Rollouts puts on pods. During a canary
the new version has a different hash, so its error rate is measured separately
instead of being diluted by the stable pods.
