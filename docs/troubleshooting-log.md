# Troubleshooting log

Problems hit while building this project, with the cause and the fix.

| Problem | Cause | Fix |
|---|---|---|
| Ruff passed locally but failed in CI (`I001`, unsorted imports) | Ruff decides which imports are first-party from the folder it runs in. CI ran it from the repo root and could not see `main.py` | Added `ruff.toml` with `src = ["app"]`, so results match from any folder |
| `kubectl apply` of Argo Rollouts and Argo CD failed with `metadata.annotations: Too long` | Their CRDs exceed the 256 KB limit for the annotation that client-side apply stores | Use `kubectl apply --server-side --force-conflicts` |
| Grafana's datasource reload returned HTTP 500 and the new pod crash-looped | Two datasource ConfigMaps were marked as default: Prometheus, and the one the `loki-stack` chart publishes even with its own Grafana disabled | Set `loki.isDefault: false` in `observability/loki-stack-values.yaml` |
| `helm upgrade` failed with `context deadline exceeded` | A temporary network timeout while downloading a chart from GitHub | Used the chart already cached by the first install |
