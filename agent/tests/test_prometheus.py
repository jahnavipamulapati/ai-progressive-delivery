import json
from datetime import UTC, datetime

import httpx

from incident_agent.collectors.prometheus import (
    ALERTS,
    BY_RELEASE,
    RESTARTS,
    SNAPSHOT,
    TRENDS,
    Prometheus,
    summarize,
)

NOW = datetime(2026, 12, 21, 3, 0, tzinfo=UTC)


def vector(labels, value):
    return {"metric": labels, "value": [1766286000, value]}


def matrix(labels, values):
    return {"metric": labels, "values": [[1766286000 + 30 * i, v] for i, v in enumerate(values)]}


def fake_prometheus(canned=None, broken=(), error_status=(), unreachable=False):
    """A Prometheus that answers from a dictionary: query text -> result rows."""
    canned = canned or {}

    def handler(request: httpx.Request) -> httpx.Response:
        if unreachable:
            raise httpx.ConnectError("connection refused")
        query = request.url.params["query"]
        if query in broken:
            return httpx.Response(500, text="boom")
        if query in error_status:
            return httpx.Response(200, json={"status": "error", "error": "bad query"})
        kind = "matrix" if request.url.path.endswith("query_range") else "vector"
        body = {"status": "success", "data": {"resultType": kind, "result": canned.get(query, [])}}
        return httpx.Response(200, json=body)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    return Prometheus("http://prom.test", client=client)


def test_snapshot_values_are_read():
    prom = fake_prometheus({
        SNAPSHOT["error_ratio_5m"]: [vector({}, "0.123456")],
        SNAPSHOT["requests_per_second"]: [vector({}, "4.48888")],
    })
    snap = prom.collect(now=NOW)["snapshot"]
    assert snap["error_ratio_5m"] == 0.1235  # four significant digits
    assert snap["requests_per_second"] == 4.489
    assert snap["p95_latency_seconds"] is None  # nothing returned, so None, not 0


def test_releases_are_merged_by_hash():
    old, new = {"rollouts_pod_template_hash": "aaa111"}, {"rollouts_pod_template_hash": "bbb222"}
    prom = fake_prometheus({
        BY_RELEASE["error_ratio"]: [vector(old, "0"), vector(new, "1")],
        BY_RELEASE["requests_per_second"]: [vector(old, "3.5"), vector(new, "0.9")],
    })
    releases = prom.collect(now=NOW)["by_release"]
    assert releases == [
        {"release": "aaa111", "error_ratio": 0.0, "requests_per_second": 3.5},
        {"release": "bbb222", "error_ratio": 1.0, "requests_per_second": 0.9},
    ]


def test_trend_is_summarised_not_dumped():
    values = [str(i) for i in range(60)]
    prom = fake_prometheus({TRENDS["memory_bytes_by_pod"]: [matrix({"pod": "p1"}, values)]})
    series = prom.collect(now=NOW)["trends"]["memory_bytes_by_pod"][0]
    assert series["labels"] == {"pod": "p1"}
    assert (series["last"], series["min"], series["max"]) == (59.0, 0.0, 59.0)
    assert len(series["points"]) <= 10


def test_nan_becomes_null_and_output_is_valid_json():
    prom = fake_prometheus({
        TRENDS["p95_latency_by_release"]: [matrix({}, ["NaN", "0.5", "NaN"])],
        SNAPSHOT["p95_latency_seconds"]: [vector({}, "NaN")],
    })
    context = prom.collect(now=NOW)
    series = context["trends"]["p95_latency_by_release"][0]
    assert series["last"] == 0.5
    assert series["points"] == [None, 0.5, None]
    assert context["snapshot"]["p95_latency_seconds"] is None
    json.dumps(context, allow_nan=False)  # raises if a NaN slipped through


def test_series_with_no_real_values():
    assert summarize([[0, "NaN"], [30, "NaN"]]) == {
        "last": None, "min": None, "max": None, "mean": None, "points": [],
    }


def test_a_failed_query_is_recorded_and_the_rest_still_works():
    prom = fake_prometheus(
        {SNAPSHOT["requests_per_second"]: [vector({}, "4")]},
        broken={SNAPSHOT["error_ratio_5m"]},
    )
    context = prom.collect(now=NOW)
    assert context["snapshot"]["requests_per_second"] == 4.0
    assert context["snapshot"]["error_ratio_5m"] is None
    assert len(context["errors"]) == 1
    assert context["errors"][0].startswith("error_ratio_5m:")


def test_prometheus_error_status_is_recorded():
    prom = fake_prometheus(error_status={SNAPSHOT["error_ratio_1h"]})
    errors = prom.collect(now=NOW)["errors"]
    assert errors == ["error_ratio_1h: RuntimeError: bad query"]


def test_restarts_and_other_alerts_are_read():
    prom = fake_prometheus({
        RESTARTS: [vector({"pod": "sample-app-1"}, "2")],
        ALERTS: [vector({"alertname": "KubePodCrashLooping", "alertstate": "pending",
                         "namespace": "sample-app", "__name__": "ALERTS"}, "1")],
    })
    context = prom.collect(now=NOW)
    assert context["pod_restarts"] == [{"pod": "sample-app-1", "restarts_last_30m": 2.0}]
    assert context["other_alerts"] == [{
        "alertname": "KubePodCrashLooping", "state": "pending", "labels": {"namespace": "sample-app"},
    }]


def test_a_healthy_system_produces_a_clean_report():
    context = fake_prometheus().collect(now=NOW)
    assert context["errors"] == []
    assert context["by_release"] == [] and context["pod_restarts"] == [] and context["other_alerts"] == []


def test_unreachable_prometheus_is_reported_not_raised():
    context = fake_prometheus(unreachable=True).collect(now=NOW)
    assert all(v is None for v in context["snapshot"].values())
    assert len(context["errors"]) == 13  # every query is listed as failed
    assert all("ConnectError" in e for e in context["errors"])
    json.dumps(context, allow_nan=False)


def test_a_reply_that_is_not_json_is_recorded():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="<html>not prometheus</html>")

    prom = Prometheus("http://prom.test", client=httpx.Client(transport=httpx.MockTransport(handler)))
    context = prom.collect(now=NOW)
    assert len(context["errors"]) == 13
