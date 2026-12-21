import json
from datetime import UTC, datetime

import httpx

from incident_agent.collectors.cluster import Cluster

NOW = datetime(2026, 12, 21, 3, 0, tzinfo=UTC)
HASH = "rollouts-pod-template-hash"
IMAGE = "ghcr.io/example/sample-app:"
SHA_GOOD = "8ecd7172976a16907110fcde9eee912d76fe32cc"
SHA_NEW = "1111111aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"

ROLLOUT = {
    "spec": {
        "strategy": {"canary": {"steps": [{}, {}, {}, {}]}},
        "template": {"spec": {"containers": [{
            "image": IMAGE + SHA_GOOD,
            "env": [{"name": "APP_VERSION", "value": "1.0.4"}, {"name": "ERROR_RATE", "value": "1"},
                    {"name": "SECRET_TOKEN", "value": "do-not-read-me"}],
        }]}},
    },
    "status": {
        "phase": "Degraded", "abort": True, "currentStepIndex": 0,
        "message": 'RolloutAborted: Rollout aborted update to revision 5: Metric "error-ratio" assessed Failed due to failed (2) > failureLimit (1)',
        "stableRS": "f8fff8c86", "currentPodHash": "67bb6fcf4d",
        "replicas": 5, "updatedReplicas": 0, "readyReplicas": 5, "availableReplicas": 5,
    },
}


def replicaset(revision, release, tag, env, replicas=0, ready=0):
    return {
        "metadata": {"name": f"sample-app-{release}", "creationTimestamp": "2026-12-20T13:30:00Z",
                     "annotations": {"rollout.argoproj.io/revision": str(revision)},
                     "labels": {HASH: release, "app": "sample-app"}},
        "spec": {"replicas": replicas, "template": {"spec": {"containers": [{
            "image": IMAGE + tag, "env": [{"name": k, "value": v} for k, v in env.items()]}]}}},
        "status": {"readyReplicas": ready},
    }


REPLICASETS = {"items": [
    replicaset(3, "aaa333", SHA_GOOD, {"APP_VERSION": "1.0.2", "ERROR_RATE": "0"}),
    replicaset(4, "f8fff8c86", SHA_GOOD, {"APP_VERSION": "1.0.3", "ERROR_RATE": "0"}, 5, 5),
    replicaset(5, "67bb6fcf4d", SHA_GOOD, {"APP_VERSION": "1.0.4", "ERROR_RATE": "1"}),
    {"metadata": {"name": "ignored", "labels": {"app": "sample-app"}}},  # no revision annotation
]}

PODS = {"items": [
    {"metadata": {"name": "sample-app-b", "labels": {HASH: "67bb6fcf4d"}, "creationTimestamp": "2026-12-21T02:50:00Z"},
     "status": {"phase": "Running", "containerStatuses": [{
         "ready": False, "restartCount": 4, "state": {"waiting": {"reason": "CrashLoopBackOff"}},
         "lastState": {"terminated": {"reason": "OOMKilled", "exitCode": 137, "finishedAt": "2026-12-21T02:58:00Z"}}}]}},
    {"metadata": {"name": "sample-app-a", "labels": {HASH: "f8fff8c86"}, "creationTimestamp": "2026-12-21T02:00:00Z"},
     "status": {"phase": "Running", "containerStatuses": [{"ready": True, "restartCount": 0, "state": {"running": {}}}]}},
]}

EVENTS = {"items": [
    {"type": "Warning", "reason": "BackOff", "message": "Back-off restarting failed container password=hunter2",
     "involvedObject": {"kind": "Pod", "name": "sample-app-b"}, "lastTimestamp": "2026-12-21T02:57:00Z", "count": 9},
    {"type": "Normal", "reason": "Pulled", "message": "Image already present",
     "involvedObject": {"kind": "Pod", "name": "sample-app-b"}, "lastTimestamp": "2026-12-21T02:56:00Z"},
    {"type": "Normal", "reason": "RolloutAborted", "message": "Rollout aborted",
     "involvedObject": {"kind": "Rollout", "name": "sample-app"}, "lastTimestamp": "2026-12-21T02:55:00Z"},
    {"type": "Warning", "reason": "Unhealthy", "message": "too old to matter",
     "involvedObject": {"kind": "Pod", "name": "sample-app-c"}, "lastTimestamp": "2026-12-21T00:30:00Z"},
]}

