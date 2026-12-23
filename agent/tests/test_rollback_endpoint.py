import hashlib
import json
import uuid

from fastapi.testclient import TestClient

from incident_agent import main

client = TestClient(main.app)

LKG_CONTENT = b"app:\n  version: 1.0.3\n"
CURRENT_CONTENT = b"app:\n  version: 1.0.4\n"
HEAD = "a" * 40
LKG_COMMIT = "b" * 40


def make_incident():
    incident_id = str(uuid.uuid4())
    return {
        "incident_id": incident_id,
        "approval_status": "approved",
        "approval_decision": {
            "decision": "approve",
            "actor": "test-operator",
        },
        "diagnosis": {
            "proposed_remediation": {
                "action": "rollback",
                "namespace": "sample-app",
                "rollout_name": "sample-app",
                "requires_human_approval": True,
            }
        },
        "context": {
            "evidence": {
                "github": {
                    "release_snapshot": {
                        "repository": "jahnavipamulapati/ai-progressive-delivery",
                        "branch": "main",
                        "values_file": "helm/app/values.yaml",
                        "head_sha": HEAD,
                        "values_sha256": hashlib.sha256(
                            CURRENT_CONTENT
                        ).hexdigest(),
                    }
                }
            }
        },
    }


def make_lkg():
    return {
        "schema_version": 1,
        "repository": "jahnavipamulapati/ai-progressive-delivery",
        "target_file": "helm/app/values.yaml",
        "last_known_good_commit": LKG_COMMIT,
        "values_sha256": hashlib.sha256(LKG_CONTENT).hexdigest(),
        "release": {
            "namespace": "sample-app",
            "rollout": "sample-app",
        },
        "verification": {"status": "manually_verified"},
    }


class FakeGitHubPR:
    created = False

    def __init__(self):
        pass

    def get_current_release_snapshot(self):
        return {
            "head_sha": HEAD,
            "values_sha256": hashlib.sha256(CURRENT_CONTENT).hexdigest(),
        }

    def create_rollback_pr(self, plan, lkg_record, incident_id):
        self.created = True
        assert plan["status"] == "dry_run"
        assert plan["cluster_modified"] is False
        assert lkg_record["last_known_good_commit"] == LKG_COMMIT
        return {
            "status": "pull_request_created",
            "number": 42,
            "url": "https://github.com/example/repo/pull/42",
            "branch": f"incident-rollback-{incident_id.replace('-', '')}",
            "base": "main",
            "cluster_modified": False,
            "human_review_required": True,
        }

    def close(self):
        pass


def setup_approved_incident(monkeypatch, tmp_path):
    main.RECENT.clear()
    main.REMEDIATION_LOCK = __import__("threading").Lock()

    incident = make_incident()
    main.RECENT.append(incident)

    lkg_path = tmp_path / "last-known-good.json"
    lkg_path.write_text(json.dumps(make_lkg()), encoding="utf-8")
    monkeypatch.setattr(main, "LKG_PATH", lkg_path)

    fake = FakeGitHubPR()
    monkeypatch.setattr(main, "GitHubPR", lambda: fake)
    return incident, fake


def test_approved_incident_creates_mocked_rollback_pr(monkeypatch, tmp_path):
    incident, fake = setup_approved_incident(monkeypatch, tmp_path)

    response = client.post(
        f"/incidents/{incident['incident_id']}/rollback-pr"
    )

    assert response.status_code == 200
    data = response.json()
    assert data["remediation_status"] == "pull_request_created"
    assert data["pull_request"]["number"] == 42
    assert data["human_review_required"] is True
    assert data["cluster_modified"] is False
    assert incident["remediation_status"] == "pull_request_created"
    assert fake.created is True


def test_unapproved_incident_cannot_create_pr(monkeypatch, tmp_path):
    incident, fake = setup_approved_incident(monkeypatch, tmp_path)
    incident["approval_status"] = "pending"

    response = client.post(
        f"/incidents/{incident['incident_id']}/rollback-pr"
    )

    assert response.status_code == 409
    assert fake.created is False


def test_missing_incident_snapshot_blocks_pr(monkeypatch, tmp_path):
    incident, fake = setup_approved_incident(monkeypatch, tmp_path)
    incident["context"] = {}

    response = client.post(
        f"/incidents/{incident['incident_id']}/rollback-pr"
    )

    assert response.status_code == 409
    assert fake.created is False
    assert incident["remediation_status"] == "failed"


def test_duplicate_rollback_pr_attempt_is_rejected(monkeypatch, tmp_path):
    incident, fake = setup_approved_incident(monkeypatch, tmp_path)
    url = f"/incidents/{incident['incident_id']}/rollback-pr"

    assert client.post(url).status_code == 200
    second = client.post(url)

    assert second.status_code == 409
    assert fake.created is True


def test_stale_current_head_blocks_pr(monkeypatch, tmp_path):
    incident, _fake = setup_approved_incident(monkeypatch, tmp_path)

    class StaleGitHubPR(FakeGitHubPR):
        def get_current_release_snapshot(self):
            return {
                "head_sha": "c" * 40,
                "values_sha256": hashlib.sha256(CURRENT_CONTENT).hexdigest(),
            }

    monkeypatch.setattr(main, "GitHubPR", StaleGitHubPR)

    response = client.post(
        f"/incidents/{incident['incident_id']}/rollback-pr"
    )

    assert response.status_code == 409
    assert incident["remediation_status"] == "failed"


def test_unknown_incident_returns_404():
    main.RECENT.clear()
    response = client.post(
        f"/incidents/{uuid.uuid4()}/rollback-pr"
    )
    assert response.status_code == 404



def test_unexpected_failure_marks_remediation_failed(monkeypatch, tmp_path):
    incident, _fake = setup_approved_incident(monkeypatch, tmp_path)

    class BrokenGitHubPR(FakeGitHubPR):
        def get_current_release_snapshot(self):
            raise RuntimeError("simulated unexpected failure")

    monkeypatch.setattr(main, "GitHubPR", BrokenGitHubPR)

    response = client.post(
        f"/incidents/{incident['incident_id']}/rollback-pr"
    )

    assert response.status_code == 500
    assert response.json()["detail"] == "Unexpected rollback preparation failure"
    assert incident["remediation_status"] == "failed"
