import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from incident_agent import main
from incident_agent.models import AlertGroup
from incident_agent.store import IncidentStore

HERE = Path(__file__).parent
SAMPLE = HERE.parents[1] / "docs" / "sample-alertmanager-payload.json"
FIXTURE = HERE / "fixtures" / "bad-release-incident.json"


@pytest.fixture
def stored(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "STORE", IncidentStore(tmp_path))
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setattr(main, "build_context", lambda group: {"test_context": True})
    main.RECENT.clear()
    yield main.STORE
    main.RECENT.clear()


@pytest.fixture
def client(stored):
    return TestClient(main.app)


def pending_incident() -> dict:
    incident = json.loads(FIXTURE.read_text())
    incident["approval_status"] = "pending"
    return incident


def test_a_handled_alert_is_saved_and_audited(stored):
    main.handle_group(AlertGroup.model_validate(json.loads(SAMPLE.read_text())))
    saved = stored.load_all()
    assert len(saved) == 1 and saved[0]["incident_id"] == main.RECENT[-1]["incident_id"]
    events = [e["event"] for e in stored.read_audit()]
    assert events[:2] == ["alert_received", "context_completed"]


def test_incidents_survive_a_restart(stored):
    incident = pending_incident()
    stored.save(incident)
    main.RECENT.clear()  # what a new process starts with
    main.restore_incidents()
    assert [i["incident_id"] for i in main.RECENT] == [incident["incident_id"]]


def test_a_decision_is_saved_and_audited_with_who_made_it(client, stored):
    incident = pending_incident()
    main.RECENT.append(incident)
    r = client.post(f"/incidents/{incident['incident_id']}/decision", json={"decision": "approve", "actor": "jahnavi"})
    assert r.status_code == 200
    assert stored.load_all()[0]["approval_status"] == "approved"
    entry = next(e for e in stored.read_audit() if e["event"] == "approval_decision")
    assert entry["actor"] == "jahnavi" and entry["decision"] == "approve"


def test_a_refused_second_decision_is_audited(client, stored):
    incident = pending_incident()
    main.RECENT.append(incident)
    url = f"/incidents/{incident['incident_id']}/decision"
    client.post(url, json={"decision": "approve", "actor": "a"})
    assert client.post(url, json={"decision": "reject", "actor": "b"}).status_code == 409
    refused = [e for e in stored.read_audit() if e["event"] == "approval_refused"]
    assert refused and refused[0]["actor"] == "b" and refused[0]["attempted"] == "reject"


def test_the_summary_list_is_light_and_newest_first(client):
    first, second = pending_incident(), pending_incident()
    second["incident_id"], second["receivedAt"] = "second", "2026-12-26T00:00:00+00:00"
    main.RECENT.extend([first, second])
    body = client.get("/incidents/summary").json()
    assert body[0]["incident_id"] == "second"
    assert "context" not in body[0] and "diagnosis" not in body[0]
    assert body[0]["severity"] == "high" and body[0]["proposed_action"] == "rollback"


def test_one_incident_can_be_fetched_and_a_missing_one_is_404(client):
    incident = pending_incident()
    main.RECENT.append(incident)
    assert client.get(f"/incidents/{incident['incident_id']}").json()["incident_id"] == incident["incident_id"]
    assert client.get("/incidents/nope").status_code == 404
    assert client.get("/incidents/nope/postmortem").status_code == 404


def test_the_postmortem_is_available_as_json_and_markdown(client):
    incident = pending_incident()
    main.RECENT.append(incident)
    base = f"/incidents/{incident['incident_id']}/postmortem"
    assert client.get(base).json()["verified"]["change"]["commit"] == "124c4afe4615"
    md = client.get(base, params={"format": "markdown"})
    assert md.headers["content-type"].startswith("text/markdown")
    assert "AI diagnosis (model output, not verified)" in md.text
    assert client.get(base, params={"format": "html"}).status_code == 422


def test_the_audit_endpoint_returns_the_tail(client, stored):
    for n in range(5):
        stored.audit("event", str(n))
    assert [e["incident_id"] for e in client.get("/audit", params={"limit": 2}).json()] == ["3", "4"]
    assert client.get("/audit", params={"limit": 0}).status_code == 422


def alert_payload(status: str) -> AlertGroup:
    data = json.loads(SAMPLE.read_text())
    data["status"] = status
    for alert in data["alerts"]:
        alert["status"] = status
    return AlertGroup.model_validate(data)


def test_a_resolved_notice_marks_the_firing_incident_resolved(stored):
    main.handle_group(alert_payload("firing"))
    assert len(main.RECENT) == 1 and main.RECENT[-1]["status"] == "firing"
    main.handle_group(alert_payload("resolved"))
    assert len(main.RECENT) == 1
    incident = main.RECENT[-1]
    assert incident["status"] == "resolved" and incident["resolvedAt"]
    assert stored.load_all()[0]["status"] == "resolved"
    assert [e["event"] for e in stored.read_audit()][-1] == "alert_resolved"
    assert main.summarise(incident)["resolvedAt"] == incident["resolvedAt"]


def test_a_resolved_notice_with_no_open_incident_is_still_recorded(stored):
    main.handle_group(alert_payload("resolved"))
    assert len(main.RECENT) == 1
    assert main.RECENT[-1]["status"] == "resolved" and not main.RECENT[-1].get("resolvedAt")


def test_an_older_record_without_a_group_key_is_matched_by_alert_name(stored):
    main.handle_group(alert_payload("firing"))
    main.RECENT[-1].pop("group_key")
    main.handle_group(alert_payload("resolved"))
    assert len(main.RECENT) == 1 and main.RECENT[-1]["status"] == "resolved"


def test_a_resolved_notice_for_a_different_alert_leaves_the_incident_open(stored):
    main.handle_group(alert_payload("firing"))
    other = alert_payload("resolved")
    other.groupKey = "something-else"
    other.alerts[0].labels["alertname"] = "SomethingElse"
    main.handle_group(other)
    assert main.RECENT[0]["status"] == "firing" and len(main.RECENT) == 2
