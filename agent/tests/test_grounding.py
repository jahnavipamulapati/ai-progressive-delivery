"""Tests for incident evidence cataloguing and grounding."""

import pytest

from incident_agent.grounding import (
    EvidenceGroundingError,
    build_evidence_catalog,
    ground_diagnosis,
)


@pytest.fixture
def context():
    return {
        "incident": {
            "status": "firing",
            "receiver": "slo",
            "alerts": [{"labels": {"alertname": "HighErrorRate"}}],
        },
        "evidence": {
            "prometheus": {
                "source": "prometheus",
                "snapshot": {
                    "error_ratio_5m": 0.25,
                    "requests_per_second": 0,
                    "missing_metric": None,
                },
                "errors": ["query timed out"],
            },
            "loki": {
                "source": "loki",
                "error_log_groups": [
                    {"message": "database connection failed", "count": 4}
                ],
            },
            "kubernetes": {
                "source": "kubernetes",
                "rollout": {"phase": "Degraded"},
            },
            "github": {
                "source": "github",
                "commits": [{"short_sha": "abc123"}],
            },
        },
    }


def test_catalog_contains_references_to_actual_values(context):
    catalog = build_evidence_catalog(context)

    assert catalog["prometheus.snapshot.error_ratio_5m"] == {
        "source": "prometheus",
        "value": 0.25,
    }
    assert catalog["prometheus.snapshot.requests_per_second"]["value"] == 0
    assert catalog["loki.error_log_groups[0].message"]["value"] == (
        "database connection failed"
    )
    assert catalog["kubernetes.rollout.phase"]["value"] == "Degraded"
    assert catalog["github.commits[0].short_sha"]["value"] == "abc123"
    assert catalog["incident.status"]["source"] == "alertmanager"


def test_catalog_excludes_null_and_empty_values(context):
    context["evidence"]["prometheus"]["snapshot"]["missing_text"] = "  "
    catalog = build_evidence_catalog(context)

    assert "prometheus.snapshot.missing_metric" not in catalog
    assert "prometheus.snapshot.missing_text" not in catalog


def test_catalog_skips_collector_metadata(context):
    catalog = build_evidence_catalog(context)

    assert "prometheus.source" not in catalog
    assert "prometheus.window" not in catalog


def test_grounding_uses_actual_value_not_model_observation(context):
    catalog = build_evidence_catalog(context)
    data = {
        "summary": "Error rate increased.",
        "evidence": [
            {
                "evidence_ref": "prometheus.snapshot.error_ratio_5m",
                "source": "prometheus",
                "observation": "The error rate is 99%.",
                "supports_cause": True,
            }
        ],
    }

    result = ground_diagnosis(data, catalog)

    assert result["evidence"][0]["observation"] == "0.25"
    assert result["evidence"][0]["evidence_ref"] == (
        "prometheus.snapshot.error_ratio_5m"
    )


def test_unknown_reference_is_rejected(context):
    catalog = build_evidence_catalog(context)
    data = {
        "evidence": [
            {
                "evidence_ref": "prometheus.snapshot.fabricated_metric",
                "source": "prometheus",
                "supports_cause": True,
            }
        ]
    }

    with pytest.raises(EvidenceGroundingError, match="Unknown evidence"):
        ground_diagnosis(data, catalog)


def test_source_mismatch_is_rejected(context):
    catalog = build_evidence_catalog(context)
    data = {
        "evidence": [
            {
                "evidence_ref": "prometheus.snapshot.error_ratio_5m",
                "source": "loki",
                "supports_cause": True,
            }
        ]
    }

    with pytest.raises(EvidenceGroundingError, match="source mismatch"):
        ground_diagnosis(data, catalog)


def test_empty_evidence_is_allowed(context):
    result = ground_diagnosis(
        {"summary": "Insufficient evidence.", "evidence": []},
        build_evidence_catalog(context),
    )

    assert result["evidence"] == []


def test_catalog_is_bounded():
    context = {
        "incident": {
            "alerts": [
                {"labels": {f"label_{index}": f"value_{index}" for index in range(100)}}
            ]
        },
        "evidence": {
            source: {
                f"field_{index}": f"value_{index}"
                for index in range(100)
            }
            for source in ("prometheus", "loki", "kubernetes", "github")
        },
    }

    catalog = build_evidence_catalog(context)

    assert len(catalog) <= 200
    for source in ("alertmanager", "prometheus", "loki", "kubernetes", "github"):
        assert sum(item["source"] == source for item in catalog.values()) <= 50


def test_catalog_gives_each_source_a_fair_share():
    context = {
        "incident": {
            f"field_{index}": f"value_{index}" for index in range(100)
        },
        "evidence": {
            source: {
                f"field_{index}": f"value_{index}" for index in range(100)
            }
            for source in ("prometheus", "loki", "kubernetes", "github")
        },
    }

    catalog = build_evidence_catalog(context)

    for source in ("alertmanager", "prometheus", "loki", "kubernetes", "github"):
        count = sum(item["source"] == source for item in catalog.values())
        assert count == 40


def test_top_level_collection_errors_are_available_as_evidence():
    context = {
        "incident": {},
        "evidence": {},
        "collection_errors": [
            {"source": "github", "error": "GitHub API timed out"},
            {"source": "unknown", "error": "Untrusted source"},
        ],
    }

    catalog = build_evidence_catalog(context)

    assert catalog["collection_errors[0].error"] == {
        "source": "github",
        "value": "GitHub API timed out",
    }
    assert "collection_errors[1].error" not in catalog


def test_malformed_collection_error_source_is_ignored():
    context = {
        "incident": {},
        "evidence": {},
        "collection_errors": [
            {"source": ["invalid"], "error": "Malformed source"},
        ],
    }

    catalog = build_evidence_catalog(context)

    assert catalog == {}


def test_non_list_evidence_is_rejected(context):
    with pytest.raises(EvidenceGroundingError, match="Evidence must be a list"):
        ground_diagnosis(
            {"evidence": {"unexpected": "object"}},
            build_evidence_catalog(context),
        )
