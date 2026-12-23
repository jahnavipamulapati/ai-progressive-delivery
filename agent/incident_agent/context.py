"""Collect and assemble evidence for an Alertmanager incident."""
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from incident_agent.collectors.cluster import Cluster
from incident_agent.collectors.github import GitHub
from incident_agent.collectors.loki import Loki
from incident_agent.collectors.prometheus import Prometheus
from incident_agent.models import AlertGroup
from incident_agent.scrub import scrub


def _scrub_value(value: Any) -> Any:
    """Recursively scrub every string in a report."""
    if isinstance(value, str):
        return scrub(value)
    if isinstance(value, dict):
        return {
            scrub(str(key)): _scrub_value(item)
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [_scrub_value(item) for item in value]
    return value


def _collect_one(
    name: str,
    factory: Callable,
    errors: list[dict],
    **kwargs: Any,
) -> dict:
    """Create, collect and clean up one source independently."""
    cleanup = None

    try:
        collector, cleanup = factory()
        result = collector.collect(**kwargs)

        if not isinstance(result, dict):
            raise TypeError("collector returned a non-dictionary result")

        for error in result.get("errors", []):
            errors.append({"source": name, "error": str(error)})

        return result

    except Exception as exc:  # noqa: BLE001 - isolate source failures
        message = f"{type(exc).__name__}: {exc}"
        errors.append({"source": name, "error": message})
        return {
            "source": name,
            "available": False,
            "errors": [message],
        }

    finally:
        if cleanup is not None:
            try:
                cleanup()
            except Exception as exc:  # noqa: BLE001 - cleanup must not stop other sources
                message = f"cleanup {type(exc).__name__}: {exc}"
                errors.append({"source": name, "error": message})


def _injected(collector: Any) -> tuple[Any, None]:
    """Return an injected collector without taking ownership of its client."""
    return collector, None


def _owned(collector: Any) -> tuple[Any, Callable]:
    """Return a collector and cleanup callback for its owned HTTP client."""
    return collector, collector.client.close


def _connect_cluster() -> tuple[Cluster, Callable]:
    """Connect to Kubernetes and return a collector with client cleanup."""
    from incident_agent.kube import connect

    kube_http, base_url = connect()
    return Cluster(kube_http, base_url), kube_http.close


def build_context(
    group: AlertGroup,
    now: datetime | None = None,
    *,
    prometheus: Any = None,
    loki: Any = None,
    cluster: Any = None,
    github: Any = None,
) -> dict:
    """Build one incident evidence bundle.

    Optional collector arguments allow isolated tests without live services.
    """
    collected_at = now or datetime.now(UTC)
    errors: list[dict] = []

    incident = {
        "status": group.status,
        "receiver": group.receiver,
        "group_key": group.groupKey,
        "group_labels": group.groupLabels,
        "common_labels": group.commonLabels,
        "common_annotations": group.commonAnnotations,
        "firing": [alert.name for alert in group.firing()],
        "alerts": [
            alert.model_dump(mode="json")
            for alert in group.alerts
        ],
    }

    evidence = {
        "prometheus": _collect_one(
            "prometheus",
            lambda: (
                _injected(prometheus)
                if prometheus is not None
                else _owned(Prometheus())
            ),
            errors,
            now=collected_at,
        ),
        "loki": _collect_one(
            "loki",
            lambda: (
                _injected(loki)
                if loki is not None
                else _owned(Loki())
            ),
            errors,
            now=collected_at,
        ),
        "kubernetes": _collect_one(
            "kubernetes",
            lambda: (
                _injected(cluster)
                if cluster is not None
                else _connect_cluster()
            ),
            errors,
            now=collected_at,
        ),
        "github": _collect_one(
            "github",
            lambda: (
                _injected(github)
                if github is not None
                else _owned(GitHub())
            ),
            errors,
            include_release_snapshot=True,
        ),
    }

    report = {
        "incident": incident,
        "collected_at": collected_at.isoformat(),
        "evidence": evidence,
        "collection_errors": errors,
    }
    return _scrub_value(report)
