"""Incident agent: receives Alertmanager webhooks and investigates firing alerts."""

import json
import logging
import os
from collections import deque
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from threading import Lock
from uuid import uuid4

from fastapi import BackgroundTasks, FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, PlainTextResponse

from incident_agent.approval import ApprovalDecision, record_decision
from incident_agent.context import build_context
from incident_agent.gemini import GeminiClient
from incident_agent.github_pr import GitHubPR, GitHubPRError
from incident_agent.models import AlertGroup
from incident_agent.postmortem import build_postmortem, render_markdown
from incident_agent.remediation import (
    CHECKSUM_PATTERN,
    REPOSITORY,
    SHA_PATTERN,
    TARGET_FILE,
    RollbackNotAllowed,
    plan_rollback,
)
from incident_agent.store import IncidentStore

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s level=%(levelname)s msg=%(message)s",
)
log = logging.getLogger("incident-agent")

STORE = IncidentStore.from_env()
RECENT: deque = deque(maxlen=50)


def restore_incidents() -> None:
    """Reload saved incidents, so a restart does not lose them."""
    if RECENT:
        return
    for saved in STORE.load_all(RECENT.maxlen):
        RECENT.append(saved)
    if STORE.enabled:
        log.info("restored %d saved incident(s)", len(RECENT))


@asynccontextmanager
async def lifespan(_app):
    restore_incidents()
    yield


app = FastAPI(title="incident-agent", lifespan=lifespan)
REMEDIATION_LOCK = Lock()
LKG_PATH = (
    Path(__file__).resolve().parents[2]
    / "deploy-state"
    / "last-known-good.json"
)


def find_open_incident(group: AlertGroup) -> dict | None:
    """The newest still-firing incident that a resolved notice belongs to.

    Alertmanager sends the same group key in the firing and the resolved
    notification. Older records fall back to matching on alert names.
    """
    names = {a.name for a in group.alerts}
    for item in reversed(RECENT):
        if item.get("status") != "firing":
            continue
        if group.groupKey and item.get("group_key") == group.groupKey:
            return item
        if not item.get("group_key") and names and names == set(item.get("firing") or []):
            return item
    return None


def mark_resolved(incident: dict, group: AlertGroup) -> None:
    incident["status"] = "resolved"
    incident["resolvedAt"] = datetime.now(UTC).isoformat()
    STORE.save(incident)
    STORE.audit("alert_resolved", incident["incident_id"], alerts=",".join(sorted({a.name for a in group.alerts})))


def handle_group(group: AlertGroup) -> None:
    """Collect evidence and diagnose firing alerts."""
    firing = [a.name for a in group.firing()]
    if not firing and group.status == "resolved":
        open_incident = find_open_incident(group)
        if open_incident is not None:
            log.info("alert group resolved: incident=%s", open_incident["incident_id"])
            mark_resolved(open_incident, group)
            return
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
        "group_key": group.groupKey,
        "firing": firing,
        "analyzed": bool(firing),
    }
    STORE.audit("alert_received", incident["incident_id"], group_status=group.status, firing=",".join(firing))

    if firing:
        try:
            context = build_context(group)
            incident["context"] = context
            incident["context_status"] = "completed"
            STORE.audit("context_completed", incident["incident_id"])
        except Exception as exc:  # noqa: BLE001 - isolate collector failures
            incident["context_status"] = "failed"
            incident["context_error"] = type(exc).__name__
            STORE.audit("context_failed", incident["incident_id"], error=type(exc).__name__)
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
                    STORE.audit(
                        "diagnosis_completed",
                        incident["incident_id"],
                        severity=diagnosis_data.get("severity"),
                        confidence=diagnosis_data.get("confidence"),
                        proposed_action=(diagnosis_data.get("proposed_remediation") or {}).get("action"),
                    )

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
                    STORE.audit("diagnosis_failed", incident["incident_id"], error=type(exc).__name__, http_status=status_code)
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
    STORE.save(incident)


def find_incident(incident_id: str) -> dict | None:
    return next((item for item in reversed(RECENT) if item["incident_id"] == incident_id), None)


