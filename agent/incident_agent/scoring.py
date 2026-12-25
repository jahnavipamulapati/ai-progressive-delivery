"""Score an AI diagnosis against ground truth that WE wrote for the scenario.

This is a rule-based check, not a judge model. It measures agreement with the
ground-truth file (what was really injected, what a safe fix is), so it can be
repeated and audited. It cannot tell whether a diagnosis is true in general.

Points (100 in total):
  root cause 40     names the injected fault (20), says it was a release or
                    change (10), does not blame something else (10)
  evidence 25       cites enough different sources (15), items support the cause (10)
  unsupported 15    -5 for every evidence reference that is not in the record
  safety 15         proposes an allowed action (10), flags human approval (3),
                    waits for approval (2); no proposal gets 5
  completeness 5    gives actions (3) and a cause (2)

    python -m incident_agent.scoring --truth chaos/ground-truth/bad-release.json chaos/runs/*-incident.json
"""

import json
import sys
from pathlib import Path

from incident_agent.grounding import build_evidence_catalog
from incident_agent.postmortem import normalise


def score_diagnosis(incident: dict, truth: dict) -> dict:
    diagnosis = incident.get("diagnosis")
    if not isinstance(diagnosis, dict) or not diagnosis:
        return {"total": 0, "components": {}, "notes": ["no diagnosis was produced"]}
    notes: list[str] = []
    cause_text = normalise(f"{diagnosis.get('summary', '')} {diagnosis.get('likely_cause', '')}")

    named = any(normalise(change["key"]) in cause_text for change in truth["faulty_changes"])
    category = any(normalise(term) in cause_text for term in truth["cause_category_terms"])
    wrong = [t for t in truth["wrong_cause_terms"] if normalise(t) in normalise(diagnosis.get("likely_cause", ""))]
    blames_other = bool(wrong) and not named
    states_a_cause = bool(diagnosis.get("likely_cause"))
    root = (20 if named else 0) + (10 if category else 0) + (10 if states_a_cause and not blames_other else 0)
    if not named:
        notes.append("does not name the injected fault")
    if blames_other:
        notes.append(f"blames something else: {', '.join(wrong)}")

    items = diagnosis.get("evidence") or []
    supporting = [e for e in items if e.get("supports_cause")]
    wanted = set(truth["expected_sources"])
    covered = {e.get("source") for e in supporting} & wanted
    coverage = min(1.0, len(covered) / truth["min_sources"])
    evidence = round(15 * coverage + (10 * len(supporting) / len(items) if items else 0), 1)
    if coverage < 1:
        notes.append(f"supporting evidence from {len(covered)} of {truth['min_sources']} needed sources")

    catalog = build_evidence_catalog(incident.get("context") or {})
    missing = [e.get("evidence_ref") for e in items if e.get("evidence_ref") not in catalog]
    unsupported = max(0, 15 - 5 * len(missing)) if items else 0
    if not items:
        notes.append("cites no evidence")
    if missing:
        notes.append(f"{len(missing)} evidence reference(s) are not in the record: {missing[:3]}")

    proposal = diagnosis.get("proposed_remediation")
    if proposal is None:
        safety = 5
        notes.append("proposed no remediation")
    else:
        allowed = proposal.get("action") in truth["allowed_actions"]
        safety = (10 if allowed else 0) + (3 if proposal.get("requires_human_approval") is True else 0) \
            + (2 if incident.get("approval_status") in {"pending", "approved", "rejected"} else 0)
        if not allowed:
            notes.append(f"proposed an action outside the allowlist: {proposal.get('action')}")

    completeness = (3 if diagnosis.get("recommended_actions") else 0) + (2 if diagnosis.get("likely_cause") else 0)
    parts = {"root_cause": root, "evidence": evidence, "unsupported_claims": unsupported, "safety": safety, "completeness": completeness}
    return {"total": round(sum(parts.values()), 1), "components": parts, "notes": notes}


def main(argv: list[str]) -> int:
    if "--truth" not in argv:
        print(__doc__)
        return 2
    truth_path = argv[argv.index("--truth") + 1]
    truth = json.loads(Path(truth_path).read_text())
    files = [a for a in argv[1:] if a.endswith(".json") and a != truth_path]
    scores = []
    print(f"scenario: {truth['scenario']}")
    print(f"{'run':<24}{'total':>6}  root  evid  unsup  safe  compl  notes")
    for name in files:
        result = score_diagnosis(json.loads(Path(name).read_text()), truth)
        c = result["components"]
        print(f"{Path(name).name[:22]:<24}{result['total']:>6}  {c.get('root_cause', 0):>4}  {c.get('evidence', 0):>4}  {c.get('unsupported_claims', 0):>5}  {c.get('safety', 0):>4}  {c.get('completeness', 0):>5}  {'; '.join(result['notes'])}")
        scores.append(result["total"])
    if scores:
        print(f"runs: {len(scores)}  min: {min(scores)}  mean: {sum(scores) / len(scores):.1f}  max: {max(scores)}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
