"""Collects recent GitHub changes to the Helm values that control releases.

Read-only: this collector only requests commit metadata and file patches.
A failed API request is recorded instead of stopping the incident report.
"""
import base64
import hashlib
import os
import re
from datetime import UTC, datetime

import httpx

from incident_agent.scrub import scrub

DEFAULT_REPOSITORY = "jahnavipamulapati/ai-progressive-delivery"
DEFAULT_API_URL = "https://api.github.com"
TARGET_FILE = "helm/app/values.yaml"
MAX_COMMITS = 5
MAX_PATCH_LENGTH = 4000
MAX_TEXT_LENGTH = 300


def clean(value: str | None, limit: int = MAX_TEXT_LENGTH) -> str:
    if not isinstance(value, str):
        return ""
    return scrub(value)[:limit]


# Only these exact Helm values may enter an incident report.
# Unknown or newly introduced fields are excluded by default.
ALLOWED_PATHS = {
    "replicaCount",
    "image.repository",
    "image.tag",
    "app.version",
    "faults.errorRate",
    "faults.latencyMs",
    "faults.leakKbPerRequest",
    "faults.crashOnStart",
    "faults.dbPort",
    "canary.pauseSeconds",
    "canary.analysis.enabled",
    "canary.analysis.initialDelay",
    "canary.analysis.interval",
    "canary.analysis.count",
    "canary.analysis.failureLimit",
    "canary.analysis.maxErrorRatio",
    "canary.analysis.prometheusAddress",
    "metrics.enabled",
    "metrics.interval",
    "slo.enabled",
    "slo.errorBudget",
    "slo.fastBurnFactor",
    "slo.slowBurnFactor",
    "slo.latencyP95Seconds",
    "loadgen.enabled",
    "loadgen.image",
    "loadgen.sleepSeconds",
}

YAML_KEY = re.compile(r"^( *)([A-Za-z0-9_.-]+)\s*:\s*(.*?)\s*$")


def summarize_patch(patch: str | None) -> dict:
    """Return bounded changes for explicitly allowlisted YAML leaf paths."""
    if not patch:
        return {"available": False, "changes": []}

    truncated = len(patch) > MAX_PATCH_LENGTH
    bounded_patch = patch[:MAX_PATCH_LENGTH]
    stack = []
    changes = []

    for line in bounded_patch.splitlines():
        if line.startswith("@@"):
            # A new hunk may start without its parent YAML keys.
            stack = []
            continue

        if line.startswith(("+++", "---")) or not line:
            continue

        marker = line[0]
        if marker not in (" ", "+", "-"):
            continue

        content = line[1:]
        match = YAML_KEY.match(content)
        if not match:
            continue

        indent = len(match.group(1))
        key = match.group(2)
        value = match.group(3)

        while stack and stack[-1][0] >= indent:
            stack.pop()

        yaml_path = ".".join([item[1] for item in stack] + [key])

        # Empty values represent parent mappings, not reportable leaves.
        if not value or value.startswith("#"):
            stack.append((indent, key))
            continue

        if marker in ("+", "-") and yaml_path in ALLOWED_PATHS:
            safe_value = clean(value, MAX_TEXT_LENGTH)
            changes.append(f"{marker} {yaml_path}: {safe_value}")

    if len(changes) > 40:
        truncated = True

    return {
        "available": True,
        "changes": changes[:40],
        "truncated": truncated,
    }

