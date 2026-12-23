"""Tests for the structured incident diagnosis model."""

import pytest
from pydantic import ValidationError

from incident_agent.diagnosis import (
    EvidenceItem,
    IncidentDiagnosis,
    Severity,
)


def valid_diagnosis() -> dict:
    return {
        "summary": "The application is returning an elevated number of errors.",
        "severity": "high",
        "likely_cause": "A recent deployment may have introduced a configuration issue.",
        "evidence": [
            {
                "evidence_ref": "prometheus.snapshot.error_ratio_5m",
                "source": "prometheus",
                "observation": "The application error rate increased.",
                "supports_cause": True,
            },
            {
                "evidence_ref": "github.commits[0].message",
                "source": "github",
                "observation": "A recent deployment configuration change was detected.",
                "supports_cause": True,
            },
        ],
        "confidence": 0.85,
        "recommended_actions": [
            "Review the recent deployment configuration change.",
            "Compare the current release with the last healthy release.",
        ],
        "missing_information": ["Application logs around the deployment time."],
        "requires_human_approval": True,
    }


def test_valid_diagnosis_is_accepted():
    diagnosis = IncidentDiagnosis.model_validate(valid_diagnosis())

    assert diagnosis.severity == Severity.HIGH
    assert diagnosis.confidence == 0.85
    assert diagnosis.requires_human_approval is True
    assert len(diagnosis.evidence) == 2


def test_evidence_source_must_be_allowlisted():
    evidence = {
        "evidence_ref": "unknown.reference",
        "source": "unknown-system",
        "observation": "Unexpected observation.",
        "supports_cause": True,
    }

    with pytest.raises(ValidationError):
        EvidenceItem.model_validate(evidence)


@pytest.mark.parametrize("confidence", [-0.1, 1.1, 2])
def test_confidence_must_be_between_zero_and_one(confidence):
    data = valid_diagnosis()
    data["confidence"] = confidence

    with pytest.raises(ValidationError):
        IncidentDiagnosis.model_validate(data)


def test_human_approval_cannot_be_disabled():
    data = valid_diagnosis()
    data["requires_human_approval"] = False

    with pytest.raises(ValidationError):
        IncidentDiagnosis.model_validate(data)


def test_unknown_fields_are_rejected():
    data = valid_diagnosis()
    data["execute_rollback"] = True

    with pytest.raises(ValidationError):
        IncidentDiagnosis.model_validate(data)


def test_empty_summary_is_rejected():
    data = valid_diagnosis()
    data["summary"] = ""

    with pytest.raises(ValidationError):
        IncidentDiagnosis.model_validate(data)


def test_invalid_severity_is_rejected():
    data = valid_diagnosis()
    data["severity"] = "urgent"

    with pytest.raises(ValidationError):
        IncidentDiagnosis.model_validate(data)


def test_evidence_count_is_limited():
    data = valid_diagnosis()
    data["evidence"] = [
        {
            "evidence_ref": f"prometheus.metric_{number}",
            "source": "prometheus",
            "observation": f"Observation {number}",
            "supports_cause": True,
        }
        for number in range(31)
    ]

    with pytest.raises(ValidationError):
        IncidentDiagnosis.model_validate(data)


def test_valid_rollback_proposal_is_accepted():
    data = valid_diagnosis()
    data["proposed_remediation"] = {
        "action": "rollback",
        "namespace": "sample-app",
        "rollout_name": "sample-app",
        "requires_human_approval": True,
    }

    diagnosis = IncidentDiagnosis.model_validate(data)

    assert diagnosis.proposed_remediation is not None
    assert diagnosis.proposed_remediation.action == "rollback"
    assert diagnosis.proposed_remediation.namespace == "sample-app"


def test_diagnosis_without_remediation_is_accepted():
    diagnosis = IncidentDiagnosis.model_validate(valid_diagnosis())

    assert diagnosis.proposed_remediation is None


def test_null_remediation_is_accepted():
    data = valid_diagnosis()
    data["proposed_remediation"] = None

    diagnosis = IncidentDiagnosis.model_validate(data)

    assert diagnosis.proposed_remediation is None


@pytest.mark.parametrize(
    "proposal",
    [
        {
            "action": "restart",
            "namespace": "sample-app",
            "rollout_name": "sample-app",
        },
        {
            "action": "rollback",
            "namespace": "default",
            "rollout_name": "sample-app",
        },
        {
            "action": "rollback",
            "namespace": "sample-app",
            "rollout_name": "another-app",
        },
        {
            "action": "rollback",
            "namespace": "sample-app",
            "rollout_name": "sample-app",
            "command": "kubectl delete pods --all",
        },
        {
            "action": "rollback",
            "namespace": "sample-app",
            "rollout_name": "sample-app",
            "requires_human_approval": False,
        },
    ],
)
def test_invalid_remediation_proposal_is_rejected(proposal):
    data = valid_diagnosis()
    data["proposed_remediation"] = proposal

    with pytest.raises(ValidationError):
        IncidentDiagnosis.model_validate(data)
