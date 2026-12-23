"""Validated models for AI-generated incident diagnoses."""

from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from incident_agent.remediation import RemediationRequest


class Severity(StrEnum):
    """Incident severity levels."""

    CRITICAL = "critical"
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"
    UNKNOWN = "unknown"


class EvidenceItem(BaseModel):
    """One verified observation supporting or contradicting a diagnosis."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    evidence_ref: str = Field(min_length=1, max_length=300)
    source: Literal["alertmanager", "prometheus", "loki", "kubernetes", "github"]
    observation: str = Field(min_length=1, max_length=1000)
    supports_cause: bool


class IncidentDiagnosis(BaseModel):
    """Structured diagnosis returned by the LLM."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    summary: str = Field(min_length=1, max_length=2000)
    severity: Severity
    likely_cause: str = Field(min_length=1, max_length=2000)
    evidence: list[EvidenceItem] = Field(max_length=30)
    confidence: float = Field(ge=0.0, le=1.0)
    recommended_actions: list[str] = Field(max_length=10)
    proposed_remediation: RemediationRequest | None = None
    missing_information: list[str] = Field(max_length=10)
    requires_human_approval: Literal[True] = True
