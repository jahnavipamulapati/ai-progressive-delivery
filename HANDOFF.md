# Handoff

Read this first if you are continuing the project, as a person or as an AI assistant.

## What this is

A 15-day project: AI-assisted progressive delivery and incident response on Kubernetes. A local kind cluster
(`aipd`, context `kind-aipd`) runs a sample app released through Argo CD and Argo Rollouts canaries. A bad
release is aborted automatically, an alert fires, and an incident agent (FastAPI, namespace `ops`) collects
evidence, asks Gemini for a diagnosis, checks it against the evidence, and waits for a human to approve a
rollback. It is a standalone project: keep its scenarios, numbers and write-ups separate from any other
project. Repository: `jahnavipamulapati/ai-progressive-delivery` (public).

## How to work with the owner

- One step at a time. She runs each command, pastes the output, and it is checked before the next step.
- Explain before executing. Give recipe-style guidance: what is needed, then the steps, then what to expect.
- No destructive commands, commits or pushes without her go-ahead. Do not change the architecture without
  discussing it.
- Never ask her to paste, and never write into files, the Gemini key, GitHub tokens, the Grafana password or
  any other secret. Keys are entered only at hidden prompts (`scripts/create-agent-secret.sh`).
- Do not invent MTTD or MTTR. Report only what saved timestamps show, and keep measured data separate from
  simulated or estimated data.
- Long pasted blocks get truncated in her terminal. For anything large, deliver a `.patch` file; she downloads
  it to `C:\Users\jahna\Downloads`, checks the sha256, applies it in WSL with `git apply` from
  `/mnt/c/Users/jahna/Downloads/`, runs the tests, then commits and pushes.
- The interview-preparation guide is deferred until after Day 15.

## State when this was written

- `main` is up to date with all of this (see `git log`), CI green (test, build-scan-publish, build-scan-publish-agent).
- Cluster `aipd` was rebuilt from scratch on 25 December 2026 and is healthy. The real agent runs with image
  `ghcr.io/jahnavipamulapati/incident-agent:f30807bdb8442f1ec0b97c2985764ba3e68af090`, pinned in
  `infra/incident-agent.yaml`. The Gemini secret exists. The agent's volume holds the incidents from runs 6 and 7 and one old resolved notice.
- `helm/app/values.yaml` is at the healthy version 1.0.3 with `errorRate: "0"`.
- If the cluster was stopped or deleted, rebuild: see `runbooks/troubleshooting.md` and `docs/rebuild-test.md`.

## Day 15 status

Done: the demo was recorded (run 7) and uploaded to YouTube as Unlisted; the video is linked from the top of the
README and the v1.0.0 release notes; the approved-state screenshot is in the README; incidents are marked resolved
when the alert clears; the final secret scan was done; v1.0.0 is tagged and released; the README, runbooks, rebuild
test and these notes are written. Resume bullets were drafted in chat from the measured numbers (not stored here).

Left:
1. The interview-preparation guide, built only from what was done and measured, with the limits stated honestly.

Optional if time allows: re-run chaos scenarios 1 and 4 with the real agent; add a memory-leak alert rule;
rate limit Gemini calls; test a real rollback PR with a fine-grained token limited to this repository (the
single approval attempt per incident is spent on use, so use a fresh incident).

## Things that bit us (details in `docs/troubleshooting-log.md`)

- Shipping a new agent image: CI builds an image tagged with the full commit SHA. Update the pin with
  `sed -i "s#incident-agent:[0-9a-f]\{40\}#incident-agent:${SHA}#" infra/incident-agent.yaml`, apply the manifest,
  and commit it only after it is verified on the cluster. The live test script refuses to run with a dirty tree.
- `kubectl apply` of Argo CD and Argo Rollouts needs `--server-side --force-conflicts` (CRD size).
- Argo CD polls Git about every 3 minutes; force it with
  `kubectl annotate application sample-app -n argocd argocd.argoproj.io/refresh=normal --overwrite`.
- The kubernetes Python library 37 stores the in-cluster token under `BearerToken`; the agent reads it through
  `auth_settings()`. A test uses the real in-cluster loader.
- The GHCR package must have this repository added under "Manage Actions access" with Write, or pushes are denied.
- A commit message can leak the answer to the model. The live test uses the neutral message "Release 1.0.4".
- The dashboard's security policy blocks inline styles and scripts; keep them in the static files.
- Kubernetes drops repeated events, so some timeline events can be missing. The postmortem notes when it falls
  back to another timestamp.

## Where things are

`README.md` (overview and quick start), `runbooks/` (how-to), `docs/` (measured results and findings),
`PROGRESS.md` (status and numbers), `scripts/` (live test, summary, secret creation), `chaos/runs/` (saved runs),
`chaos/ground-truth/` (scoring truth).