class GitHub:
    def __init__(
        self,
        repository: str | None = None,
        base_url: str | None = None,
        token: str | None = None,
        client: httpx.Client | None = None,
    ):
        self.repository = (
            repository or os.getenv("GITHUB_REPOSITORY") or DEFAULT_REPOSITORY
        )
        self.base_url = (
            base_url or os.getenv("GITHUB_API_URL") or DEFAULT_API_URL
        ).rstrip("/")
        self.token = token if token is not None else os.getenv("GITHUB_TOKEN")
        self.client = client or httpx.Client(timeout=15.0)
        self.errors: list[str] = []

        if "/" not in self.repository or self.repository.count("/") != 1:
            raise ValueError("repository must use owner/repo format")

        self.headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        if self.token:
            self.headers["Authorization"] = f"Bearer {self.token}"

    def get(self, name: str, endpoint: str, **params) -> dict | list:
        try:
            response = self.client.get(
                self.base_url + endpoint,
                params=params,
                headers=self.headers,
            )
            response.raise_for_status()
            return response.json()
        except (httpx.HTTPError, ValueError) as exc:
            # Do not include request headers or credentials in error messages.
            self.errors.append(f"{name}: {type(exc).__name__}")
            return {}

    def capture_release_snapshot(self) -> dict | None:
        """Capture the current main SHA and Helm values checksum."""
        ref = self.get(
            "release_head",
            f"/repos/{self.repository}/git/ref/heads/main",
        )

        if not isinstance(ref, dict):
            return None

        obj = ref.get("object")
        head_sha = obj.get("sha") if isinstance(obj, dict) else None

        if not isinstance(head_sha, str) or not re.fullmatch(
            r"[0-9a-f]{40}", head_sha
        ):
            self.errors.append("release_snapshot: InvalidHeadSHA")
            return None

        file_data = self.get(
            "release_values",
            f"/repos/{self.repository}/contents/{TARGET_FILE}",
            ref=head_sha,
        )

        if not isinstance(file_data, dict):
            return None

        encoded = file_data.get("content")
        encoding = file_data.get("encoding")

        if not isinstance(encoded, str) or encoding != "base64":
            self.errors.append("release_snapshot: InvalidFileContent")
            return None

        try:
            content = base64.b64decode(
                "".join(encoded.split()),
                validate=True,
            )
        except (ValueError, TypeError):
            self.errors.append("release_snapshot: InvalidBase64")
            return None

        return {
            "repository": self.repository,
            "branch": "main",
            "head_sha": head_sha,
            "values_file": TARGET_FILE,
            "values_sha256": hashlib.sha256(content).hexdigest(),
            "captured_at": datetime.now(UTC).isoformat(),
        }

    def collect(
        self, limit: int = MAX_COMMITS, *, include_release_snapshot: bool = False
    ) -> dict:
        limit = max(1, min(limit, MAX_COMMITS))
        prefix = f"/repos/{self.repository}/commits"

        recent = self.get(
            "commit_list",
            prefix,
            path=TARGET_FILE,
            per_page=limit,
        )

        commits = []
        if not isinstance(recent, list):
            if not self.errors:
                self.errors.append("commit_list: InvalidStructure")
            return {
                "source": "github",
                "repository": self.repository,
                "file": TARGET_FILE,
                "commits": commits,
                "errors": self.errors,
            }

        for item in recent[:limit]:
            if not isinstance(item, dict):
                self.errors.append("commit_item: InvalidStructure")
                continue

            sha = item.get("sha")
            if not isinstance(sha, str) or len(sha) != 40 or any(
                char not in "0123456789abcdefABCDEF" for char in sha
            ):
                self.errors.append("commit_item: InvalidSHA")
                continue

            detail = self.get("commit_detail", f"{prefix}/{sha}")
            if not isinstance(detail, dict):
                if not self.errors or self.errors[-1] != "commit_detail: InvalidStructure":
                    self.errors.append("commit_detail: InvalidStructure")
                continue

            files = detail.get("files", [])
            if not isinstance(files, list):
                self.errors.append("commit_files: InvalidStructure")
                continue

            target = next(
                (
                    file for file in files
                    if isinstance(file, dict)
                    and file.get("filename") == TARGET_FILE
                ),
                None,
            )
            if target is None:
                continue

            commit = detail.get("commit")
            if not isinstance(commit, dict):
                self.errors.append("commit_metadata: InvalidStructure")
                continue

            author = commit.get("author")
            if not isinstance(author, dict):
                author = {}

            message = commit.get("message")
            message = message.splitlines()[0] if isinstance(message, str) and message else ""

            commits.append({
                "sha": sha,
                "short_sha": sha[:12],
                "message": clean(message),
                "author": clean(author.get("name")),
                "committed_at": clean(author.get("date"), 50) or None,
                "file": TARGET_FILE,
                "status": clean(target.get("status"), 30) or None,
                "additions": target.get("additions", 0)
                if isinstance(target.get("additions", 0), int) else 0,
                "deletions": target.get("deletions", 0)
                if isinstance(target.get("deletions", 0), int) else 0,
                "patch": summarize_patch(
                    target.get("patch")
                    if isinstance(target.get("patch"), str) else None
                ),
            })

        result = {
            "source": "github",
            "repository": self.repository,
            "file": TARGET_FILE,
            "commits": commits,
            "errors": self.errors,
        }

        if include_release_snapshot:
            result["release_snapshot"] = self.capture_release_snapshot()

        return result


if __name__ == "__main__":
    import json

    print(json.dumps(GitHub().collect(), indent=2, allow_nan=False))
