# Destroy-and-rebuild test

Goal: show the platform can be rebuilt from this repository, and that the rebuilt
cluster passes the same end-to-end test as the original. Done on 25 December 2026
on one machine (WSL2 Ubuntu, 10 GB memory limit for WSL).

## What was done

1. `kind delete cluster --name aipd` removed the whole cluster, including the agent's
   saved incidents and its secret.
2. `bash infra/bootstrap.sh` rebuilt it. Start 18:58:21 UTC, exit code 0, **1015 s
   (about 16 minutes)**. The Docker image cache on the machine was warm, so this is
   not a cold-start figure.
3. `bash scripts/create-agent-secret.sh` stored the Gemini key (a hidden prompt; the
   key is never written to a file) and `kubectl apply -f infra/incident-agent.yaml`
   replaced the placeholder agent with the real one.
4. `RECOVER=1 bash scripts/live-bad-release.sh` ran the bad-release test on the
   rebuilt cluster (run 6 in `docs/live-incident-results.md`).

## Result

- After the bootstrap: 36 pods Running, none failing; `sample-app` Synced and
  Healthy in Argo CD; the rollout at 5 of 5.
- Stage times from the log: monitoring stack installed at 19:07:25 (about 9 minutes
  in, including two failed chart downloads), Loki at 19:12:06, bootstrap finished at
  about 19:15.
- Bad-release run on the rebuilt cluster: canary aborted at +81 s, alert firing at
  +145 s, agent diagnosis at +168 s, correct cause named and only the allowlisted
  rollback proposed (score 95). After the revert the rollout was Healthy in 11 s and
  the alert cleared in 33 s. The abort time is inside the range of the five earlier
  runs. The canary start, alert firing, agent diagnosis and rollout recovery were each
  a few seconds above it, and the alert-cleared time a few seconds below. One run on a
  fresh cluster is not enough to say whether that difference is real.

## Findings

- Helm timed out twice downloading the monitoring chart from GitHub's servers
  ("context deadline exceeded"). The script's `retry` helper tried again and the third
  attempt worked, so no fix was needed. If it fails all three times, run the script
  again: it skips what already exists.
- One manual step remains by design: the Gemini key cannot be stored in Git, so
  `scripts/create-agent-secret.sh` must be run after the bootstrap.
- `check-tools.sh` still told the user to "start Day 2"; the message was fixed.

## Lost on purpose when the cluster is deleted

The agent's saved incidents and audit log (the runs worth keeping are exported to
`chaos/runs/` in Git), the Gemini secret, and Grafana's generated admin password.

## Not tested

- A cold start (empty Docker cache) or a different machine.
- Restoring after a Windows reboot or a WSL restart.
- A rebuild with the optional GitHub tokens set.
