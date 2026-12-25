"""Build a postmortem from one saved incident record. No model call is made.

Facts that collectors measured are kept apart from what the AI said, because a
postmortem that mixes the two cannot be trusted. Every number comes from the
record; anything missing is reported as not available, never guessed.

    python -m incident_agent.postmortem chaos/runs/<run>-incident.json
"""

import json
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


def parse_time(value: Any) -> datetime | None:
    if not isinstance(value, str) or value.startswith("0001-"):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def fmt(moment: datetime | None) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%d %H:%M:%SZ") if moment else "n/a"


def _evidence(incident: dict, source: str) -> dict:
    evidence = (incident.get("context") or {}).get("evidence") or {}
    value = evidence.get(source)
    return value if isinstance(value, dict) else {}


def normalise(text: str) -> str:
    """Lower-case and drop punctuation, so ERROR_RATE, errorRate and 'error rate' match."""
    return "".join(ch for ch in text.lower() if ch.isalnum() or ch == ".")


def _latest_revision(kube: dict) -> dict | None:
    revisions = kube.get("revisions") or []
    return next((r for r in revisions if r.get("is_latest")), revisions[0] if revisions else None)


def _culprit_commit(github: dict, deployed_commit: str | None) -> dict | None:
    commits = github.get("commits") or []
    for commit in commits:
        if deployed_commit and commit.get("sha") == deployed_commit:
            return commit
    return commits[0] if commits else None


def _revision_events(kube: dict, revision: int | None) -> dict[str, dict]:
    """First event of each kind for THIS revision only. The window also holds
    earlier runs of the same kind of incident, which must not be mixed in."""
    found: dict[str, dict] = {}
    if revision is None:
        return found
    tag, run_tag = f"revision {revision}", f"-{revision}-"
    for event in sorted(kube.get("events") or [], key=lambda e: e.get("time") or ""):
        reason, message, obj = event.get("reason"), event.get("message") or "", event.get("object") or ""
        if reason == "RolloutUpdated" and message.endswith(tag):
            found.setdefault("updated", event)
        elif reason == "AnalysisRunRunning" and run_tag in message:
            found.setdefault("analysis_started", event)
        elif reason == "RolloutAborted" and tag in message:
            found.setdefault("aborted", event)
        elif reason == "AnalysisRunFailed" and run_tag in obj + message:
            found.setdefault("analysis_failed", event)
    return found


def _timeline(incident: dict, commit: dict | None, kube: dict, events: dict) -> list[dict]:
    rows: list[tuple[datetime, str, str, str]] = []

    def add(moment: datetime | None, source: str, kind: str, text: str) -> None:
        if moment:
            rows.append((moment, source, kind, text))

    if commit:
        add(parse_time(commit.get("committed_at")), "github", "commit",
            f"Commit {commit.get('short_sha')} pushed to main: \"{commit.get('message')}\"")
    argocd = kube.get("argocd") or {}
    for deployment in argocd.get("recent_deployments") or []:
        if deployment.get("commit") == argocd.get("deployed_commit"):
            add(parse_time(deployment.get("deployed_at")), "kubernetes", "deployed",
                "Argo CD deployed that commit")
            break
    labels = {"updated": "Rollout started the canary", "analysis_started": "Canary analysis started",
              "aborted": "Rollout aborted by the canary analysis"}
    for key, text in labels.items():
        if key in events:
            add(parse_time(events[key].get("time")), "kubernetes", key, text)
    alerts = (incident.get("context", {}).get("incident", {}) or {}).get("alerts") or []
    if alerts:
        add(parse_time(alerts[0].get("startsAt")), "alertmanager", "alert", f"Alert {alerts[0].get('labels', {}).get('alertname')} started firing")
    add(parse_time(incident.get("receivedAt")), "agent", "received", "Incident agent received the alert and collected evidence")
    rows.sort(key=lambda r: r[0])
    return [{"time": fmt(t), "source": s, "kind": k, "event": text, "_dt": t} for t, s, k, text in rows]


def _gap(rows: list[dict], first: str, second: str) -> float | None:
    start = next((r["_dt"] for r in rows if r["kind"] == first), None)
    end = next((r["_dt"] for r in rows if r["kind"] == second), None)
    return (end - start).total_seconds() if start and end else None