ANALYSIS = {"items": [
    {"metadata": {"name": "old-run", "creationTimestamp": "2026-12-20T13:20:00Z"},
     "status": {"phase": "Successful", "metricResults": []}},
    {"metadata": {"name": "sample-app-67bb6fcf4d-5-1", "creationTimestamp": "2026-12-20T13:38:00Z"},
     "status": {"phase": "Failed", "message": 'Metric "error-ratio" assessed Failed due to failed (2) > failureLimit (1)',
                "metricResults": [{"name": "error-ratio", "phase": "Failed", "failed": 2, "measurements": [
                    {"value": "[1]", "phase": "Failed"}, {"value": "[1]", "phase": "Failed"}]},
                    {"name": "p95-latency", "phase": "Successful", "successful": 2, "measurements": [
                        {"value": "[0.0475]", "phase": "Successful"}]}]}},
]}

ARGOCD = {"status": {
    "sync": {"status": "Synced", "revision": "c6ed19a"}, "health": {"status": "Degraded"},
    "history": [{"revision": "aaa", "deployedAt": "t1"}, {"revision": "bbb", "deployedAt": "t2"},
                {"revision": "ccc", "deployedAt": "t3"}, {"revision": "ddd", "deployedAt": "t4"}],
}}

BASE = "https://k8s.test"
PATHS = {
    "/apis/argoproj.io/v1alpha1/namespaces/sample-app/rollouts/sample-app": ROLLOUT,
    "/apis/apps/v1/namespaces/sample-app/replicasets": REPLICASETS,
    "/api/v1/namespaces/sample-app/pods": PODS,
    "/api/v1/namespaces/sample-app/events": EVENTS,
    "/apis/argoproj.io/v1alpha1/namespaces/sample-app/analysisruns": ANALYSIS,
    "/apis/argoproj.io/v1alpha1/namespaces/argocd/applications/sample-app": ARGOCD,
}


def fake_cluster(paths=None, forbidden=(), unreachable=False):
    paths = PATHS if paths is None else paths

    def handler(request: httpx.Request) -> httpx.Response:
        if unreachable:
            raise httpx.ConnectError("connection refused")
        path = request.url.path
        if path in forbidden:
            return httpx.Response(403, json={"message": "forbidden"})
        if path not in paths:
            return httpx.Response(404, json={"message": "not found"})
        if path.endswith(("/replicasets", "/pods")):
            assert request.url.params["labelSelector"] == "app=sample-app"  # the loadgen pod must not be read
        return httpx.Response(200, json=paths[path])

    return Cluster(httpx.Client(transport=httpx.MockTransport(handler)), BASE)


def test_the_aborted_rollout_is_summarised():
    rollout = fake_cluster().collect(now=NOW)["rollout"]
    assert rollout["phase"] == "Degraded"
    assert rollout["aborted"] is True
    assert rollout["step"] == "0/4"
    assert rollout["stable_release"] == "f8fff8c86" and rollout["current_release"] == "67bb6fcf4d"
    assert "failureLimit (1)" in rollout["message"]


def test_each_revision_says_what_changed_from_the_one_before():
    revisions = fake_cluster().collect(now=NOW)["revisions"]
    assert [r["revision"] for r in revisions] == [5, 4, 3]
    assert revisions[0]["changes_from_previous"] == ["APP_VERSION: 1.0.3 -> 1.0.4", "ERROR_RATE: 0 -> 1"]
    assert revisions[1]["changes_from_previous"] == ["APP_VERSION: 1.0.2 -> 1.0.3"]
    assert revisions[2]["changes_from_previous"] == []  # the oldest one shown has nothing to compare with
    assert (revisions[0]["is_latest"], revisions[0]["is_stable"]) == (True, False)
    assert (revisions[1]["is_latest"], revisions[1]["is_stable"]) == (False, True)


