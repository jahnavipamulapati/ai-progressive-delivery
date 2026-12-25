import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from incident_agent import main

client = TestClient(main.app)

SAMPLE = Path(__file__).resolve().parents[2] / "docs" / "sample-alertmanager-payload.json"


@pytest.fixture
def payload():
    # A real payload captured from Alertmanager, not one written by hand.
    return json.loads(SAMPLE.read_text())


@pytest.fixture(autouse=True)
def clear_recent(monkeypatch):
    main.RECENT.clear()
    # Keep webhook tests isolated from external evidence sources.
    monkeypatch.setattr(
        main,
        "build_context",
        lambda group: {"test_context": True},
    )


def test_health_ok():
    assert client.get("/health").json() == {"status": "ok"}


def test_real_alertmanager_payload_is_accepted(payload):
    r = client.post("/alert", json=payload)
    assert r.status_code == 200
    assert r.json() == {"accepted": 1, "firing": 1}


def test_firing_alert_is_recorded_for_analysis(payload):
    client.post("/alert", json=payload)
    incidents = client.get("/incidents").json()
    assert len(incidents) == 1
    assert incidents[0]["firing"] == ["SyntheticTest"]
    assert incidents[0]["analyzed"] is True
    assert incidents[0]["context"] == {"test_context": True}


def test_resolved_notice_is_recorded_but_not_analyzed(payload):
    payload["status"] = "resolved"
    for alert in payload["alerts"]:
        alert["status"] = "resolved"
    r = client.post("/alert", json=payload)
    assert r.json() == {"accepted": 1, "firing": 0}
    assert client.get("/incidents").json()[0]["analyzed"] is False


def test_unknown_fields_are_ignored(payload):
    payload["field_added_in_a_future_alertmanager"] = {"x": 1}
    payload["alerts"][0]["another_new_field"] = "y"
    assert client.post("/alert", json=payload).status_code == 200


def test_garbage_is_rejected():
    r = client.post("/alert", content="not json", headers={"content-type": "application/json"})
    assert r.status_code == 422


def test_missing_alerts_is_rejected(payload):
    del payload["alerts"]
    assert client.post("/alert", json=payload).status_code == 422


def test_firing_alert_with_successful_diagnosis(payload, monkeypatch):
    from types import SimpleNamespace

    from incident_agent.models import AlertGroup

    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    diagnosis_data = {
        "summary": "A test incident",
        "severity": "low",
        "likely_cause": "Synthetic test condition",
        "evidence": [],
        "confidence": 0.8,
        "recommended_actions": ["Review the application logs"],
        "missing_information": [],
        "requires_human_approval": True,
    }

    class FakeGemini:
        closed = False

        def diagnose(self, context):
            assert context == {"test_context": True}
            return SimpleNamespace(
                model_dump=lambda mode: diagnosis_data
            )

        def close(self):
            self.closed = True

    fake = FakeGemini()
    monkeypatch.setattr(main, "GeminiClient", lambda: fake)

    main.handle_group(AlertGroup.model_validate(payload))

    incident = main.RECENT[-1]
    assert incident["ai_status"] == "completed"
    assert incident["diagnosis"] == diagnosis_data
    assert incident["context"] == {"test_context": True}
    assert fake.closed is True


def test_firing_alert_without_api_key_skips_gemini(payload, monkeypatch):
    from incident_agent.models import AlertGroup

    monkeypatch.delenv("GEMINI_API_KEY", raising=False)

    def unexpected_client():
        pytest.fail("Gemini must not be initialized without an API key")

    monkeypatch.setattr(main, "GeminiClient", unexpected_client)

    main.handle_group(AlertGroup.model_validate(payload))

    incident = main.RECENT[-1]
    assert incident["ai_status"] == "not_configured"
    assert incident["context"] == {"test_context": True}
    assert "diagnosis" not in incident


def test_gemini_failure_preserves_incident_context(payload, monkeypatch):
    from incident_agent.gemini import GeminiError
    from incident_agent.models import AlertGroup

    monkeypatch.setenv("GEMINI_API_KEY", "test-key")

    class FailingGemini:
        closed = False

        def diagnose(self, context):
            raise GeminiError("Simulated API failure")

        def close(self):
            self.closed = True

    fake = FailingGemini()
    monkeypatch.setattr(main, "GeminiClient", lambda: fake)

    main.handle_group(AlertGroup.model_validate(payload))

    incident = main.RECENT[-1]
    assert incident["ai_status"] == "failed"
    assert incident["ai_error"] == "GeminiError"
    assert incident["context"] == {"test_context": True}
    assert "diagnosis" not in incident
    assert fake.closed is True
    assert "ai_http_status" not in incident  # no HTTP status was involved


