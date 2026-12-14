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


class AblationCell(ApiModel):
    """One corner of booked/replanned by oldest-first/value-first."""

    plan: PlanName
    playback: Literal["fifo", "priority"]
    delivered_bytes: float
    latency_seconds: float
    unweighted_latency_seconds: float
    deadline_fraction: float


class CustomerRow(ApiModel):
    """One synthetic customer under the booked queue and the value-first queue."""

    customer_id: str
    name: str
    fifo_delivered_bytes: float
    priority_delivered_bytes: float
    replanned_delivered_bytes: float
    fifo_on_time: float
    priority_on_time: float
    replanned_on_time: float
    fifo_undelivered_bytes: float
    priority_undelivered_bytes: float
    replanned_undelivered_bytes: float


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
    unweighted_latency_seconds: Delta
    deadline_fraction: Delta
    playback_latency_seconds: Delta
    playback_unweighted_latency_seconds: Delta
    playback_deadline_fraction: Delta
    cost_usd: Delta
    cost_cancelled_usd: float
    cost_trimmed_usd: float
    rescued_pass_bytes: float
    shorten_bytes: float
    station_conflict_seconds: Delta
    handover_overlap_seconds: Delta
    recorder_free_bytes: Delta
    left_on_board_bytes: Delta
    playback_left_on_board_bytes: Delta
    unrecovered_bytes: float
    accounted_loss_bytes: float
    external_passes: int
    notes: list[str]
    ablation: list[AblationCell]
    customers: list[CustomerRow]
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
