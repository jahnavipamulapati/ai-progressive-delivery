"""Incident agent: receives Alertmanager webhooks and investigates firing alerts."""
import logging
from collections import deque
from datetime import UTC, datetime

from fastapi import BackgroundTasks, FastAPI

from incident_agent.context import build_context
from incident_agent.models import AlertGroup

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s level=%(levelname)s msg=%(message)s",
)
log = logging.getLogger("incident-agent")

app = FastAPI(title="incident-agent")

# The most recent alert groups, kept in memory for debugging. It is bounded, so
# it cannot grow forever.
RECENT: deque = deque(maxlen=50)


def handle_group(group: AlertGroup) -> None:
    """Runs after the webhook has already answered.

    Only firing alerts are investigated. Resolved notices are recorded and kept
    for the postmortem.
    """
    firing = [a.name for a in group.firing()]
    log.info(
        "alert group received: status=%s firing=%s labels=%s",
        group.status, firing, group.commonLabels,
    )
    incident = {
        "receivedAt": datetime.now(UTC).isoformat(),
        "status": group.status,
        "firing": firing,
        "analyzed": bool(firing),
    }

    if firing:
        incident["context"] = build_context(group)

    RECENT.append(incident)


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/alert")
def receive_alert(group: AlertGroup, background: BackgroundTasks):
    # Alertmanager waits only a few seconds for an answer, so answer first and
    # do the slow work afterwards.
    background.add_task(handle_group, group)
    return {"accepted": len(group.alerts), "firing": len(group.firing())}


@app.get("/incidents")
def incidents():
    return list(RECENT)
