"""Collects the metrics evidence a human on call would look at in the dashboard.

A failed query never stops the whole report: it is recorded in "errors", so the
reader knows what is missing instead of assuming that no data means all is well.
"""
import json
import math
import os
from datetime import UTC, datetime, timedelta

import httpx

DEFAULT_URL = "http://monitoring-kube-prometheus-prometheus.monitoring.svc.cluster.local:9090"

SELECTOR = 'job="sample-app",path="/api/items"'
ALL = f"http_requests_total{{{SELECTOR}}}"
ERR = f'http_requests_total{{{SELECTOR},status=~"5.."}}'
BUCKET = f"http_request_duration_seconds_bucket{{{SELECTOR}}}"
RELEASE = "rollouts_pod_template_hash"


def error_ratio(window: str, by: str = "") -> str:
    """Share of requests that failed. Evaluates to 0, not to "no data", when nothing failed."""
    if by:
        num = f"sum by ({by}) (rate({ERR}[{window}]))"
        den = f"sum by ({by}) (rate({ALL}[{window}]))"
        return f"({num} or {den} * 0) / {den}"
    return f"(sum(rate({ERR}[{window}])) or vector(0)) / sum(rate({ALL}[{window}]))"


SNAPSHOT = {
    "error_ratio_5m": error_ratio("5m"),
    "error_ratio_1h": error_ratio("1h"),
    "requests_per_second": f"sum(rate({ALL}[5m]))",
    "p95_latency_seconds": f"histogram_quantile(0.95, sum by (le) (rate({BUCKET}[5m])))",
}
BY_RELEASE = {
    "requests_per_second": f"sum by ({RELEASE}) (rate({ALL}[2m]))",
    "error_ratio": error_ratio("2m", by=RELEASE),
    "p95_latency_seconds": f"histogram_quantile(0.95, sum by (le, {RELEASE}) (rate({BUCKET}[2m])))",
}
TRENDS = {
    "requests_per_second_by_status": f"sum by (status) (rate({ALL}[1m]))",
    "error_ratio_by_release": error_ratio("1m", by=RELEASE),
    "p95_latency_by_release": f"histogram_quantile(0.95, sum by (le, {RELEASE}) (rate({BUCKET}[1m])))",
    "memory_bytes_by_pod": 'container_memory_working_set_bytes{namespace="sample-app",container="app"}',
}
RESTARTS = (
    'increase(kube_pod_container_status_restarts_total{namespace="sample-app",container="app"}[30m]) > 0'
)
ALERTS = 'ALERTS{alertstate=~"firing|pending",alertname!~"Watchdog|InfoInhibitor"}'


def num(value) -> float | None:
    """A number with 4 significant digits, or None for NaN and infinity (invalid in JSON)."""
    x = float(value)
    if math.isnan(x) or math.isinf(x):
        return None
    return float(f"{x:.4g}")


def summarize(values, max_points: int = 10) -> dict:
    """Reduce a time series to what a reader needs: last, min, max, mean and a few points."""
    series = [num(v) for _, v in values]
    real = [x for x in series if x is not None]
    if not real:
        return {"last": None, "min": None, "max": None, "mean": None, "points": []}
    stride = max(1, math.ceil(len(series) / max_points))
    return {
        "last": real[-1],
        "min": min(real),
        "max": max(real),
        "mean": num(sum(real) / len(real)),
        "points": series[::stride],
    }


class Prometheus:
    def __init__(self, base_url: str | None = None, client: httpx.Client | None = None):
        self.base_url = (base_url or os.getenv("PROMETHEUS_URL") or DEFAULT_URL).rstrip("/")
        self.client = client or httpx.Client(timeout=10.0)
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
            # One failed query must not stop the report.
            self.errors.append(f"{name}: {type(exc).__name__}: {exc}")
            return []

    def instant(self, name: str, query: str, at: datetime) -> list[dict]:
        rows = self._get(name, "/api/v1/query", query=query, time=at.timestamp())
        return [{"labels": r["metric"], "value": num(r["value"][1])} for r in rows]

    def trend(self, name: str, query: str, start: datetime, end: datetime, step: int) -> list[dict]:
        rows = self._get(name, "/api/v1/query_range", query=query,
                         start=start.timestamp(), end=end.timestamp(), step=step)
        out = []
        for r in rows:
            labels = {k: v for k, v in r["metric"].items() if k != "__name__"}
            out.append({"labels": labels, **summarize(r["values"])})
        return out

    def collect(self, now: datetime | None = None, window_minutes: int = 30, step_seconds: int = 30) -> dict:
        end = now or datetime.now(UTC)
        start = end - timedelta(minutes=window_minutes)

        snapshot = {}
        for name, query in SNAPSHOT.items():
            rows = self.instant(name, query, end)
            snapshot[name] = rows[0]["value"] if rows else None

        releases: dict[str, dict] = {}
        for name, query in BY_RELEASE.items():
            for row in self.instant(f"by_release.{name}", query, end):
                release = row["labels"].get(RELEASE, "unknown")
                releases.setdefault(release, {"release": release})[name] = row["value"]

        trends = {
            name: self.trend(f"trend.{name}", query, start, end, step_seconds)
            for name, query in TRENDS.items()
        }
        restarts = [
            {"pod": r["labels"].get("pod", "unknown"), "restarts_last_30m": r["value"]}
            for r in self.instant("restarts", RESTARTS, end)
        ]
        alerts = [
            {
                "alertname": r["labels"].get("alertname", "unknown"),
                "state": r["labels"].get("alertstate", "unknown"),
                "labels": {k: v for k, v in r["labels"].items()
                           if k not in ("__name__", "alertname", "alertstate")},
            }
            for r in self.instant("alerts", ALERTS, end)
        ]
        return {
            "source": "prometheus",
            "window": {"start": start.isoformat(), "end": end.isoformat(), "step_seconds": step_seconds},
            "snapshot": snapshot,
            "by_release": sorted(releases.values(), key=lambda r: r["release"]),
            "trends": trends,
            "pod_restarts": restarts,
            "other_alerts": alerts,
            "errors": self.errors,
        }


if __name__ == "__main__":
    # Quick look at the live output:
    #   PROMETHEUS_URL=http://localhost:9090 python -m incident_agent.collectors.prometheus
    print(json.dumps(Prometheus().collect(), indent=2, allow_nan=False))
