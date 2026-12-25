# Runbook: troubleshooting

More problems, with causes and fixes, are in [docs/troubleshooting-log.md](../docs/troubleshooting-log.md).

| Symptom | Likely cause | What to do |
|---|---|---|
| `bootstrap.sh` fails on a Helm download (`context deadline exceeded`) | Temporary network timeout reaching GitHub | The script retries 3 times. If it still fails, run it again: it skips what already exists |
| Bootstrap ends with `WARNING: secret incident-agent-secrets is missing` | The AI key is not stored in Git by design | `bash scripts/create-agent-secret.sh` then `kubectl apply -f infra/incident-agent.yaml` |
| Dashboard shows "agent unreachable" | The port-forward stopped, or the pod is down | Restart the `kubectl port-forward`; check `kubectl -n ops get pods -l app=incident-agent` |
| No incident appears after the bad release | Alert not firing yet, or not routed | Wait for the alert (about 130 s). Check `kubectl -n monitoring get secret alertmanager-monitoring-kube-prometheus-alertmanager -o jsonpath='{.data.alertmanager\.yaml}' \| base64 -d \| grep incident-agent` shows the webhook |
| Incident appears with no diagnosis | Gemini error or missing key | `kubectl -n ops logs deploy/incident-agent --tail=50`. The incident record has `ai_status` and `ai_http_status`. Temporary 429 and 5xx answers are retried twice |
| Argo CD has not picked up a new commit | It polls Git about every 3 minutes | `kubectl annotate application sample-app -n argocd argocd.argoproj.io/refresh=normal --overwrite` |
| `live-bad-release.sh` stops at preflight | Dirty tree, not in sync with `origin/main`, rollout not Healthy, agent not Running, or values not at 1.0.3 | Fix what the message names; the script has changed nothing yet |
| CI image push fails with `denied` | The GHCR package is not linked to the repository | Package settings, "Manage Actions access", add this repository with Write; re-run the job |
| Agent pod crash-loops after a manifest change | Volume permissions or a bad image tag | `kubectl -n ops describe pod -l app=incident-agent` and `kubectl -n ops logs deploy/incident-agent` |
| Cluster slow or `kubectl` times out | Not enough memory for Docker or WSL | Check `free -g` and `docker stats`; it often clears by itself. Stop other heavy programs |
| Need to see what is stored | | `kubectl -n ops exec deploy/incident-agent -- ls -la /data /data/incidents` |

## Grafana

    kubectl port-forward -n monitoring svc/monitoring-grafana 3000:80
    kubectl get secret -n monitoring monitoring-grafana -o jsonpath='{.data.admin-password}' | base64 -d; echo

Open <http://localhost:3000>, user `admin`. Do not paste the password into chat or files.

## Rebuild from scratch

    kind delete cluster --name aipd
    bash infra/bootstrap.sh
    bash scripts/create-agent-secret.sh
    kubectl apply -f infra/incident-agent.yaml

Measured at about 16 minutes with a warm Docker cache ([docs/rebuild-test.md](../docs/rebuild-test.md)).
