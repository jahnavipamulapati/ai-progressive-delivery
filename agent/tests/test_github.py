from incident_agent.collectors.github import summarize_patch


def test_image_tag_changes_include_full_yaml_path():
    patch = """@@ -1,3 +1,3 @@
 image:
-  tag: oldtag
+  tag: newtag
"""
    result = summarize_patch(patch)

    assert "- image.tag: oldtag" in result["changes"]
    assert "+ image.tag: newtag" in result["changes"]


def test_nested_fault_changes_are_included():
    patch = """@@ -1,3 +1,3 @@
 faults:
-  errorRate: "0"
+  errorRate: "0.5"
"""
    result = summarize_patch(patch)

    assert '- faults.errorRate: "0"' in result["changes"]
    assert '+ faults.errorRate: "0.5"' in result["changes"]


def test_unknown_secret_fields_are_excluded():
    patch = """@@ -1,3 +1,4 @@
 app:
   version: "1.0.3"
+  dbPassword: hunter2
+apiSecret: abc123
"""
    result = summarize_patch(patch)

    assert not any("hunter2" in line for line in result["changes"])
    assert not any("dbPassword" in line for line in result["changes"])
    assert not any("apiSecret" in line for line in result["changes"])


def test_secret_in_allowlisted_value_is_scrubbed():
    patch = """@@ -1,2 +1,2 @@
 image:
-  tag: oldtag
+  tag: password=hunter2
"""
    result = summarize_patch(patch)

    assert any("[REDACTED]" in line for line in result["changes"])
    assert not any("hunter2" in line for line in result["changes"])


def test_unknown_path_without_parent_context_is_excluded():
    patch = """@@ -20,1 +20,2 @@
+  dbPassword: hunter2
"""
    result = summarize_patch(patch)

    assert result["changes"] == []


def test_missing_patch_is_unavailable():
    assert summarize_patch(None) == {"available": False, "changes": []}
    assert summarize_patch("") == {"available": False, "changes": []}


def test_large_patch_is_bounded():
    patch = "x" * 5000
    result = summarize_patch(patch)

    assert result["available"] is True
    assert result["changes"] == []
    assert result["truncated"] is True


import httpx

from incident_agent.collectors.github import GitHub

SHA = "a" * 40


def make_github(handler, token=None):
    client = httpx.Client(transport=httpx.MockTransport(handler))
    return GitHub(
        repository="owner/repo",
        base_url="https://github.test",
        token=token,
        client=client,
    )


def test_collects_commit_and_target_file_changes():
    def handler(request):
        if request.url.path.endswith("/commits"):
            assert request.url.params["path"] == "helm/app/values.yaml"
            assert request.url.params["per_page"] == "5"
            return httpx.Response(200, json=[{"sha": SHA}])

        return httpx.Response(200, json={
            "commit": {
                "message": "Update application version\nMore details",
                "author": {"name": "Developer", "date": "2026-12-22T10:00:00Z"},
            },
            "files": [{
                "filename": "helm/app/values.yaml",
                "status": "modified",
                "additions": 1,
                "deletions": 1,
                "patch": "@@ -1,2 +1,2 @@\n app:\n-  version: old\n+  version: new",
            }],
        })

    result = make_github(handler).collect()

    assert len(result["commits"]) == 1
    commit = result["commits"][0]
    assert commit["sha"] == SHA
    assert commit["short_sha"] == SHA[:12]
    assert commit["message"] == "Update application version"
    assert commit["patch"]["changes"] == [
        "- app.version: old", "+ app.version: new"
    ]
    assert result["errors"] == []


def test_token_is_sent_only_as_authorization_header():
    def handler(request):
        assert request.headers["Authorization"] == "Bearer test-token"
        if request.url.path.endswith("/commits"):
            return httpx.Response(200, json=[])
        raise AssertionError("Unexpected request")

    result = make_github(handler, token="test-token").collect()
    assert result["commits"] == []


def test_commit_limit_is_clamped_to_five():
    def handler(request):
        assert request.url.params["per_page"] == "5"
        return httpx.Response(200, json=[])

    make_github(handler).collect(limit=100)


def test_api_failure_is_recorded_without_raising():
    def handler(request):
        return httpx.Response(503)

    result = make_github(handler).collect()

    assert result["commits"] == []
    assert any("HTTPStatusError" in error for error in result["errors"])


