import pathlib
import subprocess
import sys
import time

import pytest
from fastapi.testclient import TestClient

import main

client = TestClient(main.app)


@pytest.fixture(autouse=True)
def reset_faults():
    client.post("/admin/faults/reset")
    yield
    client.post("/admin/faults/reset")


def test_health_ok():
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"


def test_items_ok_by_default():
    r = client.get("/api/items")
    assert r.status_code == 200
    assert len(r.json()["items"]) == 3


def test_error_rate_one_always_fails():
    client.post("/admin/faults", json={"error_rate": 1.0})
    assert all(client.get("/api/items").status_code == 500 for _ in range(5))


def test_error_rate_zero_never_fails():
    client.post("/admin/faults", json={"error_rate": 0.0})
    assert all(client.get("/api/items").status_code == 200 for _ in range(5))


def test_latency_toggle_slows_requests():
    client.post("/admin/faults", json={"latency_ms": 200})
    start = time.perf_counter()
    client.get("/api/items")
    assert time.perf_counter() - start >= 0.2


def test_memory_leak_grows():
    client.post("/admin/faults", json={"leak_kb_per_request": 100})
    for _ in range(3):
        client.get("/api/items")
    assert main.STATE["leaked_bytes"] == 3 * 100 * 1024
    assert "app_leaked_bytes 307200.0" in client.get("/metrics").text


def test_bad_db_port_breaks_items_but_not_health():
    client.post("/admin/faults", json={"db_port": 5433})
    assert client.get("/api/items").status_code == 500
    assert client.get("/health").status_code == 200


def test_metrics_record_requests_with_route_template():
    client.get("/api/items")
    body = client.get("/metrics").text
    assert 'http_requests_total{method="GET",path="/api/items",status="200"}' in body
    assert "http_request_duration_seconds_bucket" in body


def test_metrics_record_failures_as_5xx():
    client.post("/admin/faults", json={"error_rate": 1.0})
    client.get("/api/items")
    body = client.get("/metrics").text
    assert 'path="/api/items",status="500"' in body


def test_unknown_paths_do_not_explode_label_cardinality():
    client.get("/does-not-exist-123")
    body = client.get("/metrics").text
    assert "does-not-exist-123" not in body


def test_reset_restores_defaults():
    client.post("/admin/faults", json={"error_rate": 1.0, "latency_ms": 500})
    r = client.post("/admin/faults/reset")
    assert r.json()["error_rate"] == 0.0
    assert r.json()["latency_ms"] == 0


def test_invalid_fault_value_rejected():
    r = client.post("/admin/faults", json={"error_rate": 5})
    assert r.status_code == 422


def test_500_series_exists_at_startup_with_value_zero():
    # Run in a separate process, so no earlier test has touched the counters.
    app_dir = pathlib.Path(main.__file__).parent
    code = (
        "import main; from prometheus_client import generate_latest; "
        "print(generate_latest().decode())"
    )
    out = subprocess.run(
        [sys.executable, "-c", code],
        cwd=app_dir, capture_output=True, text=True, check=True,
    ).stdout
    assert 'http_requests_total{method="GET",path="/api/items",status="500"} 0.0' in out
    assert 'http_requests_total{method="GET",path="/api/items",status="200"} 0.0' in out
