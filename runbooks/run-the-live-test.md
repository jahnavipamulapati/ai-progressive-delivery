# Runbook: run the live bad-release test

Releases a deliberately broken version of the sample app and records how fast the
platform reacts. About 5 minutes. It commits to `main` of this repository.

## Before you start

- Cluster up and healthy (`kubectl get rollout sample-app -n sample-app` shows `Healthy`).
- Real agent running (`kubectl -n ops get pods -l app=incident-agent` shows `Running`).
  If the secret is missing, see [troubleshooting](troubleshooting.md).
- Git tree clean and equal to `origin/main`. The script checks all of this and stops
  before changing anything if something is off.

## Steps

1. In one terminal, open the dashboard connection and leave it running:

       kubectl -n ops port-forward svc/incident-agent 18081:8080

   Then open <http://localhost:18081/dashboard>.

2. In a second terminal, from the repository root:

       RECOVER=1 bash scripts/live-bad-release.sh

   `RECOVER=1` reverts the bad release at the end and times the recovery. Without it
   the bad commit stays in Git and the script prints the `git revert` command to run.

3. Watch the dashboard. After about two minutes a `SampleAppCanaryAborted` incident
   appears. Select it, read the diagnosis, and enter your name to approve or reject
   (see [handle an incident](handle-an-incident.md)).

## What to expect (medians of seven runs)

Canary aborted at about 80 s, alert firing at about 135 s, diagnosis at about 150 s,
rollout healthy about 9 s after the revert.

## Afterwards

- The run is saved as `chaos/runs/<stamp>-incident.json` and `-timeline.txt`.
  Commit them to keep the run.
- `python3 scripts/summarize-runs.py` recomputes the results table from all saved runs.
- Score the diagnosis:

      cd agent && .venv/bin/python -m incident_agent.scoring \
        --truth ../chaos/ground-truth/bad-release.json ../chaos/runs/<stamp>-incident.json
