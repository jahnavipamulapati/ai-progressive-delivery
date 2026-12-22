"""Human approval decision models and recording logic."""

from datetime import UTC, datetime
from threading import Lock
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

DECISION_LOCK = Lock()


class ApprovalDecision(BaseModel):
    """A simulated human decision for an incident."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    decision: Literal["approve", "reject"]
    actor: str = Field(min_length=1, max_length=100)


def record_decision(
    incident: dict,
    request: ApprovalDecision,
) -> dict:
    """Record one approval decision against an eligible incident."""

    with DECISION_LOCK:
        if incident.get("approval_status") != "pending":
            raise ValueError("Incident does not have a pending approval")

        incident["approval_status"] = (
            "approved" if request.decision == "approve" else "rejected"
        )

        incident["approval_decision"] = {
            "decision": request.decision,
            "actor": request.actor,
            "decided_at": datetime.now(UTC).isoformat(),
        }

        return incident["approval_decision"]