def test_malformed_commit_list_is_reported():
    def handler(request):
        return httpx.Response(200, json={"unexpected": "object"})

    result = make_github(handler).collect()

    assert result["commits"] == []
    assert "commit_list: InvalidStructure" in result["errors"]


def test_malformed_commit_items_are_skipped():
    def handler(request):
        return httpx.Response(200, json=[
            "not-a-dictionary",
            {"sha": "invalid"},
        ])

    result = make_github(handler).collect()

    assert result["commits"] == []
    assert "commit_item: InvalidStructure" in result["errors"]
    assert "commit_item: InvalidSHA" in result["errors"]


def test_malformed_commit_detail_is_reported():
    def handler(request):
        if request.url.path.endswith("/commits"):
            return httpx.Response(200, json=[{"sha": SHA}])
        return httpx.Response(200, json={
            "files": "not-a-list",
        })

    result = make_github(handler).collect()

    assert result["commits"] == []
    assert "commit_files: InvalidStructure" in result["errors"]


def test_commit_message_secrets_are_scrubbed():
    def handler(request):
        if request.url.path.endswith("/commits"):
            return httpx.Response(200, json=[{"sha": SHA}])
        return httpx.Response(200, json={
            "commit": {
                "message": "Fix issue password=hunter2",
                "author": {"name": "Developer"},
            },
            "files": [{
                "filename": "helm/app/values.yaml",
                "patch": "+replicaCount: 5",
            }],
        })

    result = make_github(handler).collect()

    assert "hunter2" not in str(result)
    assert "[REDACTED]" in result["commits"][0]["message"]


def test_non_target_files_are_ignored():
    def handler(request):
        if request.url.path.endswith("/commits"):
            return httpx.Response(200, json=[{"sha": SHA}])
        return httpx.Response(200, json={
            "commit": {"message": "Code change"},
            "files": [{"filename": "README.md", "patch": "+text"}],
        })

    result = make_github(handler).collect()

    assert result["commits"] == []
    assert result["errors"] == []



def test_captures_release_snapshot():
    import base64
    import hashlib

    values = b"app:\\n  version: 1.0.3\\n"
    expected_checksum = hashlib.sha256(values).hexdigest()

    def handler(request):
        if request.url.path.endswith("/git/ref/heads/main"):
            return httpx.Response(200, json={
                "object": {"sha": SHA},
            })
        if request.url.path.endswith("/contents/helm/app/values.yaml"):
            assert request.url.params["ref"] == SHA
            return httpx.Response(200, json={
                "encoding": "base64",
                "content": base64.b64encode(values).decode(),
            })
        raise AssertionError(f"Unexpected request: {request.url}")

    result = make_github(handler).capture_release_snapshot()

    assert result["repository"] == "owner/repo"
    assert result["branch"] == "main"
    assert result["head_sha"] == SHA
    assert result["values_file"] == "helm/app/values.yaml"
    assert result["values_sha256"] == expected_checksum
    assert result["captured_at"]


def test_release_snapshot_failure_is_recorded():
    def handler(request):
        return httpx.Response(503)

    github = make_github(handler)
    assert github.capture_release_snapshot() is None
    assert any("HTTPStatusError" in error for error in github.errors)


def test_release_snapshot_rejects_invalid_file_content():
    def handler(request):
        if request.url.path.endswith("/git/ref/heads/main"):
            return httpx.Response(200, json={"object": {"sha": SHA}})
        return httpx.Response(200, json={
            "encoding": "utf-8",
            "content": "not-base64",
        })

    github = make_github(handler)

    assert github.capture_release_snapshot() is None
    assert "release_snapshot: InvalidFileContent" in github.errors


def test_collect_can_include_release_snapshot():
    import base64

    values = b"replicaCount: 5\\n"

    def handler(request):
        if request.url.path.endswith("/commits"):
            return httpx.Response(200, json=[])
        if request.url.path.endswith("/git/ref/heads/main"):
            return httpx.Response(200, json={"object": {"sha": SHA}})
        if request.url.path.endswith("/contents/helm/app/values.yaml"):
            return httpx.Response(200, json={
                "encoding": "base64",
                "content": base64.b64encode(values).decode(),
            })
        raise AssertionError(f"Unexpected request: {request.url}")

    result = make_github(handler).collect(include_release_snapshot=True)

    assert result["release_snapshot"]["head_sha"] == SHA
    assert result["release_snapshot"]["values_sha256"]
    assert result["errors"] == []
