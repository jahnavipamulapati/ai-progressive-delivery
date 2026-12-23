"""Create human-reviewed GitOps rollback pull requests."""

import base64
import hashlib
import os
import re
from urllib.parse import quote

import httpx

from incident_agent.remediation import REPOSITORY, TARGET_FILE

DEFAULT_API_URL = "https://api.github.com"
SHA_PATTERN = re.compile(r"^[0-9a-f]{40}$")
CHECKSUM_PATTERN = re.compile(r"^[0-9a-f]{64}$")
INCIDENT_PATTERN = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")


class GitHubPRError(RuntimeError):
    """Raised when a safe rollback pull request cannot be created."""


class GitHubPR:
    def __init__(
        self,
        token: str | None = None,
        base_url: str | None = None,
        client: httpx.Client | None = None,
    ):
        self.token = token if token is not None else os.getenv("GITHUB_PR_TOKEN")
        if not self.token:
            raise GitHubPRError("GitHub token is required")

        self.base_url = (
            base_url or os.getenv("GITHUB_API_URL") or DEFAULT_API_URL
        ).rstrip("/")
        self.client = client or httpx.Client(timeout=20.0)
        self.headers = {
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {self.token}",
            "X-GitHub-Api-Version": "2022-11-28",
        }

    def close(self) -> None:
        self.client.close()

    def _request(self, method: str, endpoint: str, **kwargs) -> dict:
        try:
            response = self.client.request(
                method,
                f"{self.base_url}{endpoint}",
                headers=self.headers,
                **kwargs,
            )
            response.raise_for_status()
            data = response.json()
            if not isinstance(data, dict):
                raise GitHubPRError("GitHub returned an invalid response")
            return data
        except GitHubPRError:
            raise
        except (httpx.HTTPError, ValueError) as exc:
            # Never expose request headers, tokens, or response bodies.
            raise GitHubPRError(
                f"GitHub request failed: {type(exc).__name__}"
            ) from exc

    def _contents(self, ref: str) -> tuple[bytes, str]:
        endpoint = (
            f"/repos/{REPOSITORY}/contents/{TARGET_FILE}"
        )
        data = self._request("GET", endpoint, params={"ref": ref})

        encoded = data.get("content")
        blob_sha = data.get("sha")
        if not isinstance(encoded, str) or not isinstance(blob_sha, str):
            raise GitHubPRError("GitHub file response is incomplete")

        try:
            content = base64.b64decode(encoded.strip(), validate=True)
        except (ValueError, TypeError) as exc:
            raise GitHubPRError("GitHub file content is invalid") from exc

        return content, blob_sha

    def get_current_release_snapshot(self) -> dict:
        """Read the current main commit and its exact Helm values content."""
        prefix = f"/repos/{REPOSITORY}"
        main_ref = self._request("GET", f"{prefix}/git/ref/heads/main")
        head = main_ref.get("object", {}).get("sha")

        if not isinstance(head, str) or not SHA_PATTERN.fullmatch(head):
            raise GitHubPRError("GitHub returned an invalid main commit SHA")

        content, _ = self._contents(head)
        return {
            "head_sha": head,
            "values_sha256": hashlib.sha256(content).hexdigest(),
        }

    def create_rollback_pr(
        self,
        plan: dict,
        lkg_record: dict,
        incident_id: str,
    ) -> dict:
        """Restore the verified LKG file on a new branch and open a PR."""

        if not isinstance(plan, dict) or not isinstance(lkg_record, dict):
            raise GitHubPRError("Rollback plan or LKG record is invalid")

        if plan.get("status") != "dry_run" or plan.get("action") != "rollback":
            raise GitHubPRError("A valid dry-run rollback plan is required")

        if (
            plan.get("repository") != REPOSITORY
            or plan.get("target_file") != TARGET_FILE
            or lkg_record.get("repository") != REPOSITORY
            or lkg_record.get("target_file") != TARGET_FILE
        ):
            raise GitHubPRError("Repository or target file is not allowlisted")

        if not isinstance(incident_id, str) or not INCIDENT_PATTERN.fullmatch(
            incident_id
        ):
            raise GitHubPRError("Incident ID must be a valid UUID")

        expected_head = plan.get("expected_current_head")
        target_commit = lkg_record.get("last_known_good_commit")
        target_checksum = plan.get("target_values_sha256")

        if (
            not isinstance(expected_head, str)
            or not SHA_PATTERN.fullmatch(expected_head)
            or not isinstance(target_commit, str)
            or not SHA_PATTERN.fullmatch(target_commit)
            or not isinstance(target_checksum, str)
            or not CHECKSUM_PATTERN.fullmatch(target_checksum)
        ):
            raise GitHubPRError("Rollback commit or checksum is invalid")

        if target_checksum != lkg_record.get("values_sha256"):
            raise GitHubPRError("Plan checksum does not match the LKG record")

        if plan.get("restore_from_commit") != target_commit:
            raise GitHubPRError("Plan target commit does not match the LKG record")

        verification = lkg_record.get("verification")
        if not isinstance(verification, dict) or verification.get("status") not in {
            "manually_verified",
            "verified",
        }:
            raise GitHubPRError("LKG release has not been verified")

        release = lkg_record.get("release")
        if (
            not isinstance(release, dict)
            or release.get("namespace") != "sample-app"
            or release.get("rollout") != "sample-app"
            or plan.get("namespace") != "sample-app"
            or plan.get("rollout_name") != "sample-app"
        ):
            raise GitHubPRError("LKG release identity is invalid")

        prefix = f"/repos/{REPOSITORY}"
        main_ref_endpoint = f"{prefix}/git/ref/heads/main"

        main_ref = self._request("GET", main_ref_endpoint)
        current_head = main_ref.get("object", {}).get("sha")
        if current_head != expected_head:
            raise GitHubPRError("Git main branch changed since the incident snapshot")

        # Fetch the trusted target file from the recorded LKG commit.
        target_content, _ = self._contents(target_commit)
        actual_target_checksum = hashlib.sha256(target_content).hexdigest()
        if actual_target_checksum != target_checksum:
            raise GitHubPRError("LKG file checksum verification failed")

        # Fetch the current file to obtain its Git blob SHA for the update.
        current_content, current_blob_sha = self._contents("main")
        if hashlib.sha256(current_content).hexdigest() == target_checksum:
            raise GitHubPRError("Current configuration already matches the LKG")

        branch = f"incident-rollback-{incident_id.replace('-', '')}"
        ref_endpoint = f"{prefix}/git/ref/heads/{quote(branch, safe='')}"

        # Refuse to overwrite or reuse a previous incident branch.
        try:
            existing = self.client.get(
                f"{self.base_url}{ref_endpoint}",
                headers=self.headers,
            )
        except httpx.HTTPError as exc:
            raise GitHubPRError(
                f"Could not verify rollback branch: {type(exc).__name__}"
            ) from exc

        if existing.status_code == 200:
            raise GitHubPRError("Rollback branch already exists")
        if existing.status_code != 404:
            raise GitHubPRError(
                f"Could not verify rollback branch: HTTP {existing.status_code}"
            )

        # Recheck main immediately before creating the branch.
        latest_ref = self._request("GET", main_ref_endpoint)
        if latest_ref.get("object", {}).get("sha") != expected_head:
            raise GitHubPRError("Git main branch changed before branch creation")

        self._request(
            "POST",
            f"{prefix}/git/refs",
            json={
                "ref": f"refs/heads/{branch}",
                "sha": expected_head,
            },
        )

        self._request(
            "PUT",
            f"{prefix}/contents/{TARGET_FILE}",
            json={
                "message": f"Prepare approved rollback for incident {incident_id}",
                "content": base64.b64encode(target_content).decode("ascii"),
                "sha": current_blob_sha,
                "branch": branch,
            },
        )

        # Do not open a PR if main moved while the branch was being prepared.
        latest_ref = self._request("GET", main_ref_endpoint)
        if latest_ref.get("object", {}).get("sha") != expected_head:
            raise GitHubPRError(
                "Git main branch changed during preparation; no PR was opened"
            )

        pull = self._request(
            "POST",
            f"{prefix}/pulls",
            json={
                "title": f"Rollback sample-app release (incident {incident_id})",
                "head": branch,
                "base": "main",
                "body": (
                    "## Approved GitOps rollback\n\n"
                    f"- Incident: `{incident_id}`\n"
                    f"- Restored file: `{TARGET_FILE}`\n"
                    f"- LKG commit: `{target_commit}`\n"
                    f"- LKG SHA-256: `{target_checksum}`\n\n"
                    "This PR restores the complete Helm values file from the "
                    "verified last-known-good release. It does not modify the "
                    "Kubernetes cluster directly. Review and merge are required."
                ),
            },
        )

        number = pull.get("number")
        url = pull.get("html_url")
        if not isinstance(number, int) or not isinstance(url, str):
            raise GitHubPRError("GitHub PR response is incomplete")

        return {
            "status": "pull_request_created",
            "number": number,
            "url": url,
            "branch": branch,
            "base": "main",
            "cluster_modified": False,
            "human_review_required": True,
        }
