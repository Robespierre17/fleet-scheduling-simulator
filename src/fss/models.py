"""Plan comparison written by the CLI. Times serialize as UTC with a Z suffix."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, PlainSerializer

PlanName = Literal["baseline", "replanned"]


def _dump_utc(value: datetime) -> str:
    utc = value.astimezone(UTC)
    text = utc.isoformat(timespec="microseconds" if utc.microsecond else "seconds")
    return text.replace("+00:00", "Z")


UtcDateTime = Annotated[datetime, PlainSerializer(_dump_utc, return_type=str, when_used="json")]


class ApiModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Delta(ApiModel):
    """One number before and after the replan."""

    baseline: float
    replanned: float


class ChangeRow(ApiModel):
    kind: str
    text: str


class WakeRow(ApiModel):
    id: str
    at: UtcDateTime
    summary: str
    booking_changes: int


class DayRow(ApiModel):
    day: str
    label: str
    baseline_bytes: float
    replanned_bytes: float


class Mark(ApiModel):
    plan: PlanName
    satellite: str
    aos: UtcDateTime
    los: UtcDateTime
    kind: str


class FocusBar(ApiModel):
    plan: PlanName
    lane: str
    satellite: str
    aos: UtcDateTime
    los: UtcDateTime
    kind: str


class Focus(ApiModel):
    """A short window drawn large enough to read on a phone."""

    title: str
    start: UtcDateTime
    end: UtcDateTime
    lanes: list[str]
    bars: list[FocusBar]


class RecorderRow(ApiModel):
    name: str
    capacity_bytes: float
    baseline_peak: float
    replanned_peak: float
    baseline_end: float
    replanned_end: float


class Report(ApiModel):
    """Baseline bookings against the plan after every wake."""

    schema_version: Literal["1.0.0"] = "1.0.0"
    operator: str
    seed: int
    start: UtcDateTime
    stop: UtcDateTime
    delivered_bytes: Delta
    latency_seconds: Delta
    deadline_fraction: Delta
    cost_usd: Delta
    station_conflict_seconds: Delta
    handover_overlap_seconds: Delta
    recorder_free_bytes: Delta
    unrecovered_bytes: float
    accounted_loss_bytes: float
    external_passes: int
    notes: list[str]
    changes: list[ChangeRow]
    wakes: list[WakeRow]
    days: list[DayRow]
    marks: list[Mark]
    focus: Focus | None = None
    recorders: list[RecorderRow]
    assumptions: list[str]


def dump_report(report: Report) -> str:
    """JSON text. Optional nulls are omitted so the file stays stable."""
    return report.model_dump_json(indent=2, exclude_none=True) + "\n"
