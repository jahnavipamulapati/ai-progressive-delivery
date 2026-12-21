"""Collects what a human would check with kubectl and the Argo CD screen: what is
running, what changed between releases, and how the last releases behaved.

Only a short list of environment variables is ever read (never secrets), and
every free-text message is scrubbed. A failed request never stops the report.
"""
import itertools
import json
from datetime import UTC, datetime, timedelta

import httpx

from incident_agent.scrub import scrub

NAMESPACE = "sample-app"
APP = "sample-app"
ARGOCD_NAMESPACE = "argocd"
REVISION_ANNOTATION = "rollout.argoproj.io/revision"
HASH_LABEL = "rollouts-pod-template-hash"
# The only environment variables that are read from the pod spec.
SELECTED_ENV = ("APP_VERSION", "ERROR_RATE", "LATENCY_MS", "LEAK_KB_PER_REQUEST", "CRASH_ON_START", "DB_PORT")
QUIET_EVENT_KINDS = ("Rollout", "AnalysisRun")


def parse_time(value: str | None) -> datetime | None:
    if not value:
        return None
    return datetime.fromisoformat(value)


def text(value: str | None, limit: int = 300) -> str:
    return scrub(value or "")[:limit]


def first_container(obj: dict) -> dict:
    return obj.get("spec", {}).get("template", {}).get("spec", {}).get("containers", [{}])[0]


def selected_env(container: dict) -> dict:
    return {e["name"]: e.get("value", "") for e in container.get("env", []) if e.get("name") in SELECTED_ENV}


def image_tag(container: dict) -> str:
    image = container.get("image", "")
    return image.rsplit(":", 1)[-1][:12] if ":" in image else image


def summarize_rollout(obj: dict) -> dict:
    status = obj.get("status", {})
    steps = obj.get("spec", {}).get("strategy", {}).get("canary", {}).get("steps", [])
    container = first_container(obj)
    return {
        "phase": status.get("phase"),
        "message": text(status.get("message")),
        "aborted": bool(status.get("abort", False)),
        "step": f"{status.get('currentStepIndex', 0)}/{len(steps)}",
        "stable_release": status.get("stableRS"),
        "current_release": status.get("currentPodHash"),
        "replicas": {k: status.get(k, 0) for k in ("replicas", "updatedReplicas", "readyReplicas", "availableReplicas")},
        "desired_image_tag": image_tag(container),
        "desired_env": selected_env(container),
    }


def changes(newer: dict, older: dict) -> list[str]:
    out = []
    if newer["image_tag"] != older["image_tag"]:
        out.append(f"image: {older['image_tag']} -> {newer['image_tag']}")
    for name in sorted(set(newer["env"]) | set(older["env"])):
        before, after = older["env"].get(name), newer["env"].get(name)
        if before != after:
            out.append(f"{name}: {before} -> {after}")
    return out


def summarize_revisions(items: list[dict], stable: str | None, current: str | None, limit: int = 5) -> list[dict]:
    revisions = []
    for rs in items:
        meta = rs.get("metadata", {})
        number = meta.get("annotations", {}).get(REVISION_ANNOTATION)
        if number is None:
            continue
        container = first_container(rs)
        release = meta.get("labels", {}).get(HASH_LABEL)
        revisions.append({
            "revision": int(number),
            "release": release,
            "image_tag": image_tag(container),
            "env": selected_env(container),
            "created": meta.get("creationTimestamp"),
            "replicas": rs.get("spec", {}).get("replicas", 0),
            "ready": rs.get("status", {}).get("readyReplicas", 0),
            "is_stable": release is not None and release == stable,
            "is_latest": release is not None and release == current,
        })
    revisions.sort(key=lambda r: r["revision"], reverse=True)
    revisions = revisions[:limit]
    for newer, older in itertools.pairwise(revisions):
        newer["changes_from_previous"] = changes(newer, older)
    if revisions:
        revisions[-1].setdefault("changes_from_previous", [])
    return revisions


def summarize_pods(items: list[dict], now: datetime) -> list[dict]:
    pods = []
    for pod in items:
        meta, status = pod.get("metadata", {}), pod.get("status", {})
        cs = (status.get("containerStatuses") or [{}])[0]
        state = cs.get("state", {})
        if "waiting" in state:
            current = state["waiting"].get("reason", "Waiting")
        elif "terminated" in state:
            current = state["terminated"].get("reason", "Terminated")
        else:
            current = "Running" if "running" in state else status.get("phase", "Unknown")
        last = cs.get("lastState", {}).get("terminated")
        created = parse_time(meta.get("creationTimestamp"))
        pods.append({
            "name": meta.get("name"),
            "release": meta.get("labels", {}).get(HASH_LABEL),
            "state": current,
            "ready": bool(cs.get("ready", False)),
            "restarts": cs.get("restartCount", 0),
            "last_termination": None if not last else {
                "reason": last.get("reason"), "exit_code": last.get("exitCode"), "at": last.get("finishedAt"),
            },
            "age_minutes": round((now - created).total_seconds() / 60) if created else None,
        })
    return sorted(pods, key=lambda p: p["name"] or "")


