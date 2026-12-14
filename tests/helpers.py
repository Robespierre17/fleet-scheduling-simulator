"""Small worlds for the scheduler tests."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from fss.types import Booking, Opportunity, Outage, RecorderSpec, Station, World

START = datetime(2027, 1, 20, tzinfo=UTC)


def station(
    station_id: str,
    *,
    network: str = "ksat",
    site_id: str = "troll",
    label: str | None = None,
    mask_deg: float = 5.0,
) -> Station:
    return Station(
        id=station_id,
        label=label or station_id,
        network=network,
        site_id=site_id,
        site_name=site_id,
        mask_deg=mask_deg,
    )


def booking(
    contact_id: str,
    *,
    group_id: str | None = None,
    satellite_id: str = "norad:99901",
    satellite_name: str = "HELIOS-1",
    provider: str = "ksat",
    network: str = "ksat",
    station_id: str = "tr-3",
    station_label: str = "Troll TR-3",
    site_id: str = "troll",
    aos: datetime | None = None,
    los: datetime | None = None,
    rate_bps: float | None = 150_000_000.0,
    elevation_deg: float | None = 40.0,
    executed: bool = False,
    received_bytes: float | None = None,
    invoices: bool = True,
    occupies: bool = True,
    payload: bool = True,
    plan_only: bool = False,
    pinned: bool = False,
    mask_deg: float = 5.0,
    band: str | None = "X",
) -> Booking:
    open_at = aos or START
    close_at = los or (open_at + timedelta(minutes=10))
    return Booking(
        contact_id=contact_id,
        group_id=group_id or contact_id,
        satellite_id=satellite_id,
        satellite_name=satellite_name,
        provider=provider,
        network=network,
        station_id=station_id,
        station_label=station_label,
        site_id=site_id,
        site_name=site_id,
        mask_deg=mask_deg,
        band=band,
        rate_bps=rate_bps,
        elevation_deg=elevation_deg,
        aos=open_at,
        los=close_at,
        original_station_id=station_id,
        original_aos=open_at,
        original_los=close_at,
        executed=executed,
        received_bytes=received_bytes,
        invoices=invoices,
        occupies=occupies,
        payload=payload,
        plan_only=plan_only,
        pinned=pinned,
        status="booked",
        change="historical" if executed else "kept",
        reason="",
    )


def world(
    stations: tuple[Station, ...] = (),
    *,
    outages: tuple[Outage, ...] = (),
    offers: tuple[Opportunity, ...] = (),
    blackouts: tuple[object, ...] = (),
    recorders: tuple[tuple[str, RecorderSpec], ...] = (),
    start: datetime | None = None,
    stop: datetime | None = None,
) -> World:
    from fss.types import Blackout

    opened = start or START
    closed = stop or (opened + timedelta(days=1))
    typed_blackouts = tuple(item for item in blackouts if isinstance(item, Blackout))
    return World(
        stations=stations,
        outages=outages,
        opportunities=(),
        offers=offers,
        blackouts=typed_blackouts,
        recorders=recorders,
        start=opened,
        stop=closed,
        operator="Helios Imaging",
        names=(("norad:99901", "HELIOS-1"), ("norad:99902", "HELIOS-2")),
    )


def offer_from(item: Booking) -> Opportunity:
    return Opportunity(
        contact_id=item.contact_id,
        group_id=item.group_id,
        satellite_id=item.satellite_id,
        satellite_name=item.satellite_name,
        provider=item.provider,
        network=item.network,
        station_id=item.station_id,
        station_label=item.station_label,
        site_id=item.site_id,
        site_name=item.site_name,
        mask_deg=item.mask_deg,
        band=item.band,
        rate_bps=item.rate_bps,
        elevation_deg=item.elevation_deg,
        aos=item.aos,
        los=item.los,
        executed=False,
        received_bytes=None,
        invoices=False,
        occupies=True,
        payload=item.payload,
        plan_only=False,
        pinned=False,
    )
