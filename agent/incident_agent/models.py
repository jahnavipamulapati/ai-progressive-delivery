"""Models for the Alertmanager webhook payload (version 4).

Alertmanager adds fields over time, so unknown fields are ignored on purpose.
"""
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class Alert(BaseModel):
    model_config = ConfigDict(extra="ignore")

    status: str
    labels: dict[str, str] = Field(default_factory=dict)
    annotations: dict[str, str] = Field(default_factory=dict)
    startsAt: datetime
    endsAt: datetime | None = None
    generatorURL: str | None = None
    fingerprint: str | None = None

    @property
    def name(self) -> str:
        return self.labels.get("alertname", "unknown")


class AlertGroup(BaseModel):
    model_config = ConfigDict(extra="ignore")

    version: str | None = None
    groupKey: str | None = None
    status: str
    receiver: str
    groupLabels: dict[str, str] = Field(default_factory=dict)
    commonLabels: dict[str, str] = Field(default_factory=dict)
    commonAnnotations: dict[str, str] = Field(default_factory=dict)
    externalURL: str | None = None
    alerts: list[Alert]

    def firing(self) -> list[Alert]:
        return [a for a in self.alerts if a.status == "firing"]
