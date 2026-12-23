"""Mock-only tests for GitHub rollback pull requests."""

import base64
import hashlib
import uuid

import httpx
import pytest

from incident_agent.github_pr import GitHubPR, GitHubPRError

REPOSITORY = "jahnavipamulapati/ai-progressive-delivery"
TARGET_FILE = "helm/app/values.yaml"
HEAD = "a" * 40
LKG_COMMIT = "b" * 40
CURRENT_CONTENT = b"app:\n  version: 1.0.4\n"
LKG_CONTENT = b"app:\n  version: 1.0.3\n"


def make_test_client(
    *,
    main_shas=None,
    target_content=LKG_CONTENT,
    branch_exists=False,
):
    calls = []
    main_shas = list(main_shas or [HEAD, HEAD, HEAD])
    main_ref_count = 0

    def handler(request):
        nonlocal main_ref_count
        calls.append((request.method, request.url.path))

        path = request.url.path

        if path.endswith("/git/ref/heads/main"):
            sha = main_shas[min(main_ref_count, len(main_shas) - 1)]
            main_ref_count += 1
            return httpx.Response(
                200,
                json={"object": {"sha": sha}},
            )

        if path.endswith(f"/contents/{TARGET_FILE}") and request.method == "PUT":
            return httpx.Response(200, json={"content": {"sha": "e" * 40}})

        if path.endswith(f"/contents/{TARGET_FILE}") and request.method == "GET":
            ref = request.url.params.get("ref")
            content = target_content if ref == LKG_COMMIT else CURRENT_CONTENT
            return httpx.Response(
                200,
                json={
                    "content": base64.b64encode(content).decode(),
                    "sha": "c" * 40 if ref != LKG_COMMIT else "d" * 40,
                },
            )

        if (
            "/git/ref/heads/incident-rollback-" in path
            and request.method == "GET"
        ):
            return httpx.Response(
                200 if branch_exists else 404,
                json={"ref": "existing"} if branch_exists else {},
            )

        if path.endswith("/git/refs") and request.method == "POST":
            return httpx.Response(201, json={"ref": "created"})

        if path.endswith("/pulls") and request.method == "POST":
            return httpx.Response(
                201,
                json={
                    "number": 42,
                    "html_url": "https://github.com/example/repo/pull/42",
                },
            )

        return httpx.Response(404, json={"message": "Unexpected request"})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    return client, calls


def make_inputs():
    incident_id = str(uuid.uuid4())
    checksum = hashlib.sha256(LKG_CONTENT).hexdigest()

    plan = {
        "status": "dry_run",
        "action": "rollback",
        "repository": REPOSITORY,
        "target_file": TARGET_FILE,
        "restore_from_commit": LKG_COMMIT,
        "expected_current_head": HEAD,
        "target_values_sha256": checksum,
        "namespace": "sample-app",
        "rollout_name": "sample-app",
    }
    lkg = {
        "schema_version": 1,
        "repository": REPOSITORY,
        "target_file": TARGET_FILE,
        "last_known_good_commit": LKG_COMMIT,
        "values_sha256": checksum,
        "release": {
            "namespace": "sample-app",
            "rollout": "sample-app",
        },
        "verification": {"status": "manually_verified"},
    }
    return plan, lkg, incident_id


def test_creates_pull_request_without_modifying_cluster():
    client, calls = make_test_client()
    plan, lkg, incident_id = make_inputs()

    result = GitHubPR(token="test-token", client=client).create_rollback_pr(
        plan, lkg, incident_id
    )

    assert result["status"] == "pull_request_created"
    assert result["number"] == 42
    assert result["cluster_modified"] is False
    assert result["human_review_required"] is True
    assert any(method == "POST" and path.endswith("/pulls") for method, path in calls)
    assert any(method == "PUT" for method, _ in calls)


def test_rejects_stale_main_branch():
    client, _ = make_test_client(main_shas=["f" * 40])
    plan, lkg, incident_id = make_inputs()

    with pytest.raises(GitHubPRError, match="changed"):
        GitHubPR(token="test-token", client=client).create_rollback_pr(
            plan, lkg, incident_id
        )


def test_rejects_lkg_checksum_mismatch():
    client, _ = make_test_client(target_content=b"unexpected content")
    plan, lkg, incident_id = make_inputs()

    with pytest.raises(GitHubPRError, match="checksum"):
        GitHubPR(token="test-token", client=client).create_rollback_pr(
            plan, lkg, incident_id
        )


def test_rejects_existing_rollback_branch():
    client, _ = make_test_client(branch_exists=True)
    plan, lkg, incident_id = make_inputs()

    with pytest.raises(GitHubPRError, match="already exists"):
        GitHubPR(token="test-token", client=client).create_rollback_pr(
            plan, lkg, incident_id
        )


def test_rejects_invalid_incident_id():
    client, _ = make_test_client()
    plan, lkg, _ = make_inputs()

    with pytest.raises(GitHubPRError, match="UUID"):
        GitHubPR(token="test-token", client=client).create_rollback_pr(
            plan, lkg, "invalid-id"
        )


def test_rejects_unallowlisted_target_file():
    client, _ = make_test_client()
    plan, lkg, incident_id = make_inputs()
    plan["target_file"] = "some/other/file.yaml"

    with pytest.raises(GitHubPRError, match="allowlisted"):
        GitHubPR(token="test-token", client=client).create_rollback_pr(
            plan, lkg, incident_id
        )


def test_rejects_plan_checksum_different_from_lkg_record():
    client, _ = make_test_client()
    plan, lkg, incident_id = make_inputs()
    plan["target_values_sha256"] = "0" * 64

    with pytest.raises(GitHubPRError, match="does not match"):
        GitHubPR(token="test-token", client=client).create_rollback_pr(
            plan, lkg, incident_id
        )



def test_rejects_plan_commit_different_from_lkg():
    client, _ = make_test_client()
    plan, lkg, incident_id = make_inputs()
    plan["restore_from_commit"] = "f" * 40

    with pytest.raises(GitHubPRError, match="commit"):
        GitHubPR(token="test-token", client=client).create_rollback_pr(
            plan, lkg, incident_id
        )


def test_rejects_unverified_lkg():
    client, _ = make_test_client()
    plan, lkg, incident_id = make_inputs()
    lkg["verification"]["status"] = "unverified"

    with pytest.raises(GitHubPRError, match="not been verified"):
        GitHubPR(token="test-token", client=client).create_rollback_pr(
            plan, lkg, incident_id
        )


def test_rejects_wrong_lkg_release_identity():
    client, _ = make_test_client()
    plan, lkg, incident_id = make_inputs()
    lkg["release"]["namespace"] = "default"

    with pytest.raises(GitHubPRError, match="identity"):
        GitHubPR(token="test-token", client=client).create_rollback_pr(
            plan, lkg, incident_id
        )


def test_rejects_main_change_during_preparation():
    client, calls = make_test_client(
        main_shas=[HEAD, HEAD, "f" * 40]
    )
    plan, lkg, incident_id = make_inputs()

    with pytest.raises(GitHubPRError, match="during preparation"):
        GitHubPR(token="test-token", client=client).create_rollback_pr(
            plan, lkg, incident_id
        )

    assert not any(
        method == "POST" and path.endswith("/pulls")
        for method, path in calls
    )



def test_rejects_malformed_base64_file_content():
    def handler(request):
        return httpx.Response(
            200,
            json={
                "content": "%%%",
                "sha": "c" * 40,
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    github = GitHubPR(token="test-token", client=client)

    with pytest.raises(GitHubPRError, match="file content is invalid"):
        github._contents(LKG_COMMIT)

    github.close()
