"""Incident agent: receives Alertmanager webhooks and investigates firing alerts."""

import json
import logging
import os
from collections import deque
from datetime import UTC, datetime
from pathlib import Path
from threading import Lock
from uuid import uuid4

from fastapi import BackgroundTasks, FastAPI, HTTPException

from incident_agent.approval import ApprovalDecision, record_decision
from incident_agent.context import build_context
from incident_agent.gemini import GeminiClient
from incident_agent.github_pr import GitHubPR, GitHubPRError
from incident_agent.models import AlertGroup
from incident_agent.remediation import (
    CHECKSUM_PATTERN,
    REPOSITORY,
    SHA_PATTERN,
    TARGET_FILE,
    RollbackNotAllowed,
    plan_rollback,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s level=%(levelname)s msg=%(message)s",
)
log = logging.getLogger("incident-agent")

app = FastAPI(title="incident-agent")

RECENT: deque = deque(maxlen=50)
REMEDIATION_LOCK = Lock()
LKG_PATH = (
    Path(__file__).resolve().parents[2]
    / "deploy-state"
    / "last-known-good.json"
)


def handle_group(group: AlertGroup) -> None:
    """Collect evidence and diagnose firing alerts."""
    firing = [a.name for a in group.firing()]
    log.info(
        "alert group received: status=%s firing=%s labels=%s",
        group.status,
        firing,
        group.commonLabels,
    )

    incident = {
        "incident_id": str(uuid4()),
        "receivedAt": datetime.now(UTC).isoformat(),
        "status": group.status,
        "firing": firing,
        "analyzed": bool(firing),
    }

    if firing:
        try:
            context = build_context(group)
            incident["context"] = context
            incident["context_status"] = "completed"
        except Exception as exc:  # noqa: BLE001 - isolate collector failures
            incident["context_status"] = "failed"
            incident["context_error"] = type(exc).__name__
            log.warning(
                "Incident context collection failed: %s",
                type(exc).__name__,
            )
        else:
            if not os.getenv("GEMINI_API_KEY"):
                incident["ai_status"] = "not_configured"
            else:
                gemini = None
                try:
                    gemini = GeminiClient()
                    diagnosis = gemini.diagnose(context)

                    diagnosis_data = diagnosis.model_dump(mode="json")
                    incident["diagnosis"] = diagnosis_data
                    incident["ai_status"] = "completed"

                    if diagnosis_data.get("proposed_remediation") is not None:
                        incident["approval_status"] = "pending"
                    else:
                        incident["approval_status"] = "not_required"

                except Exception as exc:  # noqa: BLE001 - isolate AI failures
                    # AI failures must never prevent incident evidence from being recorded.
                    incident["ai_status"] = "failed"
                    incident["ai_error"] = type(exc).__name__
                    status_code = getattr(exc, "status_code", None)
                    if status_code is not None:
                        incident["ai_http_status"] = status_code
                    log.warning(
                        "AI diagnosis failed: %s (HTTP status: %s)",
                        type(exc).__name__,
                        status_code,
                    )

                finally:
                    if gemini is not None:
                        try:
                            gemini.close()
                        except Exception as exc:  # noqa: BLE001 - isolate AI failures
                            log.warning(
                                "Gemini client cleanup failed: %s",
                                type(exc).__name__,
                            )

    RECENT.append(incident)


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/alert")
def receive_alert(group: AlertGroup, background: BackgroundTasks):
    """Accept the alert before performing investigation."""
    background.add_task(handle_group, group)
    return {"accepted": len(group.alerts), "firing": len(group.firing())}


@app.post("/incidents/{incident_id}/decision")
def decide_incident(incident_id: str, request: ApprovalDecision):
    """Record a simulated human approval or rejection."""
    incident = next(
        (
            item
            for item in reversed(RECENT)
            if item["incident_id"] == incident_id
        ),
        None,
    )

    if incident is None:
        raise HTTPException(status_code=404, detail="Incident not found")

    try:
        decision = record_decision(incident, request)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    return {
        "incident_id": incident_id,
        "approval_status": incident["approval_status"],
        "approval_decision": decision,
    }