def summarize_events(items: list[dict], now: datetime, window: timedelta, limit: int = 25) -> list[dict]:
    events = []
    for ev in items:
        when = parse_time(ev.get("lastTimestamp") or ev.get("eventTime") or ev.get("metadata", {}).get("creationTimestamp"))
        kind = ev.get("involvedObject", {}).get("kind")
        if when is None or now - when > window:
            continue
        if ev.get("type") != "Warning" and kind not in QUIET_EVENT_KINDS:
            continue
        events.append({
            "time": when.isoformat(),
            "type": ev.get("type"),
            "reason": ev.get("reason"),
            "object": f"{kind}/{ev.get('involvedObject', {}).get('name')}",
            "message": text(ev.get("message")),
            "count": ev.get("count", 1),
        })
    return sorted(events, key=lambda e: e["time"], reverse=True)[:limit]


def summarize_analysis_runs(items: list[dict], limit: int = 3) -> list[dict]:
    runs = []
    for run in sorted(items, key=lambda r: r.get("metadata", {}).get("creationTimestamp", ""), reverse=True)[:limit]:
        status = run.get("status", {})
        runs.append({
            "name": run.get("metadata", {}).get("name"),
            "created": run.get("metadata", {}).get("creationTimestamp"),
            "phase": status.get("phase"),
            "message": text(status.get("message")),
            "metrics": [{
                "name": m.get("name"),
                "phase": m.get("phase"),
                "successful": m.get("successful", 0),
                "failed": m.get("failed", 0),
                "errors": m.get("error", 0),
                "measurements": [{"value": x.get("value"), "phase": x.get("phase")} for x in m.get("measurements", [])],
            } for m in status.get("metricResults", [])],
        })
    return runs


def summarize_argocd(obj: dict) -> dict:
    status = obj.get("status", {})
    history = status.get("history", [])[-3:]
    return {
        "sync": status.get("sync", {}).get("status"),
        "health": status.get("health", {}).get("status"),
        "deployed_commit": status.get("sync", {}).get("revision"),
        "recent_deployments": [{"commit": h.get("revision"), "deployed_at": h.get("deployedAt")} for h in reversed(history)],
    }


class Cluster:
    def __init__(self, http: httpx.Client, base_url: str):
        self.http = http
        self.base_url = base_url.rstrip("/")
        self.errors: list[str] = []

    def get(self, name: str, path: str, **params) -> dict:
        try:
            r = self.http.get(self.base_url + path, params=params)
            r.raise_for_status()
            return r.json()
        except (httpx.HTTPError, ValueError) as exc:
            self.errors.append(f"{name}: {type(exc).__name__}: {exc}")
            return {}

    def collect(self, now: datetime | None = None, window_minutes: int = 30) -> dict:
        now = now or datetime.now(UTC)
        ns, argo = f"/namespaces/{NAMESPACE}", "/apis/argoproj.io/v1alpha1"
        selector = {"labelSelector": f"app={APP}"}

        rollout_obj = self.get("rollout", f"{argo}{ns}/rollouts/{APP}")
        rollout = summarize_rollout(rollout_obj) if rollout_obj else None
        replicasets = self.get("replicasets", f"/apis/apps/v1{ns}/replicasets", **selector).get("items", [])
        pods = self.get("pods", f"/api/v1{ns}/pods", **selector).get("items", [])
        events = self.get("events", f"/api/v1{ns}/events").get("items", [])
        runs = self.get("analysisruns", f"{argo}{ns}/analysisruns").get("items", [])
        app_obj = self.get("argocd_application", f"{argo}/namespaces/{ARGOCD_NAMESPACE}/applications/{APP}")

        stable = rollout["stable_release"] if rollout else None
        current = rollout["current_release"] if rollout else None
        return {
            "source": "kubernetes",
            "collected_at": now.isoformat(),
            "rollout": rollout,
            "revisions": summarize_revisions(replicasets, stable, current),
            "pods": summarize_pods(pods, now),
            "events": summarize_events(events, now, timedelta(minutes=window_minutes)),
            "analysis_runs": summarize_analysis_runs(runs),
            "argocd": summarize_argocd(app_obj) if app_obj else None,
            "errors": self.errors,
        }


if __name__ == "__main__":
    # Quick look at the live output (uses your kubeconfig):
    #   python -m incident_agent.collectors.cluster
    from incident_agent.kube import connect

    http, base_url = connect()
    print(json.dumps(Cluster(http, base_url).collect(), indent=2, allow_nan=False))
