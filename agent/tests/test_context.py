import json
from datetime import UTC, datetime
from pathlib import Path

from incident_agent.context import build_context
from incident_agent.models import AlertGroup

SAMPLE = (
    Path(__file__).resolve().parents[2]
    / "docs"
    / "sample-alertmanager-payload.json"
)


class FakeCollector:
    def __init__(self, result=None, error=None):
        self.result = result or {"source": "fake", "errors": []}
        self.error = error
        self.calls = 0

    def collect(self, **kwargs):
        self.calls += 1
        if self.error:
            raise self.error
        return self.result


def alert_group():
    return AlertGroup.model_validate_json(SAMPLE.read_text())


def test_build_context_collects_all_injected_sources():
    collectors = {
        name: FakeCollector({"source": name, "errors": []})
        for name in ("prometheus", "loki", "cluster", "github")
    }
    now = datetime(2026, 12, 22, tzinfo=UTC)

    report = build_context(
        alert_group(),
        now,
        prometheus=collectors["prometheus"],
        loki=collectors["loki"],
        cluster=collectors["cluster"],
        github=collectors["github"],
    )

    assert set(report["evidence"]) == {
        "prometheus", "loki", "kubernetes", "github"
    }
    assert report["collected_at"] == now.isoformat()
    assert report["incident"]["firing"] == ["SyntheticTest"]
    assert report["collection_errors"] == []
    assert all(item.calls == 1 for item in collectors.values())


def test_one_collector_failure_does_not_stop_others():
    collectors = {
        "prometheus": FakeCollector({"source": "prometheus", "errors": []}),
        "loki": FakeCollector(error=RuntimeError("Loki unavailable")),
        "cluster": FakeCollector({"source": "cluster", "errors": []}),
        "github": FakeCollector({"source": "github", "errors": []}),
    }

    report = build_context(
        alert_group(),
        prometheus=collectors["prometheus"],
        loki=collectors["loki"],
        cluster=collectors["cluster"],
        github=collectors["github"],
    )

    assert report["evidence"]["prometheus"]["source"] == "prometheus"
    assert report["evidence"]["loki"]["available"] is False
    assert report["evidence"]["kubernetes"]["source"] == "cluster"
    assert report["evidence"]["github"]["source"] == "github"
    assert report["collection_errors"][0]["source"] == "loki"
    assert all(item.calls == 1 for item in collectors.values())


def test_collector_report_errors_are_aggregated():
    fake = FakeCollector({
        "source": "prometheus",
        "errors": ["query failed"],
    })

    report = build_context(
        alert_group(),
        prometheus=fake,
        loki=FakeCollector(),
        cluster=FakeCollector(),
        github=FakeCollector(),
    )

    assert {
        "source": "prometheus",
        "error": "query failed",
    } in report["collection_errors"]


def test_secrets_are_scrubbed_from_entire_report():
    fake = FakeCollector({
        "source": "prometheus",
        "details": {
            "message": "password=hunter2 token=ghp_abcdefghijklmnopqrstuvwxyz123456",
        },
        "errors": [],
    })

    report = build_context(
        alert_group(),
        prometheus=fake,
        loki=FakeCollector(),
        cluster=FakeCollector(),
        github=FakeCollector(),
    )

    serialized = json.dumps(report)
    assert "hunter2" not in serialized
    assert "ghp_abcdefghijklmnopqrstuvwxyz123456" not in serialized
    assert "[REDACTED]" in serialized