def build_postmortem(incident: dict) -> dict:
    kube, github = _evidence(incident, "kubernetes"), _evidence(incident, "github")
    prom, loki = _evidence(incident, "prometheus"), _evidence(incident, "loki")
    rollout = kube.get("rollout") or {}
    revision = _latest_revision(kube)
    number = revision.get("revision") if revision else None
    argocd = kube.get("argocd") or {}
    commit = _culprit_commit(github, argocd.get("deployed_commit"))
    events = _revision_events(kube, number)
    run = next((r for r in kube.get("analysis_runs") or [] if number is not None and f"-{number}-" in (r.get("name") or "")), None)
    missing_events = []
    if "analysis_started" not in events and run and run.get("created"):
        # Kubernetes drops repeated events, but the analysis run itself keeps its creation time.
        events["analysis_started"] = {"time": run["created"]}
        missing_events.append("The canary start is taken from the analysis run's creation time, because Kubernetes recorded no event for it (events can be dropped).")
    timeline = _timeline(incident, commit, kube, events)
    alerts = (incident.get("context", {}).get("incident", {}) or {}).get("alerts") or []
    alert = alerts[0] if alerts else {}

    by_release = prom.get("by_release") or []
    canary_id, stable_id = rollout.get("current_release"), rollout.get("stable_release")
    canary = next((r for r in by_release if r.get("release") == canary_id), None)
    stable = next((r for r in by_release if r.get("release") == stable_id), None)
    share = None
    if canary and stable and (canary.get("requests_per_second") or 0) + (stable.get("requests_per_second") or 0) > 0:
        total = canary["requests_per_second"] + stable["requests_per_second"]
        share = canary["requests_per_second"] / total
    ratio_metric = next((m for m in (run or {}).get("metrics", []) if m.get("name") == "error-ratio"), None)

    diagnosis = incident.get("diagnosis") or {}
    changes = (revision or {}).get("changes_from_previous") or []
    patch = ((commit or {}).get("patch") or {}).get("changes") or []
    notes = list(missing_events)
    for name, evidence in (("prometheus", prom), ("loki", loki), ("kubernetes", kube), ("github", github)):
        for error in evidence.get("errors") or []:
            notes.append(f"{name} collector reported: {str(error)[:200]}")
    if not (incident.get("context") or {}).get("evidence"):
        notes.append("No evidence was collected for this incident.")
    first_seen = [parse_time(g.get("first_seen")) for g in loki.get("error_log_groups") or []]
    commit_time = parse_time((commit or {}).get("committed_at"))
    if commit_time and any(t and t < commit_time for t in first_seen):
        notes.append("Log error counts cover a 30 minute window that started before this release, so they include earlier incidents and are not quoted as impact.")
    if not events.get("aborted"):
        notes.append("No abort event was found for the current revision, so the abort time is not available.")

    ai_text = normalise(f"{diagnosis.get('summary', '')} {diagnosis.get('likely_cause', '')}")
    keys = [c.split(":")[0].strip() for c in changes if ":" in c]
    return {
        "incident_id": incident.get("incident_id"),
        "alert": (alert.get("labels") or {}).get("alertname") or ", ".join(incident.get("firing") or []),
        "severity_ai": diagnosis.get("severity"),
        "verified": {
            "detection": {"alert": (alert.get("labels") or {}).get("alertname"), "severity_label": (alert.get("labels") or {}).get("severity"),
                          "fired_at": fmt(parse_time(alert.get("startsAt")))},
            "timeline": [{k: v for k, v in row.items() if k != "_dt"} for row in timeline],
            "durations_seconds": {"commit_to_abort": _gap(timeline, "commit", "aborted"),
                                  "abort_to_alert": _gap(timeline, "aborted", "alert"),
                                  "alert_to_agent": _gap(timeline, "alert", "received")},
            "change": {"commit": (commit or {}).get("short_sha"), "message": (commit or {}).get("message"),
                       "git_diff": patch, "pod_spec_changes": changes, "revision": number},
            "impact": {"canary_release": canary_id, "stable_release": stable_id,
                       "canary_error_ratio": (canary or {}).get("error_ratio"), "stable_error_ratio": (stable or {}).get("error_ratio"),
                       "canary_traffic_share": share, "canary_failed_measurements": (ratio_metric or {}).get("failed"),
                       "canary_replicas_ready": (revision or {}).get("ready")},
            "state_at_collection": {"rollout_phase": rollout.get("phase"), "aborted": rollout.get("aborted"),
                                    "stable_replicas_ready": (f"{(rollout.get('replicas') or {}).get('readyReplicas')}/{(rollout.get('replicas') or {}).get('replicas')}"),
                                    "rollout_message": rollout.get("message"), "argocd_health": argocd.get("health")},
            "approval_status": incident.get("approval_status"),
            "remediation_status": incident.get("remediation_status"),
        },
        "ai": {"summary": diagnosis.get("summary"), "likely_cause": diagnosis.get("likely_cause"),
               "confidence": diagnosis.get("confidence"), "severity": diagnosis.get("severity"),
               "evidence": diagnosis.get("evidence") or [], "recommended_actions": diagnosis.get("recommended_actions") or [],
               "proposed_remediation": diagnosis.get("proposed_remediation"), "missing_information": diagnosis.get("missing_information") or [],
               "names_the_verified_change": bool(keys) and any(normalise(k) in ai_text for k in keys)},
        "notes": notes,
    }


