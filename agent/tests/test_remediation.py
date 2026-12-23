"""Tests for remediation allowlisting and dry-run rollback planning."""

import pytest
from pydantic import ValidationError

from incident_agent.remediation import (
    RemediationRequest,
    RollbackNotAllowed,
    plan_rollback,
)

CURRENT_HEAD = "a" * 40
LKG_COMMIT = "b" * 40
CURRENT_CHECKSUM = "c" * 64
LKG_CHECKSUM = "d" * 64


def valid_request() -> dict:
    return {
        "action": "rollback",
        "namespace": "sample-app",
        "rollout_name": "sample-app",
        "requires_human_approval": True,
    }


def valid_incident() -> dict:
    return {
        "approval_status": "approved",
        "approval_decision": {"decision": "approve", "actor": "reviewer"},
        "diagnosis": {"proposed_remediation": valid_request()},
    }


def valid_lkg() -> dict:
    return {
        "schema_version": 1,
        "repository": "jahnavipamulapati/ai-progressive-delivery",
        "target_file": "helm/app/values.yaml",
        "last_known_good_commit": LKG_COMMIT,
        "values_sha256": LKG_CHECKSUM,
        "release": {
            "namespace": "sample-app",
            "rollout": "sample-app",
            "app_version": "1.0.3",
        },
        "verification": {
            "status": "manually_verified",
            "evidence": "Test fixture",
        },
    }


def make_plan(**overrides):
    args = {
        "incident": valid_incident(),
        "lkg_record": valid_lkg(),
        "expected_head": CURRENT_HEAD,
        "actual_head": CURRENT_HEAD,
        "expected_values_sha256": CURRENT_CHECKSUM,
        "actual_values_sha256": CURRENT_CHECKSUM,
    }
    args.update(overrides)
    return plan_rollback(**args)


def test_allowed_rollback_request_is_accepted():
    request = RemediationRequest.model_validate(valid_request())

    assert request.action == "rollback"
    assert request.namespace == "sample-app"
    assert request.rollout_name == "sample-app"
    assert request.requires_human_approval is True


def test_human_approval_is_required_by_default():
    data = valid_request()
    del data["requires_human_approval"]

    assert RemediationRequest.model_validate(data).requires_human_approval is True


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("action", "restart"),
        ("action", "delete"),
        ("namespace", "default"),
        ("namespace", "kube-system"),
        ("rollout_name", "another-app"),
    ],
)
def test_unallowlisted_action_or_target_is_rejected(field, value):
    data = valid_request()
    data[field] = value

    with pytest.raises(ValidationError):
        RemediationRequest.model_validate(data)


def test_human_approval_cannot_be_disabled():
    data = valid_request()
    data["requires_human_approval"] = False

    with pytest.raises(ValidationError):
        RemediationRequest.model_validate(data)


def test_unexpected_execution_parameters_are_rejected():
    data = valid_request()
    data["command"] = "kubectl delete pods --all"

    with pytest.raises(ValidationError):
        RemediationRequest.model_validate(data)


def test_missing_action_is_rejected():
    data = valid_request()
    del data["action"]

    with pytest.raises(ValidationError):
        RemediationRequest.model_validate(data)


def test_valid_approved_incident_produces_dry_run_plan():
    result = make_plan()

    assert result["status"] == "dry_run"
    assert result["action"] == "rollback"
    assert result["restore_from_commit"] == LKG_COMMIT
    assert result["target_values_sha256"] == LKG_CHECKSUM
    assert result["requires_github_pr"] is True
    assert result["cluster_modified"] is False


@pytest.mark.parametrize("status", ["pending", "rejected", "not_required", None])
def test_unapproved_incident_is_rejected(status):
    incident = valid_incident()
    incident["approval_status"] = status

    with pytest.raises(RollbackNotAllowed, match="not been approved"):
        make_plan(incident=incident)


def test_missing_approval_decision_is_rejected():
    incident = valid_incident()
    incident["approval_decision"] = None

    with pytest.raises(RollbackNotAllowed, match="approval decision"):
        make_plan(incident=incident)


def test_missing_remediation_proposal_is_rejected():
    incident = valid_incident()
    incident["diagnosis"]["proposed_remediation"] = None

    with pytest.raises(RollbackNotAllowed, match="proposal is invalid"):
        make_plan(incident=incident)


def test_wrong_lkg_repository_is_rejected():
    record = valid_lkg()
    record["repository"] = "someone/else"

    with pytest.raises(RollbackNotAllowed, match="repository"):
        make_plan(lkg_record=record)


def test_unverified_lkg_is_rejected():
    record = valid_lkg()
    record["verification"]["status"] = "unverified"

    with pytest.raises(RollbackNotAllowed, match="not been verified"):
        make_plan(lkg_record=record)


def test_invalid_lkg_commit_is_rejected():
    record = valid_lkg()
    record["last_known_good_commit"] = "not-a-commit"

    with pytest.raises(RollbackNotAllowed, match="commit SHA"):
        make_plan(lkg_record=record)


def test_stale_git_head_is_rejected():
    with pytest.raises(RollbackNotAllowed, match="branch changed"):
        make_plan(actual_head="e" * 40)


def test_stale_helm_values_are_rejected():
    with pytest.raises(RollbackNotAllowed, match="values changed"):
        make_plan(actual_values_sha256="f" * 64)


def test_already_restored_configuration_is_rejected():
    with pytest.raises(RollbackNotAllowed, match="already matches"):
        make_plan(
            expected_values_sha256=LKG_CHECKSUM,
            actual_values_sha256=LKG_CHECKSUM,
        )