def test_an_image_change_is_reported():
    items = {"items": [
        replicaset(1, "aaa111", "oldtag00000000000", {"APP_VERSION": "1"}),
        replicaset(2, "bbb222", "newtag11111111111", {"APP_VERSION": "1"}),
    ]}
    paths = {**PATHS, "/apis/apps/v1/namespaces/sample-app/replicasets": items}
    revisions = fake_cluster(paths).collect(now=NOW)["revisions"]
    assert revisions[0]["changes_from_previous"] == ["image: oldtag000000 -> newtag111111"]


def test_pods_show_crash_loops_and_the_reason_of_the_last_crash():
    pods = {p["name"]: p for p in fake_cluster().collect(now=NOW)["pods"]}
    bad = pods["sample-app-b"]
    assert (bad["state"], bad["ready"], bad["restarts"], bad["release"]) == ("CrashLoopBackOff", False, 4, "67bb6fcf4d")
    assert bad["last_termination"]["reason"] == "OOMKilled" and bad["last_termination"]["exit_code"] == 137
    assert bad["age_minutes"] == 10
    assert pods["sample-app-a"]["state"] == "Running" and pods["sample-app-a"]["last_termination"] is None


def test_events_keep_warnings_and_rollout_events_inside_the_window():
    events = fake_cluster().collect(now=NOW, window_minutes=30)["events"]
    assert [e["reason"] for e in events] == ["BackOff", "RolloutAborted"]  # newest first, no Pulled, no old one
    assert events[0]["count"] == 9


def test_analysis_runs_show_every_measurement():
    runs = fake_cluster().collect(now=NOW)["analysis_runs"]
    assert [r["name"] for r in runs] == ["sample-app-67bb6fcf4d-5-1", "old-run"]
    failed = runs[0]
    assert failed["phase"] == "Failed"
    error_ratio = next(m for m in failed["metrics"] if m["name"] == "error-ratio")
    assert error_ratio["failed"] == 2
    assert error_ratio["measurements"] == [{"value": "[1]", "phase": "Failed"}] * 2


def test_argocd_state_and_latest_deployments_first():
    argocd = fake_cluster().collect(now=NOW)["argocd"]
    assert (argocd["sync"], argocd["health"], argocd["deployed_commit"]) == ("Synced", "Degraded", "c6ed19a")
    assert [d["commit"] for d in argocd["recent_deployments"]] == ["ddd", "ccc", "bbb"]


def test_only_selected_environment_variables_are_read():
    context = fake_cluster().collect(now=NOW)
    blob = json.dumps(context)
    assert "SECRET_TOKEN" not in blob and "do-not-read-me" not in blob
    assert context["rollout"]["desired_env"] == {"APP_VERSION": "1.0.4", "ERROR_RATE": "1"}


def test_free_text_is_scrubbed():
    events = fake_cluster().collect(now=NOW)["events"]
    assert "hunter2" not in json.dumps(events)


def test_a_forbidden_request_is_recorded_and_the_rest_still_works():
    context = fake_cluster(forbidden={"/apis/argoproj.io/v1alpha1/namespaces/sample-app/analysisruns"}).collect(now=NOW)
    assert context["analysis_runs"] == []
    assert context["rollout"]["phase"] == "Degraded"
    assert len(context["errors"]) == 1 and context["errors"][0].startswith("analysisruns: HTTPStatusError")
    assert "403" in context["errors"][0]


def test_unreachable_cluster_is_reported_not_raised():
    context = fake_cluster(unreachable=True).collect(now=NOW)
    assert context["rollout"] is None and context["argocd"] is None and context["pods"] == []
    assert len(context["errors"]) == 6 and all("ConnectError" in e for e in context["errors"])
    json.dumps(context, allow_nan=False)


def test_a_cluster_with_nothing_deployed_gives_a_clean_report():
    paths = {p: ({} if "rollouts/" in p or "applications/" in p else {"items": []}) for p in PATHS}
    context = fake_cluster(paths).collect(now=NOW)
    assert context["rollout"] is None and context["revisions"] == [] and context["errors"] == []
