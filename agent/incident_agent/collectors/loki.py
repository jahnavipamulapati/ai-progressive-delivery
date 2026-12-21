"""Collects the log evidence a human on call would search for in Loki.

Repeated error lines are grouped into distinct messages with counts, so a model
reads "this message, 214 times, on 1 of 5 pods" instead of 214 lines. Every
message is scrubbed of secrets. A failed query never stops the report.
"""
import json
import os
import re
import sys
from collections import Counter
from datetime import UTC, datetime, timedelta

import httpx

from incident_agent.scrub import scrub

DEFAULT_URL = "http://loki.monitoring.svc.cluster.local:3100"
NAMESPACE = "sample-app"
MAX_MESSAGE = 300

_TIMESTAMP = re.compile(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}[,.]\d+\s+")
_LEVEL = re.compile(r"\blevel=\w+\s+")
_MSG = re.compile(r"\bmsg=")
_IP_PORT = re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}:\d+\b")
_LONG_ID = re.compile(r"\b[0-9a-f]{12,}\b")


def error_query(namespace: str = NAMESPACE) -> str:
    return f'{{namespace="{namespace}"}} |= "level=ERROR"'


def warning_query(namespace: str = NAMESPACE) -> str:
    return f'{{namespace="{namespace}"}} |= "level=WARNING"'


def count_query(window_minutes: int, namespace: str = NAMESPACE) -> str:
    return f'sum(count_over_time({{namespace="{namespace}"}} |= "level=ERROR" [{window_minutes}m]))'


def clean(line: str) -> str:
    """The message of a log line: no timestamp or level, no secrets, no changing noise."""
    text = _TIMESTAMP.sub("", line)
    text = _LEVEL.sub("", text)
    text = _MSG.sub("", text, count=1)
    text = _IP_PORT.sub("<ip:port>", text)
    text = _LONG_ID.sub("<id>", text)
    return scrub(text).strip()[:MAX_MESSAGE]


def group(lines: list[dict], top: int = 10) -> tuple[list[dict], int]:
    """Group identical messages. Returns the top groups and how many smaller ones were left out."""
    groups: dict[str, dict] = {}
    for item in lines:
        message = clean(item["line"])
        g = groups.setdefault(message, {
            "message": message, "count": 0, "first": item["time"], "last": item["time"],
            "pods": Counter(), "example": scrub(item["line"])[:MAX_MESSAGE],
        })
        g["count"] += 1
        g["first"] = min(g["first"], item["time"])
        g["last"] = max(g["last"], item["time"])
        g["pods"][item["pod"]] += 1
    ranked = sorted(groups.values(), key=lambda g: (-g["count"], g["message"]))
    out = [{
        "message": g["message"],
        "count": g["count"],
        "first_seen": g["first"].isoformat(),
        "last_seen": g["last"].isoformat(),
        "pods": dict(g["pods"].most_common(5)),
        "example": g["example"],
    } for g in ranked[:top]]
    return out, max(0, len(ranked) - top)


class Loki:
    def __init__(self, base_url: str | None = None, client: httpx.Client | None = None,
                 namespace: str = NAMESPACE):
        self.base_url = (base_url or os.getenv("LOKI_URL") or DEFAULT_URL).rstrip("/")
        self.client = client or httpx.Client(timeout=15.0)
        self.namespace = namespace
        self.errors: list[str] = []

    def _get(self, name: str, path: str, **params) -> list:
        try:
            r = self.client.get(self.base_url + path, params=params)
            r.raise_for_status()
            body = r.json()
            if body.get("status") != "success":
                raise RuntimeError(body.get("error", "query failed"))
            return body["data"]["result"]
        except (httpx.HTTPError, ValueError, KeyError, RuntimeError) as exc:
            self.errors.append(f"{name}: {type(exc).__name__}: {exc}")
            return []

    def lines(self, name: str, query: str, start: datetime, end: datetime, limit: int) -> list[dict]:
        streams = self._get(name, "/loki/api/v1/query_range", query=query, limit=limit,
                            direction="backward",
                            start=int(start.timestamp() * 1e9), end=int(end.timestamp() * 1e9))
        out = []
        for stream in streams:
            pod = stream.get("stream", {}).get("pod", "unknown")
            for ts, line in stream.get("values", []):
                out.append({"time": datetime.fromtimestamp(int(ts) / 1e9, UTC), "pod": pod, "line": line})
        return sorted(out, key=lambda item: item["time"], reverse=True)

    def total(self, name: str, query: str, at: datetime) -> int | None:
        rows = self._get(name, "/loki/api/v1/query", query=query, time=int(at.timestamp() * 1e9))
        return round(float(rows[0]["value"][1])) if rows else None

    def collect(self, now: datetime | None = None, window_minutes: int = 30,
                error_limit: int = 500, warning_limit: int = 10) -> dict:
        end = now or datetime.now(UTC)
        start = end - timedelta(minutes=window_minutes)

        error_lines = self.lines("error_lines", error_query(self.namespace), start, end, error_limit)
        total = self.total("error_total", count_query(window_minutes, self.namespace), end)
        groups, other = group(error_lines)
        warnings = [
            {"time": w["time"].isoformat(), "pod": w["pod"], "message": clean(w["line"])}
            for w in self.lines("warnings", warning_query(self.namespace), start, end, warning_limit)
        ]
        return {
            "source": "loki",
            "window": {"start": start.isoformat(), "end": end.isoformat()},
            "error_log_total": total if total is not None else len(error_lines),
            "error_log_lines_read": len(error_lines),
            "error_log_groups": groups,
            "error_log_other_groups": other,
            "error_log_by_pod": dict(Counter(item["pod"] for item in error_lines).most_common(10)),
            "warnings": warnings,
            "errors": self.errors,
        }


if __name__ == "__main__":
    # Quick look at the live output, optionally with a window in minutes:
    #   LOKI_URL=http://localhost:3100 python -m incident_agent.collectors.loki 1500
    minutes = int(sys.argv[1]) if len(sys.argv) > 1 else 30
    print(json.dumps(Loki().collect(window_minutes=minutes), indent=2, allow_nan=False))
