#!/usr/bin/env bash
# Releases a deliberately bad version of sample-app (every request fails) and
# records a timeline: Argo CD sync, canary abort, alert, agent diagnosis.
# Saves the full incident record to chaos/runs/. Set RECOVER=1 to also revert the
# bad release and time the recovery; without it, revert by hand afterwards.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
TIMELINE=/tmp/live-timeline.txt
PIDS=()
cleanup() { for p in "${PIDS[@]:-}"; do kill "$p" 2>/dev/null || true; done; }
trap cleanup EXIT

echo "=== preflight"
[ -z "$(git status --porcelain -- . ':(exclude)chaos/runs')" ] || { echo "working tree is not clean, stopping"; exit 1; }
git fetch -q
[ "$(git rev-parse HEAD)" = "$(git rev-parse origin/main)" ] || { echo "local main differs from origin/main, stopping"; exit 1; }
PHASE=$(kubectl get rollout sample-app -n sample-app -o jsonpath='{.status.phase}')
[ "$PHASE" = "Healthy" ] || { echo "rollout phase is $PHASE, not Healthy, stopping"; exit 1; }
kubectl get pods -n ops -l app=incident-agent --no-headers | grep -q Running || { echo "agent pod is not Running, stopping"; exit 1; }
grep -q '^  version: "1.0.3"' helm/app/values.yaml && grep -q '^  errorRate: "0"' helm/app/values.yaml \
  || { echo "values.yaml is not the expected healthy 1.0.3, stopping"; exit 1; }
echo "ok: clean tree, in sync, rollout Healthy, agent Running"

kubectl port-forward -n monitoring svc/monitoring-kube-prometheus-prometheus 19090:9090 >/dev/null 2>&1 & PIDS+=($!)
kubectl port-forward -n ops deploy/incident-agent 18081:8080 >/dev/null 2>&1 & PIDS+=($!)
sleep 5
N0=$(curl -s localhost:18081/incidents | python3 -c "import sys,json;print(len(json.load(sys.stdin)))")
echo "agent incidents before the test: $N0"

echo "=== releasing the bad version"
sed -i 's/^  version: "1.0.3"/  version: "1.0.4"/; s/^  errorRate: "0"/  errorRate: "1"/' helm/app/values.yaml
git diff --stat | tail -1
[ "$(git diff -U0 helm/app/values.yaml | grep -c '^[-+] ')" = "4" ] || { echo "unexpected diff, restoring"; git checkout helm/app/values.yaml; exit 1; }
git commit -qam "Release 1.0.4: BAD release on purpose to test the incident agent"
BAD_SHA=$(git rev-parse HEAD)
T0=$(date +%s)
git push -q origin main
kubectl annotate application sample-app -n argocd argocd.argoproj.io/refresh=normal --overwrite >/dev/null
echo "pushed $BAD_SHA at $(date -u +%T) UTC (t0). Watching up to 8 minutes..."
echo "bad release commit: $BAD_SHA   t0: $(date -u -d @$T0 +%FT%TZ)" > "$TIMELINE"

declare -A SEEN
mark() { local key=$1; shift
  if [ -z "${SEEN[$key]:-}" ]; then
    SEEN[$key]=$(( $(date +%s) - T0 ))
    printf '+%4ds  %s\n' "${SEEN[$key]}" "$*" | tee -a "$TIMELINE"
  fi; }

