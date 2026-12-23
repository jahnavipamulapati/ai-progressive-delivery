"""Strict allowlist and dry-run planning for GitOps rollback."""

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict

REPOSITORY = "jahnavipamulapati/ai-progressive-delivery"
TARGET_FILE = "helm/app/values.yaml"
SHA_PATTERN = re.compile(r"^[0-9a-f]{40}$")
CHECKSUM_PATTERN = re.compile(r"^[0-9a-f]{64}$")


class RemediationRequest(BaseModel):
    """A narrowly scoped request to roll back the sample-app Rollout."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    action: Literal["rollback"]
    namespace: Literal["sample-app"]
    rollout_name: Literal["sample-app"]
    requires_human_approval: Literal[True] = True


class RollbackNotAllowed(ValueError):
    """Raised when a rollback request fails a safety check."""


def plan_rollback(
    incident: dict,
    lkg_record: dict,
    expected_head: str,
    actual_head: str,
    expected_values_sha256: str,
    actual_values_sha256: str,
) -> dict:
    """Create a rollback plan without modifying Git or Kubernetes."""

    if incident.get("approval_status") != "approved":
        raise RollbackNotAllowed("Incident has not been approved")

    decision = incident.get("approval_decision")
    if not isinstance(decision, dict) or decision.get("decision") != "approve":
        raise RollbackNotAllowed("A valid approval decision is missing")

    diagnosis = incident.get("diagnosis")
    if not isinstance(diagnosis, dict):
        raise RollbackNotAllowed("Incident diagnosis is missing")

    proposal = diagnosis.get("proposed_remediation")
    try:
        request = RemediationRequest.model_validate(proposal)
    except Exception as exc:
        raise RollbackNotAllowed("Stored remediation proposal is invalid") from exc

    if not request.requires_human_approval:
        raise RollbackNotAllowed("Human approval is required")

    if not isinstance(lkg_record, dict):
        raise RollbackNotAllowed("LKG record is invalid")

    if lkg_record.get("schema_version") != 1:
        raise RollbackNotAllowed("Unsupported LKG record version")

    if lkg_record.get("repository") != REPOSITORY:
        raise RollbackNotAllowed("LKG repository does not match")

    if lkg_record.get("target_file") != TARGET_FILE:
        raise RollbackNotAllowed("LKG target file does not match")

    target_commit = lkg_record.get("last_known_good_commit")
    target_checksum = lkg_record.get("values_sha256")

    if not isinstance(target_commit, str) or not SHA_PATTERN.fullmatch(target_commit):
        raise RollbackNotAllowed("LKG commit SHA is invalid")

    if not isinstance(target_checksum, str) or not CHECKSUM_PATTERN.fullmatch(target_checksum):
        raise RollbackNotAllowed("LKG values checksum is invalid")

    verification = lkg_record.get("verification")
    if not isinstance(verification, dict) or verification.get("status") not in {
        "manually_verified",
        "verified",
    }:
        raise RollbackNotAllowed("LKG release has not been verified")

    release = lkg_record.get("release")
    if not isinstance(release, dict):
        raise RollbackNotAllowed("LKG release identity is missing")

    if (
        release.get("namespace") != request.namespace
        or release.get("rollout") != request.rollout_name
    ):
        raise RollbackNotAllowed("LKG release target does not match the proposal")

    if not isinstance(expected_head, str) or not SHA_PATTERN.fullmatch(expected_head):
        raise RollbackNotAllowed("Incident snapshot HEAD is invalid")

    if not isinstance(actual_head, str) or not SHA_PATTERN.fullmatch(actual_head):
        raise RollbackNotAllowed("Current Git HEAD is invalid")

    if expected_head != actual_head:
        raise RollbackNotAllowed("Git branch changed after the incident snapshot")

    if not isinstance(expected_values_sha256, str) or not CHECKSUM_PATTERN.fullmatch(expected_values_sha256):
        raise RollbackNotAllowed("Incident values checksum is invalid")

    if not isinstance(actual_values_sha256, str) or not CHECKSUM_PATTERN.fullmatch(actual_values_sha256):
        raise RollbackNotAllowed("Current values checksum is invalid")

    if expected_values_sha256 != actual_values_sha256:
        raise RollbackNotAllowed("Helm values changed after the incident snapshot")

    if actual_values_sha256 == target_checksum:
        raise RollbackNotAllowed("Current configuration already matches the LKG release")

    if actual_head == target_commit:
        raise RollbackNotAllowed("Current Git HEAD already matches the LKG commit")

    return {
        "status": "dry_run",
        "action": "rollback",
        "repository": REPOSITORY,
        "target_file": TARGET_FILE,
        "restore_from_commit": target_commit,
        "expected_current_head": expected_head,
        "target_values_sha256": target_checksum,
        "namespace": request.namespace,
        "rollout_name": request.rollout_name,
        "requires_github_pr": True,
        "cluster_modified": False,
    }
