"""Validated shared filters and forgiving URL parsing."""
from __future__ import annotations

import json
from datetime import date
from typing import Literal
from pydantic import BaseModel, ConfigDict, model_validator


class Filters(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    date_from: date = date(2026, 6, 8)
    date_to: date = date(2026, 10, 27)
    include_commissioning: bool = False
    location: Literal["all", "T.00", "T.10", "T.20", "T.81", "T.95"] = "all"
    min_duration_s: Literal[0, 60, 300, 3600] = 60
    selected_id: str | None = None

    @model_validator(mode="before")
    @classmethod
    def commissioning_start(cls, value):
        if isinstance(value, dict) and value.get("include_commissioning") in (True, 1, "1", "true") and "date_from" not in value:
            return {**value, "date_from": "2026-06-01"}
        return value

    @model_validator(mode="after")
    def ordered_dates(self):
        if self.date_to < self.date_from:
            raise ValueError("End date must be on or after start date.")
        return self

    def to_url(self) -> dict[str, str]:
        values = {"from": self.date_from.isoformat(), "to": self.date_to.isoformat(),
                  "commissioning": "1" if self.include_commissioning else "0",
                  "loc": self.location, "min_dur": str(self.min_duration_s)}
        if self.selected_id:
            values["incident"] = self.selected_id
        return values

    @classmethod
    def from_url(cls, params) -> tuple["Filters", list[str]]:
        mapping = {"from": "date_from", "to": "date_to", "commissioning": "include_commissioning",
                   "loc": "location", "min_dur": "min_duration_s", "incident": "selected_id"}
        values, warnings = {}, []
        for key, field in mapping.items():
            if key not in params:
                continue
            raw = params[key]
            raw = raw[-1] if isinstance(raw, (list, tuple)) else raw
            try:
                if field in ("date_from", "date_to"):
                    raw = date.fromisoformat(str(raw))
                elif field == "include_commissioning":
                    if str(raw) not in ("0", "1"):
                        raise ValueError("Use 0 or 1.")
                    raw = str(raw) == "1"
                elif field == "min_duration_s":
                    raw = int(raw)
                    if raw not in (0, 60, 300, 3600):
                        raise ValueError("Invalid duration.")
                elif field == "location" and raw not in ("all", "T.00", "T.10", "T.20", "T.81", "T.95"):
                    raise ValueError("Invalid location.")
                values[field] = raw
            except (ValueError, TypeError):
                warnings.append(f"Invalid URL value for {key}; using the default.")
        if values.get("date_from", date(2026, 6, 1) if values.get("include_commissioning") else date(2026, 6, 8)) > values.get("date_to", date(2026, 10, 27)):
            values.pop("date_from", None)
            values.pop("date_to", None)
            warnings.append("Invalid date range in URL; using the default dates.")
        return cls(**values), warnings

    @classmethod
    def from_json(cls, value: str) -> tuple["Filters", list[str]]:
        try:
            return cls.model_validate_json(value), []
        except (ValueError, TypeError):
            return cls(), ["Invalid filters JSON; using the default filters."]

    def to_json(self) -> str:
        return self.model_dump_json()
