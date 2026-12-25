# Runbook: handle an incident from the agent

The agent investigates and proposes. A person decides. The agent never changes the
cluster itself.

## 1. Open the dashboard

    kubectl -n ops port-forward svc/incident-agent 18081:8080

Open <http://localhost:18081/dashboard>. The page opens on the newest incident that is
waiting for approval. It refreshes every 10 seconds.

## 2. Read in this order

1. **Verified facts** are measured by the collectors: the timings, the commit and diff,
   the error ratios of the canary and the stable version, the rollout state. Trust these.
2. **AI diagnosis** is model output. It was checked against the evidence, but it can still
   be wrong. Compare its cause with the verified facts. If it names the same change, good.
3. **Missing information** and the notes under the timeline tell you what the agent could
   not see.

## 3. Decide

- **Approve** only if the cause matches what you can see and a rollback is the right fix.
- **Reject** if the diagnosis looks wrong or the situation has already changed.
- Enter your name. It is written to the audit log. A second decision on the same incident
  is refused.

The same decision through the API:

    curl -s -X POST localhost:18081/incidents/<incident_id>/decision \
      -H 'Content-Type: application/json' \
      -d '{"decision": "approve", "actor": "your-name"}'

## 4. Carry out the fix

Approval is a record, not a rollback. To fix the release, revert the bad commit in Git;
Argo CD does the rest:

    git revert --no-edit <bad-commit> && git push origin main
    kubectl annotate application sample-app -n argocd argocd.argoproj.io/refresh=normal --overwrite

The rollout should be `Healthy` within about 10 seconds and the alert should clear within
about 40 seconds. (The agent can also prepare a rollback pull request, but that needs a
GitHub token with write access to this repository and has not been tested live.)

## 5. Afterwards

- Postmortem: the **Show postmortem** button, or
  `curl "localhost:18081/incidents/<incident_id>/postmortem?format=markdown"`.
- Audit trail: the panel at the bottom of the dashboard, or `curl localhost:18081/audit`.
- Incidents and the audit log are stored on the agent's volume and survive a restart. They
  are deleted with the cluster, so export what you want to keep.