@app.get("/incidents")
def incidents():
    return list(RECENT)


@app.post("/incidents/{incident_id}/rollback-pr")
def create_rollback_pr(incident_id: str):
    """Prepare a human-reviewed GitOps rollback PR for an approved incident."""
    incident = next(
        (item for item in reversed(RECENT) if item["incident_id"] == incident_id),
        None,
    )
    if incident is None:
        raise HTTPException(status_code=404, detail="Incident not found")

    with REMEDIATION_LOCK:
        if incident.get("approval_status") != "approved":
            raise HTTPException(
                status_code=409,
                detail="Incident must be approved before rollback preparation",
            )
        if incident.get("remediation_status") is not None:
            raise HTTPException(
                status_code=409,
                detail="A rollback preparation attempt already exists",
            )
        incident["remediation_status"] = "preparing"

    github = None
    try:
        context = incident.get("context")
        evidence = context.get("evidence") if isinstance(context, dict) else None
        github_evidence = evidence.get("github") if isinstance(evidence, dict) else None
        snapshot = (
            github_evidence.get("release_snapshot")
            if isinstance(github_evidence, dict)
            else None
        )

        if not isinstance(snapshot, dict):
            raise RollbackNotAllowed("Incident-time GitHub snapshot is missing")

        if (
            snapshot.get("repository") != REPOSITORY
            or snapshot.get("branch") != "main"
            or snapshot.get("values_file") != TARGET_FILE
        ):
            raise RollbackNotAllowed("Incident-time GitHub snapshot identity is invalid")

        expected_head = snapshot.get("head_sha")
        expected_checksum = snapshot.get("values_sha256")
        if (
            not isinstance(expected_head, str)
            or not SHA_PATTERN.fullmatch(expected_head)
            or not isinstance(expected_checksum, str)
            or not CHECKSUM_PATTERN.fullmatch(expected_checksum)
        ):
            raise RollbackNotAllowed("Incident-time GitHub snapshot is invalid")

        try:
            lkg_record = json.loads(LKG_PATH.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise RollbackNotAllowed("Trusted LKG record could not be loaded") from exc

        github = GitHubPR()
        current = github.get_current_release_snapshot()

        plan = plan_rollback(
            incident=incident,
            lkg_record=lkg_record,
            expected_head=expected_head,
            actual_head=current.get("head_sha"),
            expected_values_sha256=expected_checksum,
            actual_values_sha256=current.get("values_sha256"),
        )

        result = github.create_rollback_pr(plan, lkg_record, incident_id)

        incident["remediation_status"] = result["status"]
        incident["remediation_plan"] = plan
        incident["remediation_pr"] = {
            "number": result["number"],
            "url": result["url"],
            "branch": result["branch"],
            "base": result["base"],
            "human_review_required": True,
            "cluster_modified": False,
        }

        return {
            "incident_id": incident_id,
            "remediation_status": incident["remediation_status"],
            "pull_request": incident["remediation_pr"],
            "cluster_modified": False,
            "human_review_required": True,
        }

    except RollbackNotAllowed as exc:
        incident["remediation_status"] = "failed"
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except GitHubPRError as exc:
        incident["remediation_status"] = "failed"
        log.warning("Rollback PR preparation failed: %s", type(exc).__name__)
        raise HTTPException(
            status_code=503,
            detail="GitHub rollback PR preparation failed",
        ) from exc
    except Exception as exc:
        incident["remediation_status"] = "failed"
        log.error("Unexpected rollback preparation failure: %s", type(exc).__name__)
        raise HTTPException(
            status_code=500,
            detail="Unexpected rollback preparation failure",
        ) from exc
    finally:
        if github is not None:
            try:
                github.close()
            except Exception as exc:  # noqa: BLE001
                log.warning("GitHub PR client cleanup failed: %s", type(exc).__name__)