def _seconds(value: float | None) -> str:
    return f"{value:.0f} s" if value is not None else "n/a"


def _pct(value: float | None) -> str:
    return f"{value * 100:.0f}%" if value is not None else "n/a"


def render_markdown(pm: dict) -> str:
    v, ai = pm["verified"], pm["ai"]
    imp, st, ch, dur = v["impact"], v["state_at_collection"], v["change"], v["durations_seconds"]
    out = [f"# Postmortem: {pm['alert']}", "", f"Incident `{pm['incident_id']}`. Generated from the saved incident record; no model was called to write this page.", "",
           "## Verified facts (measured by collectors)", "", "### Detection", "",
           f"- Alert **{v['detection']['alert']}** (label severity `{v['detection']['severity_label']}`) fired at {v['detection']['fired_at']}.", "",
           "### Timeline (UTC)", "", "| Time | Source | Event |", "|---|---|---|"]
    out += [f"| {r['time']} | {r['source']} | {r['event']} |" for r in v["timeline"]] or ["| n/a | | no timestamps available |"]
    out += ["", f"Commit to abort: {_seconds(dur['commit_to_abort'])}. Abort to alert firing: {_seconds(dur['abort_to_alert'])}. Alert firing to agent: {_seconds(dur['alert_to_agent'])}.", "",
            "### What changed", "", f"- Commit `{ch['commit']}`: \"{ch['message']}\"", f"- Pod spec changes for revision {ch['revision']}: {', '.join(ch['pod_spec_changes']) or 'n/a'}"]
    out += [f"- Git diff: `{line}`" for line in ch["git_diff"]]
    out += ["", "### Impact", "",
            f"- Canary release `{imp['canary_release']}` error ratio: {_pct(imp['canary_error_ratio'])}; stable release `{imp['stable_release']}`: {_pct(imp['stable_error_ratio'])}.",
            f"- Share of traffic that reached the canary (request rate by release, at collection time): about {_pct(imp['canary_traffic_share'])}. This approximates how many users were affected.",
            f"- Failed canary analysis measurements: {imp['canary_failed_measurements']}.", "",
            "### State when the evidence was collected", "",
            f"- Rollout phase `{st['rollout_phase']}`, aborted: {st['aborted']}; stable replicas ready: {st['stable_replicas_ready']}; Argo CD health `{st['argocd_health']}`.",
            f"- Rollout message: {st['rollout_message']}",
            f"- Rollback to the last known good configuration: approval `{v['approval_status']}`, remediation `{v['remediation_status']}`. The agent changed nothing in the cluster.", "",
            "## AI diagnosis (model output, not verified)", "",
            f"- Severity **{ai['severity']}**, confidence {ai['confidence']}.", f"- Summary: {ai['summary']}", f"- Likely cause: {ai['likely_cause']}",
            f"- Agrees with the verified change: **{'yes' if ai['names_the_verified_change'] else 'no'}** (the diagnosis names a setting that really changed).",
            f"- Proposed remediation: {ai['proposed_remediation']} (needs human approval).", "", "Evidence the model cited:", ""]
    out += [f"- [{e.get('source')}] `{e.get('evidence_ref')}`: {e.get('observation')} (supports cause: {e.get('supports_cause')})" for e in ai["evidence"]] or ["- none"]
    out += ["", "Suggested actions (from the model):", ""] + [f"- {a}" for a in ai["recommended_actions"]]
    if ai["missing_information"]:
        out += ["", "Information the model said was missing:", ""] + [f"- {m}" for m in ai["missing_information"]]
    out += ["", "## Data quality notes", ""] + ([f"- {n}" for n in pm["notes"]] or ["- none"])
    return "\n".join(out) + "\n"


if __name__ == "__main__":
    record = json.loads(Path(sys.argv[1]).read_text())
    result = build_postmortem(record)
    print(json.dumps(result, indent=2) if "--json" in sys.argv else render_markdown(result))
