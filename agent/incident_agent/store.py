"""Keep incidents and an audit trail on disk, so a restart loses nothing.

Storage is off unless INCIDENT_DATA_DIR is set, so local runs and tests behave as
before. A disk problem is logged but never allowed to break incident handling.

    <dir>/incidents/<incident_id>.json   one file per incident, replaced atomically
    <dir>/audit.jsonl                    append-only: what happened and who decided

The audit log holds ids, statuses and actor names only. Evidence and secrets never
go into it.
"""

import json
import logging
import os
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from threading import Lock

log = logging.getLogger("incident-agent")

MAX_INCIDENT_FILES = 500
MAX_AUDIT_VALUE_LENGTH = 200


def _plain(value):
    if value is None or isinstance(value, bool | int | float):
        return value
    return str(value)[:MAX_AUDIT_VALUE_LENGTH]


class IncidentStore:
    def __init__(self, directory: str | Path | None):
        self.dir = Path(directory) if directory else None
        self._lock = Lock()
        if self.dir is not None:
            try:
                (self.dir / "incidents").mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                log.warning("Incident storage disabled, cannot use %s: %s", self.dir, type(exc).__name__)
                self.dir = None

    @classmethod
    def from_env(cls) -> "IncidentStore":
        return cls(os.getenv("INCIDENT_DATA_DIR"))

    @property
    def enabled(self) -> bool:
        return self.dir is not None

    def save(self, incident: dict) -> None:
        if self.dir is None:
            return
        incident_id = str(incident.get("incident_id", ""))
        if not incident_id or Path(incident_id).name != incident_id:
            log.warning("Incident not saved: unusable id")
            return
        folder = self.dir / "incidents"
        try:
            with self._lock:
                fd, tmp = tempfile.mkstemp(dir=folder, suffix=".tmp")
                with os.fdopen(fd, "w", encoding="utf-8") as handle:
                    json.dump(incident, handle, sort_keys=True)
                os.replace(tmp, folder / f"{incident_id}.json")
            self._prune(folder)
        except (OSError, TypeError, ValueError) as exc:
            log.warning("Saving incident failed: %s", type(exc).__name__)

    def _prune(self, folder: Path) -> None:
        files = sorted(folder.glob("*.json"), key=lambda p: p.stat().st_mtime)
        for old in files[: max(0, len(files) - MAX_INCIDENT_FILES)]:
            try:
                old.unlink()
            except OSError:
                pass

    def load_all(self, limit: int = 50) -> list[dict]:
        """The newest `limit` incidents, oldest first. Unreadable files are skipped."""
        if self.dir is None:
            return []
        try:
            files = sorted((self.dir / "incidents").glob("*.json"), key=lambda p: p.stat().st_mtime)
        except OSError:
            return []
        loaded = []
        for path in files[-limit:]:
            try:
                loaded.append(json.loads(path.read_text(encoding="utf-8")))
            except (OSError, ValueError):
                log.warning("Skipped unreadable incident file %s", path.name)
        return loaded

    def audit(self, event: str, incident_id: str | None = None, **fields) -> None:
        if self.dir is None:
            return
        entry = {"time": datetime.now(UTC).isoformat(), "event": event, "incident_id": incident_id}
        entry.update({key: _plain(value) for key, value in fields.items()})
        try:
            with self._lock, open(self.dir / "audit.jsonl", "a", encoding="utf-8") as handle:
                handle.write(json.dumps(entry, sort_keys=True) + "\n")
        except (OSError, TypeError, ValueError) as exc:
            log.warning("Writing audit entry failed: %s", type(exc).__name__)

    def read_audit(self, limit: int = 100) -> list[dict]:
        """The last `limit` audit entries, oldest first. Bad lines are skipped."""
        if self.dir is None:
            return []
        try:
            lines = (self.dir / "audit.jsonl").read_text(encoding="utf-8").splitlines()
        except OSError:
            return []
        entries = []
        for line in lines[-limit:]:
            try:
                entries.append(json.loads(line))
            except ValueError:
                continue
        return entries
