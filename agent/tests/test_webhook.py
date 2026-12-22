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
