"""Sample app for the AI-assisted progressive delivery project.

Endpoints:
  /health         liveness and readiness check
  /api/items      the business endpoint that faults are applied to
  /metrics        Prometheus metrics
  /admin/faults   view or change fault toggles at runtime (demo only)
"""
import asyncio
import logging
import os
import random
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import Response
from prometheus_client import (
    CONTENT_TYPE_LATEST,
    Counter,
    Gauge,
    Histogram,
    generate_latest,
)
from pydantic import BaseModel, Field

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s level=%(levelname)s msg=%(message)s",
)
log = logging.getLogger("app")

VERSION = os.getenv("APP_VERSION", "dev")
DB_HOST = os.getenv("DB_HOST", "db")
HEALTHY_DB_PORT = 5432


def faults_from_env() -> dict:
    return {
        "error_rate": float(os.getenv("ERROR_RATE", "0")),
        "latency_ms": int(os.getenv("LATENCY_MS", "0")),
        "leak_kb_per_request": int(os.getenv("LEAK_KB_PER_REQUEST", "0")),
        "db_port": int(os.getenv("DB_PORT", str(HEALTHY_DB_PORT))),
    }


FAULTS = faults_from_env()
LEAK: list = []
STATE = {"leaked_bytes": 0}

REQUESTS = Counter(
    "http_requests_total",
    "Total HTTP requests",
    ["method", "path", "status"],
)
LATENCY = Histogram(
    "http_request_duration_seconds",
    "HTTP request latency in seconds",
    ["method", "path"],
    buckets=(0.05, 0.1, 0.25, 0.5, 1, 2.5, 5),
)
LEAKED = Gauge("app_leaked_bytes", "Bytes held by the simulated memory leak")
APP_INFO = Gauge("app_info", "Running app version", ["version"])
APP_INFO.labels(version=VERSION).set(1)

# Create the series for the main endpoint at startup, at value 0. Otherwise the
# first error creates the 500 series already at 1, and rate() cannot see it.
for _status in ("200", "500"):
    REQUESTS.labels("GET", "/api/items", _status)
LATENCY.labels("GET", "/api/items")


@asynccontextmanager
async def lifespan(_: FastAPI):
    if os.getenv("CRASH_ON_START", "false").lower() == "true":
        log.error("fatal: CRASH_ON_START is set, exiting")
        raise SystemExit(1)
    log.info("app started version=%s faults=%s", VERSION, FAULTS)
    yield


app = FastAPI(title="sample-app", version=VERSION, lifespan=lifespan)


@app.middleware("http")
async def metrics_middleware(request: Request, call_next):
    if request.url.path == "/metrics":
        return await call_next(request)

    start = time.perf_counter()
    status = 500
    try:
        response = await call_next(request)
        status = response.status_code
        return response
    finally:
        route = request.scope.get("route")
        path = route.path if route else "unmatched"
        REQUESTS.labels(request.method, path, str(status)).inc()
        LATENCY.labels(request.method, path).observe(time.perf_counter() - start)


@app.get("/health")
def health():
    return {"status": "ok", "version": VERSION}


@app.get("/metrics")
def metrics():
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


def connect_to_db():
    port = FAULTS["db_port"]
    if port != HEALTHY_DB_PORT:
        raise ConnectionError(f"connection refused: {DB_HOST}:{port}")


@app.get("/api/items")
async def list_items():
    if FAULTS["latency_ms"] > 0:
        await asyncio.sleep(FAULTS["latency_ms"] / 1000)

    kb = FAULTS["leak_kb_per_request"]
    if kb > 0:
        LEAK.append(bytearray(b"\x01") * (kb * 1024))
        STATE["leaked_bytes"] += kb * 1024
        LEAKED.set(STATE["leaked_bytes"])

    try:
        connect_to_db()
    except ConnectionError as exc:
        log.error("database error: %s", exc)
        raise HTTPException(status_code=500, detail="database unavailable")

    if random.random() < FAULTS["error_rate"]:
        log.error("internal error while listing items")
        raise HTTPException(status_code=500, detail="internal error")

    return {
        "version": VERSION,
        "items": [
            {"id": 1, "name": "keyboard"},
            {"id": 2, "name": "monitor"},
            {"id": 3, "name": "mouse"},
        ],
    }


class FaultUpdate(BaseModel):
    error_rate: float | None = Field(None, ge=0, le=1)
    latency_ms: int | None = Field(None, ge=0, le=30000)
    leak_kb_per_request: int | None = Field(None, ge=0, le=10240)
    db_port: int | None = Field(None, ge=1, le=65535)


@app.get("/admin/faults")
def get_faults():
    return FAULTS


@app.post("/admin/faults")
def set_faults(update: FaultUpdate):
    FAULTS.update(update.model_dump(exclude_none=True))
    log.warning("faults changed: %s", FAULTS)
    return FAULTS


@app.post("/admin/faults/reset")
def reset_faults():
    FAULTS.update(faults_from_env())
    LEAK.clear()
    STATE["leaked_bytes"] = 0
    LEAKED.set(0)
    log.warning("faults reset: %s", FAULTS)
    return FAULTS
