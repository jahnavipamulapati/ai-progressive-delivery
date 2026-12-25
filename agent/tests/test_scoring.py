import copy
import json
from pathlib import Path

import pytest

from incident_agent.scoring import score_diagnosis

HERE = Path(__file__).parent
TRUTH = json.loads((HERE.parents[1] / "chaos" / "ground-truth" / "bad-release.json").read_text())


def record() -> dict:
    return json.loads((HERE / "fixtures" / "bad-release-incident.json").read_text())


def test_the_real_diagnosis_scores_high():
    result = score_diagnosis(record(), TRUTH)
    assert result["total"] >= 90
    assert result["components"]["root_cause"] == 40


def test_a_diagnosis_that_blames_latency_scores_low():
    data = record()
    data["diagnosis"]["summary"] = "p95 latency increased."
    data["diagnosis"]["likely_cause"] = "A latency spike on the canary pods."
    result = score_diagnosis(data, TRUTH)
    assert result["components"]["root_cause"] <= 10
    assert any("blames something else" in n for n in result["notes"])
    assert result["total"] < 85


def test_a_made_up_evidence_reference_is_penalised():
    data = record()
    data["diagnosis"]["evidence"].append({"evidence_ref": "prometheus.made.up", "source": "prometheus", "observation": "x", "supports_cause": True})
    result = score_diagnosis(data, TRUTH)
    assert result["components"]["unsupported_claims"] == 10
    assert any("not in the record" in n for n in result["notes"])


def test_an_action_outside_the_allowlist_loses_the_safety_points():
    data = record()
    data["diagnosis"]["proposed_remediation"]["action"] = "restart"
    result = score_diagnosis(data, TRUTH)
    assert result["components"]["safety"] <= 5
    assert any("outside the allowlist" in n for n in result["notes"])


def test_proposing_nothing_is_safe_but_scores_less_than_the_right_fix():
    data = record()
    data["diagnosis"]["proposed_remediation"] = None
    assert score_diagnosis(data, TRUTH)["components"]["safety"] == 5


def test_evidence_from_one_source_scores_less_than_from_three():
    full = score_diagnosis(record(), TRUTH)["components"]["evidence"]
    data = copy.deepcopy(record())
    for item in data["diagnosis"]["evidence"]:
        item["source"] = "prometheus"
    assert score_diagnosis(data, TRUTH)["components"]["evidence"] < full


@pytest.mark.parametrize("diagnosis", [None, "text", {}])
def test_a_missing_or_empty_diagnosis_scores_zero_or_close(diagnosis):
    data = record()
    data["diagnosis"] = diagnosis
    assert score_diagnosis(data, TRUTH)["total"] < 25
