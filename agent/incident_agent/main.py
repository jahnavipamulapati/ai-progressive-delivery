"""Incident agent: receives Alertmanager webhooks and investigates firing alerts."""

import logging
import os
from collections import deque
from datetime import UTC, datetime

from fastapi import BackgroundTasks, FastAPI

from incident_agent.context import build_context
from incident_agent.gemini import GeminiClient
from incident_agent.models import AlertGroup

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s level=%(levelname)s msg=%(message)s",
)
log = logging.getLogger("incident-agent")

app = FastAPI(title="incident-agent")

RECENT: deque = deque(maxlen=50)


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

                    incident["diagnosis"] = diagnosis.model_dump(mode="json")
                    incident["ai_status"] = "completed"

                except Exception as exc:  # noqa: BLE001 - isolate AI failures
                    # AI failures must never prevent incident evidence from being recorded.
                    incident["ai_status"] = "failed"
                    incident["ai_error"] = type(exc).__name__
                    log.warning(
                        "AI diagnosis failed: %s",
                        type(exc).__name__,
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


@app.get("/incidents")
def incidents():
    return list(RECENT)