DONE=0
while [ $(( $(date +%s) - T0 )) -lt 480 ] && [ $DONE -eq 0 ]; do
  rev=$(kubectl get application sample-app -n argocd -o jsonpath='{.status.sync.revision}' 2>/dev/null || true)
  [ "$rev" = "$BAD_SHA" ] && mark sync "Argo CD synced the bad release"

  ro=$(kubectl get rollout sample-app -n sample-app -o jsonpath='{.status.phase}|{.status.abort}' 2>/dev/null || true)
  case "$ro" in
    Progressing\|*|Paused\|*) mark canary "canary started (rollout phase ${ro%%|*})";;
  esac
  case "$ro" in *\|true) mark abort "rollout ABORTED by canary analysis (phase ${ro%%|*})";; esac

  while read -r name state; do
    [ -n "$name" ] && mark "alert_${name}_${state}" "alert $name is $state"
  done < <(curl -s localhost:19090/api/v1/query --data-urlencode 'query=ALERTS{alertname=~"SampleApp.*"}' 2>/dev/null \
    | python3 -c "
import sys, json
for r in json.load(sys.stdin)['data']['result']:
    print(r['metric']['alertname'], r['metric']['alertstate'])" 2>/dev/null || true)

  info=$(curl -s localhost:18081/incidents 2>/dev/null | python3 -c "
import sys, json
d = json.load(sys.stdin)
last = d[-1] if d else {}
print(len(d), last.get('analyzed'), last.get('context_status'), last.get('ai_status'))" 2>/dev/null || echo "0 None None None")
  set -- $info
  if [ "${1:-0}" -gt "$N0" ]; then
    mark agent_received "agent received an alert (firing: analyzed=$2)"
    [ "${4:-None}" = "completed" ] && { mark agent_done "agent diagnosis completed"; DONE=1; }
    [ "${4:-None}" = "failed" ] && { mark agent_done "agent diagnosis FAILED"; DONE=1; }
  fi
  sleep 5
done

echo; echo "=== agent diagnosis (latest incident)"
curl -s localhost:18081/incidents | python3 -c "
import sys, json
d = json.load(sys.stdin)
i = d[-1] if d else {}
print('incident_id      :', i.get('incident_id'))
print('firing           :', i.get('firing'))
print('context_status   :', i.get('context_status'))
print('ai_status        :', i.get('ai_status'), i.get('ai_error', ''))
print('approval_status  :', i.get('approval_status'))
k = i.get('context', {}).get('evidence', {}).get('kubernetes', {})
print('kubernetes errors:', k.get('errors'))
d = i.get('diagnosis')
if d:
    print('severity/conf    :', d['severity'], d['confidence'])
    print('summary          :', d['summary'][:500])
    print('likely_cause     :', d['likely_cause'][:500])
    print('evidence         :', [(e['source'], e['supports_cause']) for e in d['evidence']])
    print('recommended      :', [a[:120] for a in d['recommended_actions'][:4]])
    print('proposed fix     :', d.get('proposed_remediation'))
"

echo "=== saving the incident record"
OUT="$ROOT/chaos/runs"; mkdir -p "$OUT"
STAMP=$(date -u -d @"$T0" +%Y%m%dT%H%M%SZ)
curl -s localhost:18081/incidents | python3 -c "
import sys, json
items = [i for i in json.load(sys.stdin) if 'SampleAppCanaryAborted' in i.get('firing', []) and i.get('analyzed')]
if not items:
    sys.exit(1)
json.dump(items[-1], open('$OUT/$STAMP-incident.json', 'w'), indent=2, sort_keys=True)
print('saved $OUT/$STAMP-incident.json')" || echo "WARNING: no analyzed SampleAppCanaryAborted incident found to save"

if [ "${RECOVER:-0}" = "1" ]; then
  echo "=== recovering: reverting $BAD_SHA"
  git revert --no-edit "$BAD_SHA" >/dev/null
  T1=$(date +%s)
  git push -q origin main
  kubectl annotate application sample-app -n argocd argocd.argoproj.io/refresh=normal --overwrite >/dev/null
  echo "revert pushed at $(date -u +%T) UTC (t1)" | tee -a "$TIMELINE"
  declare -A REC
  markr() { local k=$1; shift
    [ -n "${REC[$k]:-}" ] || { REC[$k]=$(( $(date +%s) - T1 )); printf 'recovery +%4ds  %s\n' "${REC[$k]}" "$*" | tee -a "$TIMELINE"; }; }
  while [ $(( $(date +%s) - T1 )) -lt 300 ]; do
    ro=$(kubectl get rollout sample-app -n sample-app -o jsonpath='{.status.phase}|{.status.abort}' 2>/dev/null || true)
    case "$ro" in Healthy\|*) markr healthy "rollout Healthy again";; esac
    n=$(curl -s localhost:19090/api/v1/query --data-urlencode 'query=ALERTS{alertname="SampleAppCanaryAborted"}' 2>/dev/null \
      | python3 -c "import sys,json;print(len(json.load(sys.stdin)['data']['result']))" 2>/dev/null || echo x)
    if [ -n "${REC[healthy]:-}" ] && [ "$n" = "0" ]; then markr cleared "alert SampleAppCanaryAborted cleared"; break; fi
    sleep 5
  done
  cp "$TIMELINE" "$OUT/$STAMP-timeline.txt"
  echo "final: $(kubectl get rollout sample-app -n sample-app -o jsonpath='phase={.status.phase} abort={.status.abort}')"
else
  cp "$TIMELINE" "$OUT/$STAMP-timeline.txt"
  echo "THE BAD RELEASE IS STILL IN GIT. Revert it: git revert $BAD_SHA"
fi
echo "timeline saved in $TIMELINE and $OUT/$STAMP-timeline.txt"