def summarise(incident: dict) -> dict:
    """A light view for lists: no evidence, no full diagnosis."""
    diagnosis = incident.get("diagnosis") or {}
    return {
        "incident_id": incident.get("incident_id"),
        "receivedAt": incident.get("receivedAt"),
        "resolvedAt": incident.get("resolvedAt"),
        "status": incident.get("status"),
        "firing": incident.get("firing"),
        "analyzed": incident.get("analyzed"),
        "context_status": incident.get("context_status"),
        "ai_status": incident.get("ai_status"),
        "ai_http_status": incident.get("ai_http_status"),
        "severity": diagnosis.get("severity"),
        "confidence": diagnosis.get("confidence"),
        "summary": (diagnosis.get("summary") or "")[:300] or None,
        "proposed_action": (diagnosis.get("proposed_remediation") or {}).get("action"),
        "approval_status": incident.get("approval_status"),
        "remediation_status": incident.get("remediation_status"),
    }


STATIC_DIR = Path(__file__).parent / "static"
DASHBOARD_FILES = {
    "/dashboard": ("dashboard.html", "text/html"),
    "/dashboard/app.css": ("dashboard.css", "text/css"),
    "/dashboard/app.js": ("dashboard.js", "text/javascript"),
}
DASHBOARD_HEADERS = {
    # Only this server's own files may load or be called; nothing from outside.
    "Content-Security-Policy": (
        "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
        "base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Cache-Control": "no-store",
}


def _dashboard_file(url_path: str) -> FileResponse:
    filename, media_type = DASHBOARD_FILES[url_path]
    return FileResponse(STATIC_DIR / filename, media_type=media_type, headers=DASHBOARD_HEADERS)


@app.get("/dashboard", include_in_schema=False)
def dashboard_page():
    return _dashboard_file("/dashboard")


@app.get("/dashboard/app.css", include_in_schema=False)
def dashboard_css():
    return _dashboard_file("/dashboard/app.css")


@app.get("/dashboard/app.js", include_in_schema=False)
def dashboard_js():
    return _dashboard_file("/dashboard/app.js")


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
        STORE.audit("approval_refused", incident_id, attempted=request.decision, actor=request.actor, reason=str(exc))
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    STORE.save(incident)
    STORE.audit(
        "approval_decision",
        incident_id,
        decision=decision.get("decision") if isinstance(decision, dict) else request.decision,
        actor=request.actor,
        approval_status=incident["approval_status"],
    )

    return {
        "incident_id": incident_id,
        "approval_status": incident["approval_status"],
        "approval_decision": decision,
    }


@app.get("/incidents")
def incidents():
    return list(RECENT)


@app.get("/incidents/summary")
def incident_summaries():
    """Newest first, without evidence: what a dashboard list needs."""
    return [summarise(item) for item in reversed(RECENT)]


@app.get("/incidents/{incident_id}")
def incident_detail(incident_id: str):
    incident = find_incident(incident_id)
    if incident is None:
        raise HTTPException(status_code=404, detail="Incident not found")
    return incident


@app.get("/incidents/{incident_id}/postmortem")
def incident_postmortem(incident_id: str, format: str = Query("json", pattern="^(json|markdown)$")):
    incident = find_incident(incident_id)
    if incident is None:
        raise HTTPException(status_code=404, detail="Incident not found")
    postmortem = build_postmortem(incident)
    if format == "markdown":
        return PlainTextResponse(render_markdown(postmortem), media_type="text/markdown")
    return postmortem


@app.get("/audit")
def audit_log(limit: int = Query(100, ge=1, le=1000)):
    return STORE.read_audit(limit)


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
            STORE.audit("rollback_pr_refused", incident_id, reason="not approved")
            raise HTTPException(
                status_code=409,
                detail="Incident must be approved before rollback preparation",
            )
        if incident.get("remediation_status") is not None:
            STORE.audit("rollback_pr_refused", incident_id, reason="attempt already exists")
            raise HTTPException(
                status_code=409,
                detail="A rollback preparation attempt already exists",
            )
        incident["remediation_status"] = "preparing"
        STORE.save(incident)
        STORE.audit("rollback_pr_started", incident_id)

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
        STORE.save(incident)
        STORE.audit("rollback_pr_finished", incident_id, remediation_status=incident.get("remediation_status"))
        if github is not None:
            try:
                github.close()
            except Exception as exc:  # noqa: BLE001
                log.warning("GitHub PR client cleanup failed: %s", type(exc).__name__)
