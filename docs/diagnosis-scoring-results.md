# Diagnosis scoring results (Day 11)

Scenario: bad release (version 1.0.4 sets `ERROR_RATE` from 0 to 1). Ground truth
is in `chaos/ground-truth/bad-release.json`. The scorer is rule-based
(`agent/incident_agent/scoring.py`): it measures agreement with that file, not
truth in general. Run it with:

    cd agent && python -m incident_agent.scoring --truth ../chaos/ground-truth/bad-release.json ../chaos/runs/*-incident.json

| Run | Commit message | Total | Notes |
|---|---|---|---|
| 20261225T143504Z | "BAD release on purpose" (revealed the cause) | 100 | |
| 20261225T144012Z | "Release 1.0.4" | 95 | supporting evidence from 2 of 3 needed sources |
| 20261225T144425Z | "Release 1.0.4" | 95 | supporting evidence from 2 of 3 needed sources |
| 20261225T144827Z | "Release 1.0.4" | 100 | |
| 20261225T181143Z | "Release 1.0.4" | 100 | |
| 20261225T192202Z | "Release 1.0.4" | 95 | supporting evidence from 2 of 3 needed sources; run on the rebuilt cluster |
| 20261225T200927Z | "Release 1.0.4" | 100 | demo-video run; approval and automatic resolve also exercised |

Clean runs (neutral commit message): 95, 95, 100, 100, 95, 100 (mean 97.5, six runs). Every run named the injected
fault, proposed only the allowed rollback, and cited references that exist in
the record.

## What these numbers do not show

- One scenario, seven runs. This is an easy case: the Git diff and the pod spec
  change both print `errorRate` / `ERROR_RATE`, so naming the fault needs little
  reasoning. A harder case (a latency or memory fault with no obvious config
  change) has not been scored.
- The rule-based scorer can be fooled by a diagnosis that mentions the right
  words for the wrong reasons. Its tests show it scores a wrong cause, a made-up
  reference, a disallowed action and an empty diagnosis low, but it is not a
  substitute for a human reading the postmortem.
- Run 1 is kept but should not be quoted: its commit message gave away the answer.

A saved postmortem for the last run: `docs/postmortems/bad-release-20261225T144827Z.md`.
