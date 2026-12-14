"""Plug-in surface for another spacecraft.

A later flight demo can submit passes without this package growing a second
scheduler. This week does not invent that demo: the Helios run passes nothing.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

Decision = Literal["offer", "require", "refuse"]


class ExternalPass(BaseModel):
    """One window from outside the gsda file."""

    model_config = ConfigDict(extra="forbid")

    satellite_id: str
    satellite_name: str
    aos: datetime
    los: datetime
    decision: Decision = "offer"
    station_id: str | None = None
    station_label: str = "external"
    site_name: str = "external"
    network: str = "external"
    provider: str = "external"
    band: str | None = "X"
    rate_bps: float | None = None
    elevation_deg: float | None = None
    note: str = ""


class ExternalMember(BaseModel):
    """A spacecraft that is not in the gsda timeline."""

    model_config = ConfigDict(extra="forbid")

    satellite_id: str
    satellite_name: str
    passes: list[ExternalPass] = Field(default_factory=list)
    # When set, the member is imaged with sire's collect model and this capacity.
    # Leave it unset to keep the member out of the Helios recorder.
    images: bool = False
    recorder_capacity_bytes: float | None = None
    imaging_rate_bps: float | None = None
    collect_seconds: float | None = None
    initial_fraction: float = 0.0
    phase_seconds: float = 0.0
