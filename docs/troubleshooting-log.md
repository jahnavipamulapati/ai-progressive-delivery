# Troubleshooting log

Problems hit while building this project, with the cause and the fix.

| Problem | Cause | Fix |
|---|---|---|
| Ruff passed locally but failed in CI (`I001`, unsorted imports) | Ruff decides which imports are first-party from the folder it runs in. CI ran it from the repo root and could not see `main.py` | Added `ruff.toml` with `src = ["app"]`, so results match from any folder |
| `kubectl apply` of Argo Rollouts and Argo CD failed with `metadata.annotations: Too long` | Their CRDs exceed the 256 KB limit for the annotation that client-side apply stores | Use `kubectl apply --server-side --force-conflicts` |
| Grafana's datasource reload returned HTTP 500 and the new pod crash-looped | Two datasource ConfigMaps were marked as default: Prometheus, and the one the `loki-stack` chart publishes even with its own Grafana disabled | Set `loki.isDefault: false` in `observability/loki-stack-values.yaml` |
| `helm upgrade` failed with `context deadline exceeded` | A temporary network timeout while downloading a chart from GitHub | Used the chart already cached by the first install |
| Loki queries returned 0 old errors | My query window (3 hours) was shorter than the age of the logs (over 4 hours). Loki had not lost them: a 6-hour query found them | Use a window longer than the age of the data |
| Grafana's Loki health check says `parse error ... unexpected IDENTIFIER` | Likely a version mismatch between the check query in a recent Grafana and the old Loki 2.9 from the deprecated chart (cause not verified). Real queries work | Verify with real queries and the dashboard log panel, not the health button |
| Error-ratio panel axis showed 10000% while all values were 0 | Likely Grafana's automatic axis range for a series that is all zeros | Fixed the axis to 0 to 100% in the dashboard JSON |
| Rollout rejected with `unknown field "valueFrom.podTemplateHash"` | Wrong field name. The correct one is `valueFrom.podTemplateHashValue` | Fixed the name. The server-side dry-run (`kubectl apply --dry-run=server`) caught it before anything was committed |
| An experiment report showed the analysis starting at +1 s | The watcher matched old AnalysisRuns from the previous release, still listed in the rollout tree | Use the age of the new run to get the real start time |
