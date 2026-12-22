"""Build and validate references to collected incident evidence."""

from typing import Any

MAX_EVIDENCE_ITEMS = 200
MAX_ITEMS_PER_SOURCE = 40
MAX_OBSERVATION_LENGTH = 1000

SOURCES = ("alertmanager", "prometheus", "loki", "kubernetes", "github")


class EvidenceGroundingError(ValueError):
    """Raised when a diagnosis references evidence that cannot be verified."""


def _source_count(catalog: dict[str, dict[str, Any]], source: str) -> int:
    return sum(item["source"] == source for item in catalog.values())


def _add_value(
    catalog: dict[str, dict[str, Any]],
    reference: str,
    source: str,
    value: Any,
) -> None:
    """Add one meaningful value while respecting catalog limits."""
    if len(catalog) >= MAX_EVIDENCE_ITEMS:
        return
    if _source_count(catalog, source) >= MAX_ITEMS_PER_SOURCE:
        return
    if value is None:
        return
    if isinstance(value, str) and not value.strip():
        return
    if not isinstance(value, (str, int, float, bool)):
        return

    catalog[reference] = {"source": source, "value": value}


def _walk(
    value: Any,
    path: str,
    source: str,
    catalog: dict[str, dict[str, Any]],
) -> None:
    """Recursively add meaningful scalar values to the evidence catalog."""
    if len(catalog) >= MAX_EVIDENCE_ITEMS:
        return
    if _source_count(catalog, source) >= MAX_ITEMS_PER_SOURCE:
        return

    if isinstance(value, dict):
        for key in sorted(value):
            if key in {"source", "window", "collected_at"}:
                continue
            _walk(value[key], f"{path}.{key}", source, catalog)

    elif isinstance(value, list):
        for index, item in enumerate(value):
            _walk(item, f"{path}[{index}]", source, catalog)

    else:
        _add_value(catalog, path, source, value)


def build_evidence_catalog(context: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Create deterministic, bounded references to collected evidence."""
    catalog: dict[str, dict[str, Any]] = {}

    incident = context.get("incident")
    if isinstance(incident, dict):
        _walk(incident, "incident", "alertmanager", catalog)

    evidence = context.get("evidence")
    if isinstance(evidence, dict):
        for source in SOURCES:
            if source == "alertmanager":
                continue

            source_data = evidence.get(source)
            if isinstance(source_data, dict):
                _walk(source_data, source, source, catalog)

    # Include top-level collector and cleanup errors as source-attributed facts.
    errors = context.get("collection_errors")
    if isinstance(errors, list):
        for index, error in enumerate(errors):
            if not isinstance(error, dict):
                continue

            source = error.get("source")
            message = error.get("error")
            if isinstance(source, str) and source in SOURCES and isinstance(message, str):
                _add_value(
                    catalog,
                    f"collection_errors[{index}].error",
                    source,
                    message,
                )

    return catalog


def ground_diagnosis(
    diagnosis_data: dict[str, Any],
    catalog: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    """Replace model-written observations with verified collected values."""
    grounded = dict(diagnosis_data)
    grounded_evidence = []

    evidence_items = diagnosis_data.get("evidence", [])
    if not isinstance(evidence_items, list):
        raise EvidenceGroundingError("Evidence must be a list")

    for item in evidence_items:
        if not isinstance(item, dict):
            raise EvidenceGroundingError("Evidence item must be an object")

        reference = item.get("evidence_ref")
        source = item.get("source")

        if not isinstance(reference, str) or reference not in catalog:
            raise EvidenceGroundingError(
                f"Unknown evidence reference: {reference!r}"
            )

        actual = catalog[reference]
        if source != actual["source"]:
            raise EvidenceGroundingError(
                f"Evidence source mismatch for {reference!r}"
            )

        observation = str(actual["value"])[:MAX_OBSERVATION_LENGTH]

        grounded_evidence.append(
            {
                "evidence_ref": reference,
                "source": actual["source"],
                "observation": observation,
                "supports_cause": item.get("supports_cause"),
            }
        )

    grounded["evidence"] = grounded_evidence
    return grounded
