"""Scheduler types. The gsda dataset is adapted into these before search."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime


@dataclass(frozen=True)
class Station:
    """One aperture. Sibling moves stay on the same network and site."""

    id: str
    label: str
    network: str
    site_id: str
    site_name: str
    mask_deg: float


@dataclass(frozen=True)
class Outage:
    """A station outage from the canonical timeline."""

    id: str
    station_id: str
    start: datetime
    end: datetime
    reason: str


@dataclass(frozen=True)
class Blackout:
    """An external spacecraft refusal. No dump is planned inside the window."""

    satellite_id: str
    start: datetime
    end: datetime
    note: str


@dataclass(frozen=True)
class RecorderSpec:
    """Per-spacecraft recorder. Helios uses sire's numbers."""

    capacity_bytes: float
    imaging_rate_bps: float
    collect_seconds: float
    initial_fraction: float
    phase_seconds: float
    orbit_period_s: float


@dataclass(frozen=True)
class Opportunity:
    """One provider row, or one external pass, that the search may keep."""

    contact_id: str
    group_id: str
    satellite_id: str
    satellite_name: str
    provider: str
    network: str
    station_id: str
    station_label: str
    site_id: str
    site_name: str
    mask_deg: float
    band: str | None
    rate_bps: float | None
    elevation_deg: float | None
    aos: datetime
    los: datetime
    executed: bool
    received_bytes: float | None
    invoices: bool
    occupies: bool
    payload: bool
    plan_only: bool
    pinned: bool


@dataclass
class Booking:
    """A row in a plan. Search mutates a copy; the baseline is left alone."""

    contact_id: str
    group_id: str
    satellite_id: str
    satellite_name: str
    provider: str
    network: str
    station_id: str
    station_label: str
    site_id: str
    site_name: str
    mask_deg: float
    band: str | None
    rate_bps: float | None
    elevation_deg: float | None
    aos: datetime
    los: datetime
    original_station_id: str
    original_aos: datetime
    original_los: datetime
    executed: bool
    received_bytes: float | None
    invoices: bool
    occupies: bool
    payload: bool
    plan_only: bool
    pinned: bool
    status: str
    change: str
    reason: str

    def clone(self) -> Booking:
        """A shallow copy. Every field is immutable."""
        return replace(self)


@dataclass(frozen=True)
class World:
    """Fleet, apertures, and candidate passes for one planning run."""

    stations: tuple[Station, ...]
    outages: tuple[Outage, ...]
    opportunities: tuple[Opportunity, ...]
    offers: tuple[Opportunity, ...]
    blackouts: tuple[Blackout, ...]
    recorders: tuple[tuple[str, RecorderSpec], ...]
    start: datetime
    stop: datetime
    operator: str
    names: tuple[tuple[str, str], ...]

    def recorder_map(self) -> dict[str, RecorderSpec]:
        """Satellite id to recorder spec."""
        return dict(self.recorders)

    def name_map(self) -> dict[str, str]:
        """Satellite id to display name."""
        return dict(self.names)
