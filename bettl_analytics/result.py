"""Portable JSON-safe analysis results."""
from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
import math
from typing import Any
from pydantic import BaseModel, Field


def json_safe(value):
    if isinstance(value, dict):
        return {str(k): json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_safe(v) for v in value]
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


class Column(BaseModel):
    name: str
    label_en: str
    unit: str | None = None
    format: str | None = None


class Metric(BaseModel):
    id: str
    label: str
    value: Any
    unit: str | None = None


class AnalysisResult(BaseModel):
    id: str
    title: str
    data: list[dict[str, Any]] = Field(default_factory=list)
    columns: list[Column] = Field(default_factory=list)
    headline: list[Metric] = Field(default_factory=list)
    n: int = 0
    caveats: list[str] = Field(default_factory=list)
    provenance: dict[str, Any] = Field(default_factory=dict)
    chart_hint: dict[str, Any] = Field(default_factory=dict)

    @property
    def rows(self):
        return self.data

    @property
    def analysis_id(self):
        return self.id

    def metric(self, metric_id, default=None):
        return next((m.value for m in self.headline if m.id == metric_id), default)
