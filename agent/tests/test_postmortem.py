import copy
import json
from pathlib import Path

import pytest

from incident_agent.postmortem import build_postmortem, render_markdown

FIXTURE = Path(__file__).parent / "fixtures" / "bad-release-incident.json"


def record() -> dict:
    return json.loads(FIXTURE.read_text())


def test_timeline_is_in_order_and_uses_only_the_current_revision():
    pm = build_postmortem(record())
    rows = pm["verified"]["timeline"]
    assert [r["time"] for r in rows] == sorted(r["time"] for r in rows)
    kinds = [r["event"] for r in rows]
    assert any("Commit 124c4afe4615" in e for e in kinds)
    assert any("Argo CD deployed" in e for e in kinds)
    assert any("aborted" in e for e in kinds)
    # earlier runs in the same 30 minute window aborted at 14:41:27 and 14:45:39: they must not be used
    abort = next(r for r in rows if "aborted" in r["event"])
    assert abort["time"] == "2026-12-25 14:49:44Z"


def test_durations_are_computed_from_timestamps():
    d = build_postmortem(record())["verified"]["durations_seconds"]
    assert d["commit_to_abort"] == pytest.approx(77, abs=1)
    assert d["abort_to_alert"] == pytest.approx(62, abs=1)
    assert d["alert_to_agent"] == pytest.approx(10, abs=1)


def test_a_missing_canary_start_event_falls_back_to_the_analysis_run_and_says_so():
    pm = build_postmortem(record())
    assert any(r["event"] == "Canary analysis started" and r["time"] == "2026-12-25 14:48:44Z" for r in pm["verified"]["timeline"])
    assert any("analysis run's creation time" in n for n in pm["notes"])


def test_impact_comes_from_the_per_release_numbers():
    impact = build_postmortem(record())["verified"]["impact"]
    assert impact["canary_error_ratio"] == 1.0
    assert impact["stable_error_ratio"] == 0.0
    assert 0.05 < impact["canary_traffic_share"] < 0.10
    assert impact["canary_failed_measurements"] == 2


def test_the_change_is_taken_from_git_and_the_pod_spec_not_from_the_model():
    change = build_postmortem(record())["verified"]["change"]
    assert change["commit"] == "124c4afe4615"
    assert "ERROR_RATE: 0 -> 1" in change["pod_spec_changes"]
    assert '+ faults.errorRate: "1"' in change["git_diff"]


def test_ai_output_is_kept_separate_and_cross_checked():
    pm = build_postmortem(record())
    assert pm["ai"]["names_the_verified_change"] is True
    text = render_markdown(pm)
    assert text.index("Verified facts") < text.index("AI diagnosis (model output, not verified)")
    assert "no model was called to write this page" in text


def test_a_diagnosis_that_misses_the_real_change_is_marked_as_disagreeing():
    data = record()
    data["diagnosis"]["summary"] = "Disk pressure on the node."
    data["diagnosis"]["likely_cause"] = "The node ran out of disk space."
    assert build_postmortem(data)["ai"]["names_the_verified_change"] is False


def test_old_log_counts_are_flagged_instead_of_quoted_as_impact():
    notes = build_postmortem(record())["notes"]
    assert any("started before this release" in n for n in notes)


def test_an_empty_incident_still_renders_without_inventing_anything():
    pm = build_postmortem({"incident_id": "x", "firing": ["Something"]})
    text = render_markdown(pm)
    assert "No evidence was collected" in " ".join(pm["notes"])
    assert "n/a" in text
    assert pm["ai"]["summary"] is None


def test_collector_errors_are_reported():
    data = copy.deepcopy(record())
    data["context"]["evidence"]["loki"]["errors"] = ["ConnectError: loki is down"]
    assert any("loki collector reported" in n for n in build_postmortem(data)["notes"])
