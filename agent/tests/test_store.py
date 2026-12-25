import json
import os

from incident_agent import store as store_module
from incident_agent.store import IncidentStore


def incident(n: int, **extra) -> dict:
    return {"incident_id": f"00000000-0000-0000-0000-{n:012d}", "receivedAt": f"2026-12-25T10:00:{n:02d}+00:00", **extra}


def test_storage_is_off_without_a_directory():
    store = IncidentStore(None)
    store.save(incident(1))
    store.audit("alert_received", "x")
    assert not store.enabled
    assert store.load_all() == []
    assert store.read_audit() == []


def test_an_incident_round_trips_and_leaves_no_temporary_files(tmp_path):
    store = IncidentStore(tmp_path)
    store.save(incident(1, ai_status="completed"))
    assert store.load_all() == [incident(1, ai_status="completed")]
    assert [p.suffix for p in (tmp_path / "incidents").iterdir()] == [".json"]


def test_saving_again_replaces_the_old_version(tmp_path):
    store = IncidentStore(tmp_path)
    store.save(incident(1, approval_status="pending"))
    store.save(incident(1, approval_status="approved"))
    loaded = store.load_all()
    assert len(loaded) == 1 and loaded[0]["approval_status"] == "approved"


def test_only_the_newest_incidents_are_loaded_oldest_first(tmp_path):
    store = IncidentStore(tmp_path)
    for n in range(1, 6):
        store.save(incident(n))
        os.utime(tmp_path / "incidents" / f"{incident(n)['incident_id']}.json", (n, n))
    assert [i["incident_id"][-2:] for i in store.load_all(limit=3)] == ["03", "04", "05"]


def test_a_corrupt_file_is_skipped_not_fatal(tmp_path):
    store = IncidentStore(tmp_path)
    store.save(incident(1))
    (tmp_path / "incidents" / "broken.json").write_text("{not json")
    assert [i["incident_id"][-2:] for i in store.load_all()] == ["01"]


def test_an_unusable_incident_id_is_not_written(tmp_path):
    store = IncidentStore(tmp_path)
    store.save({"incident_id": "../escape"})
    store.save({"incident_id": ""})
    assert list((tmp_path / "incidents").iterdir()) == []
    assert not (tmp_path.parent / "escape.json").exists()


def test_old_files_are_pruned(tmp_path, monkeypatch):
    monkeypatch.setattr(store_module, "MAX_INCIDENT_FILES", 3)
    store = IncidentStore(tmp_path)
    for n in range(1, 6):
        store.save(incident(n))
        os.utime(tmp_path / "incidents" / f"{incident(n)['incident_id']}.json", (n, n))
    store._prune(tmp_path / "incidents")
    assert len(list((tmp_path / "incidents").glob("*.json"))) == 3


def test_audit_entries_are_appended_and_read_back_in_order(tmp_path):
    store = IncidentStore(tmp_path)
    store.audit("alert_received", "a", firing="X")
    store.audit("approval_decision", "a", decision="approve", actor="jahnavi")
    entries = store.read_audit()
    assert [e["event"] for e in entries] == ["alert_received", "approval_decision"]
    assert entries[1]["actor"] == "jahnavi" and entries[1]["time"]
    assert [e["event"] for e in store.read_audit(limit=1)] == ["approval_decision"]


def test_audit_values_are_flattened_and_truncated(tmp_path):
    store = IncidentStore(tmp_path)
    store.audit("x", "a", big="y" * 1000, nested={"secret": "should become text"})
    entry = store.read_audit()[0]
    assert len(entry["big"]) == store_module.MAX_AUDIT_VALUE_LENGTH
    assert isinstance(entry["nested"], str)


def test_bad_audit_lines_are_skipped(tmp_path):
    store = IncidentStore(tmp_path)
    store.audit("ok", "a")
    with open(tmp_path / "audit.jsonl", "a") as handle:
        handle.write("garbage\n")
    assert [e["event"] for e in store.read_audit()] == ["ok"]


def test_disk_failures_never_raise(tmp_path, monkeypatch):
    store = IncidentStore(tmp_path)

    def boom(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(os, "replace", boom)
    store.save(incident(1))
    monkeypatch.setattr("builtins.open", boom)
    store.audit("x", "a")


def test_a_directory_that_cannot_be_created_disables_storage(tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("not a directory")
    store = IncidentStore(blocker / "data")
    assert not store.enabled
    store.save(incident(1))
    assert json.dumps(store.load_all()) == "[]"
