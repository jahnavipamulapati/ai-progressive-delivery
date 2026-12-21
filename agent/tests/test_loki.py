import json
from datetime import UTC, datetime

import httpx

from incident_agent.collectors.loki import (
    Loki,
    clean,
    count_query,
    error_query,
    warning_query,
)

NOW = datetime(2026, 12, 21, 3, 0, tzinfo=UTC)
T0 = int(NOW.timestamp() * 1e9)


def ns(seconds_ago: int) -> str:
    return str(T0 - seconds_ago * 1_000_000_000)


def stream(pod, entries):
    """entries: list of (seconds_ago, line)."""
    return {"stream": {"pod": pod, "namespace": "sample-app"},
            "values": [[ns(s), line] for s, line in entries]}


def fake_loki(errors=None, warnings=None, total=None, unreachable=False, bad_status=None):
    def handler(request: httpx.Request) -> httpx.Response:
        if unreachable:
            raise httpx.ConnectError("connection refused")
        if bad_status:
            return httpx.Response(bad_status, text="parse error")
        query = request.url.params["query"]
        if request.url.path.endswith("query_range"):
            result = (errors if query == error_query() else warnings if query == warning_query() else None) or []
            data = {"resultType": "streams", "result": result}
        else:
            assert query == count_query(30)
            result = [] if total is None else [{"metric": {}, "value": [T0 / 1e9, str(total)]}]
            data = {"resultType": "vector", "result": result}
        return httpx.Response(200, json={"status": "success", "data": data})

    return Loki("http://loki.test", client=httpx.Client(transport=httpx.MockTransport(handler)))


DB = "2026-12-21 02:58:{s:02d},464 level=ERROR msg=database error: connection refused: db:5433"


def test_identical_errors_are_grouped_with_counts():
    errors = [stream("app-1", [(30, DB.format(s=30)), (20, DB.format(s=40)), (10, DB.format(s=50))]),
              stream("app-2", [(15, "2026-12-21 02:58:45,000 level=ERROR msg=internal error while listing items")])]
    ctx = fake_loki(errors=errors, total=214).collect(now=NOW)
    top = ctx["error_log_groups"][0]
    assert top["message"] == "database error: connection refused: db:5433"
    assert top["count"] == 3
    assert top["pods"] == {"app-1": 3}
    assert top["first_seen"] < top["last_seen"]
    assert ctx["error_log_groups"][1]["count"] == 1
    assert ctx["error_log_by_pod"] == {"app-1": 3, "app-2": 1}


def test_true_total_comes_from_the_count_query():
    errors = [stream("app-1", [(5, DB.format(s=5))])]
    ctx = fake_loki(errors=errors, total=214).collect(now=NOW)
    assert ctx["error_log_total"] == 214
    assert ctx["error_log_lines_read"] == 1


def test_total_falls_back_to_lines_read_when_the_count_is_missing():
    errors = [stream("app-1", [(5, DB.format(s=5)), (6, DB.format(s=6))])]
    assert fake_loki(errors=errors, total=None).collect(now=NOW)["error_log_total"] == 2


def test_changing_noise_does_not_split_groups():
    a = clean("2026-12-21 02:58:01,111 level=ERROR msg=upstream 10.244.1.17:53886 refused id deadbeefcafe1234")
    b = clean("2026-12-21 02:59:59,999 level=ERROR msg=upstream 10.244.1.99:41000 refused id 0123456789abcdef")
    assert a == b == "upstream <ip:port> refused id <id>"


def test_secrets_in_logs_are_scrubbed_everywhere():
    line = "2026-12-21 02:58:01,111 level=ERROR msg=login failed password=hunter2 user=bob@example.com"
    ctx = fake_loki(errors=[stream("app-1", [(5, line)])], total=1).collect(now=NOW)
    blob = json.dumps(ctx)
    assert "hunter2" not in blob and "bob@example.com" not in blob


def test_long_lines_are_truncated():
    line = "2026-12-21 02:58:01,111 level=ERROR msg=" + "x" * 5000
    group = fake_loki(errors=[stream("app-1", [(5, line)])], total=1).collect(now=NOW)["error_log_groups"][0]
    assert len(group["message"]) <= 300 and len(group["example"]) <= 300


def test_only_the_top_groups_are_returned():
    entries = [(i, f"2026-12-21 02:58:00,000 level=ERROR msg=distinct problem number{'x' * i}") for i in range(1, 16)]
    ctx = fake_loki(errors=[stream("app-1", entries)], total=15).collect(now=NOW)
    assert len(ctx["error_log_groups"]) == 10
    assert ctx["error_log_other_groups"] == 5


def test_warnings_are_collected():
    warn = "2026-12-21 02:58:01,111 level=WARNING msg=faults changed: {'error_rate': 1.0}"
    ctx = fake_loki(warnings=[stream("app-1", [(5, warn)])], total=0).collect(now=NOW)
    assert ctx["warnings"][0]["message"] == "faults changed: {'error_rate': 1.0}"
    assert ctx["warnings"][0]["pod"] == "app-1"


def test_no_logs_gives_a_clean_report():
    ctx = fake_loki(total=0).collect(now=NOW)
    assert ctx["error_log_total"] == 0 and ctx["error_log_groups"] == [] and ctx["errors"] == []


def test_unreachable_loki_is_reported_not_raised():
    ctx = fake_loki(unreachable=True).collect(now=NOW)
    assert len(ctx["errors"]) == 3 and all("ConnectError" in e for e in ctx["errors"])
    json.dumps(ctx, allow_nan=False)


def test_a_loki_error_reply_is_recorded():
    ctx = fake_loki(bad_status=400).collect(now=NOW)
    assert len(ctx["errors"]) == 3 and all("400" in e for e in ctx["errors"])