def test_gemini_http_status_is_recorded_on_the_incident(payload, monkeypatch):
    from incident_agent.gemini import GeminiError
    from incident_agent.models import AlertGroup

    monkeypatch.setenv("GEMINI_API_KEY", "test-key")

    class OverloadedGemini:
        def diagnose(self, context):
            raise GeminiError("overloaded", status_code=503)

        def close(self):
            pass

    monkeypatch.setattr(main, "GeminiClient", lambda: OverloadedGemini())

    main.handle_group(AlertGroup.model_validate(payload))

    incident = main.RECENT[-1]
    assert incident["ai_status"] == "failed"
    assert incident["ai_http_status"] == 503


def test_resolved_alert_does_not_invoke_gemini(payload, monkeypatch):
    from incident_agent.models import AlertGroup

    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    payload["status"] = "resolved"

    for alert in payload["alerts"]:
        alert["status"] = "resolved"

    def unexpected_client():
        pytest.fail("Resolved alerts must not invoke Gemini")

    monkeypatch.setattr(main, "GeminiClient", unexpected_client)

    main.handle_group(AlertGroup.model_validate(payload))

    incident = main.RECENT[-1]
    assert incident["analyzed"] is False
    assert "ai_status" not in incident
    assert "context" not in incident


def test_unexpected_gemini_error_does_not_lose_incident(payload, monkeypatch):
    from incident_agent.models import AlertGroup

    monkeypatch.setenv("GEMINI_API_KEY", "test-key")

    class UnexpectedGemini:
        closed = False

        def diagnose(self, context):
            raise RuntimeError("Unexpected internal failure")

        def close(self):
            self.closed = True

    fake = UnexpectedGemini()
    monkeypatch.setattr(main, "GeminiClient", lambda: fake)

    main.handle_group(AlertGroup.model_validate(payload))

    incident = main.RECENT[-1]
    assert incident["ai_status"] == "failed"
    assert incident["ai_error"] == "RuntimeError"
    assert incident["context"] == {"test_context": True}
    assert fake.closed is True


def test_gemini_cleanup_failure_does_not_lose_diagnosis(payload, monkeypatch):
    from types import SimpleNamespace

    from incident_agent.models import AlertGroup

    monkeypatch.setenv("GEMINI_API_KEY", "test-key")

    diagnosis_data = {
        "summary": "A test incident",
        "severity": "low",
        "likely_cause": "Synthetic test condition",
        "evidence": [],
        "confidence": 0.8,
        "recommended_actions": ["Review application logs"],
        "missing_information": [],
        "requires_human_approval": True,
    }

    class CleanupFailingGemini:
        def diagnose(self, context):
            return SimpleNamespace(
                model_dump=lambda mode: diagnosis_data
            )

        def close(self):
            raise RuntimeError("Simulated cleanup failure")

    monkeypatch.setattr(
        main,
        "GeminiClient",
        CleanupFailingGemini,
    )

    main.handle_group(AlertGroup.model_validate(payload))

    incident = main.RECENT[-1]
    assert incident["ai_status"] == "completed"
    assert incident["diagnosis"] == diagnosis_data
    assert incident["context"] == {"test_context": True}


def test_context_collection_failure_does_not_lose_incident(payload, monkeypatch):
    from incident_agent.models import AlertGroup

    monkeypatch.setattr(
        main,
        "build_context",
        lambda group: (_ for _ in ()).throw(RuntimeError("collector failure")),
    )
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")

    def unexpected_gemini_creation():
        raise AssertionError("Gemini must not run without collected context")

    monkeypatch.setattr(main, "GeminiClient", unexpected_gemini_creation)

    main.handle_group(AlertGroup.model_validate(payload))

    incident = main.RECENT[-1]
    assert incident["firing"] == ["SyntheticTest"]
    assert incident["context_status"] == "failed"
    assert incident["context_error"] == "RuntimeError"
    assert "context" not in incident
    assert "diagnosis" not in incident


def create_test_diagnosis(monkeypatch, payload, include_remediation=True):
    from types import SimpleNamespace

    from incident_agent.models import AlertGroup

    monkeypatch.setenv("GEMINI_API_KEY", "test-key")

    diagnosis = {
        "summary": "Synthetic incident",
        "severity": "low",
        "likely_cause": "Test condition",
        "evidence": [],
        "confidence": 0.8,
        "recommended_actions": ["Review logs"],
        "missing_information": [],
        "requires_human_approval": True,
        "proposed_remediation": (
            {
                "action": "rollback",
                "namespace": "sample-app",
                "rollout_name": "sample-app",
                "requires_human_approval": True,
            }
            if include_remediation
            else None
        ),
    }

    class FakeGemini:
        def diagnose(self, context):
            return SimpleNamespace(model_dump=lambda mode: diagnosis)

        def close(self):
            pass

    monkeypatch.setattr(main, "GeminiClient", FakeGemini)
    main.handle_group(AlertGroup.model_validate(payload))
    return main.RECENT[-1]


def test_approved_incident_records_decision(payload, monkeypatch):
    incident = create_test_diagnosis(monkeypatch, payload)

    response = client.post(
        f"/incidents/{incident['incident_id']}/decision",
        json={"decision": "approve", "actor": "test-operator"},
    )

    assert response.status_code == 200
    assert response.json()["approval_status"] == "approved"
    assert response.json()["approval_decision"]["actor"] == "test-operator"
    assert incident["approval_decision"]["decided_at"]


def test_rejected_incident_records_decision(payload, monkeypatch):
    incident = create_test_diagnosis(monkeypatch, payload)

    response = client.post(
        f"/incidents/{incident['incident_id']}/decision",
        json={"decision": "reject", "actor": "test-operator"},
    )

    assert response.status_code == 200
    assert response.json()["approval_status"] == "rejected"





def test_incident_without_remediation_does_not_require_approval(
    payload, monkeypatch
):
    incident = create_test_diagnosis(
        monkeypatch, payload, include_remediation=False
    )

    assert incident["diagnosis"]["proposed_remediation"] is None
    assert incident["approval_status"] == "not_required"

    response = client.post(
        f"/incidents/{incident['incident_id']}/decision",
        json={"decision": "approve", "actor": "test-operator"},
    )

    assert response.status_code == 409



def test_approval_cannot_override_stored_remediation(payload, monkeypatch):
    incident = create_test_diagnosis(monkeypatch, payload)
    stored_proposal = incident["diagnosis"]["proposed_remediation"].copy()

    response = client.post(
        f"/incidents/{incident['incident_id']}/decision",
        json={
            "decision": "approve",
            "actor": "test-operator",
            "action": "delete",
            "namespace": "default",
            "rollout_name": "another-app",
        },
    )

    assert response.status_code == 422
    assert incident["approval_status"] == "pending"
    assert incident["diagnosis"]["proposed_remediation"] == stored_proposal
    assert "approval_decision" not in incident

def test_duplicate_decision_returns_409(payload, monkeypatch):
    incident = create_test_diagnosis(monkeypatch, payload)
    url = f"/incidents/{incident['incident_id']}/decision"
    decision = {"decision": "approve", "actor": "test-operator"}

    assert client.post(url, json=decision).status_code == 200
    assert client.post(url, json=decision).status_code == 409


def test_unknown_incident_returns_404():
    response = client.post(
        "/incidents/nonexistent/decision",
        json={"decision": "approve", "actor": "test-operator"},
    )
    assert response.status_code == 404


def test_incident_without_diagnosis_cannot_be_approved(payload, monkeypatch):
    from incident_agent.models import AlertGroup

    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    main.handle_group(AlertGroup.model_validate(payload))
    incident = main.RECENT[-1]

    assert "approval_status" not in incident

    response = client.post(
        f"/incidents/{incident['incident_id']}/decision",
        json={"decision": "approve", "actor": "test-operator"},
    )
    assert response.status_code == 409


def test_invalid_decision_returns_422(payload, monkeypatch):
    incident = create_test_diagnosis(monkeypatch, payload)

    response = client.post(
        f"/incidents/{incident['incident_id']}/decision",
        json={"decision": "maybe", "actor": "test-operator"},
    )
    assert response.status_code == 422
