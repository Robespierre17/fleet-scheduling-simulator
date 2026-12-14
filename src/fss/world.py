"""Build a planning world from a gsda timeline, plus any external passes."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from gsda.models import CanonicalDataset, GroundStation
from gsda.sites import resolve_site
from sire.assumptions import (
    COLLECT_SECONDS,
    IMAGING_RATE_BPS,
    INITIAL_FILL_FRACTION,
    PHASE_DEG_BY_NAME,
    PLAN_PROVIDER,
    SSR_CAPACITY_BYTES,
    period_seconds,
)
from sire.facts import Member, PassGroup, build_groups, timeline_span

from fss.external import ExternalMember, ExternalPass
from fss.types import (
    Blackout,
    Opportunity,
    Outage,
    RecorderSpec,
    Station,
    World,
)

_SKIP = frozenset({"cancelled", "failed_to_schedule"})
_EXECUTED = frozenset({"completed", "partial", "failed"})
_DEFAULT_MASK_DEG = 5.0


def helios_recorder(name: str) -> RecorderSpec:
    """sire's recorder, phased the same way as the replay."""
    phase = PHASE_DEG_BY_NAME.get(name, 0.0) / 360.0 * period_seconds()
    return RecorderSpec(
        capacity_bytes=float(SSR_CAPACITY_BYTES),
        imaging_rate_bps=float(IMAGING_RATE_BPS),
        collect_seconds=COLLECT_SECONDS,
        initial_fraction=INITIAL_FILL_FRACTION,
        phase_seconds=phase,
        orbit_period_s=period_seconds(),
    )


def build_world(
    dataset: CanonicalDataset,
    external: tuple[ExternalMember, ...] | list[ExternalMember] = (),
) -> World:
    """Adapt ``dataset`` into opportunities. External members are appended."""
    groups = build_groups(dataset)
    station_map = {station.id: station for station in dataset.ground_stations}
    stations = tuple(_station(station) for station in dataset.ground_stations)
    by_id = {station.id: station for station in stations}
    rows: list[Opportunity] = []
    for group in groups:
        rows.extend(_group_opportunities(group, station_map, by_id))
    offers: list[Opportunity] = []
    blackouts: list[Blackout] = []
    names = {satellite.id: satellite.name for satellite in dataset.satellites}
    recorders: list[tuple[str, RecorderSpec]] = [
        (satellite.id, helios_recorder(satellite.name)) for satellite in dataset.satellites
    ]
    extra_stations = list(stations)
    for member in external:
        names[member.satellite_id] = member.satellite_name
        if member.images and member.recorder_capacity_bytes is not None:
            recorders.append((member.satellite_id, _external_recorder(member)))
        for item in member.passes:
            _add_external(item, rows, offers, blackouts, extra_stations)
    span = timeline_span(dataset)
    start, stop = _span(span, rows, offers, blackouts)
    operator = next(
        (satellite.operator for satellite in dataset.satellites if satellite.operator),
        "Helios Imaging",
    )
    return World(
        stations=tuple(extra_stations),
        outages=tuple(_outages(dataset)),
        opportunities=tuple(rows),
        offers=tuple(offers),
        blackouts=tuple(blackouts),
        recorders=tuple(recorders),
        start=start,
        stop=stop,
        operator=operator or "Helios Imaging",
        names=tuple(sorted(names.items())),
    )


def _group_opportunities(
    group: PassGroup,
    station_map: dict[str, GroundStation],
    by_id: dict[str, Station],
) -> list[Opportunity]:
    elevations = [member.elevation for member in group.members if member.elevation is not None]
    known = max(elevations) if elevations else None
    rows: list[Opportunity] = []
    for member in group.members:
        if member.status in _SKIP:
            continue
        station = by_id.get(member.station_id)
        raw = station_map.get(member.station_id)
        if station is None or raw is None:
            continue
        plan_only = member.provider == PLAN_PROVIDER
        elevation = member.elevation
        if elevation is None and plan_only:
            elevation = known
        rows.append(_from_member(group, member, station, raw.network, plan_only, elevation))
    return rows


def _from_member(
    group: PassGroup,
    member: Member,
    station: Station,
    network: str,
    plan_only: bool,
    elevation: float | None,
) -> Opportunity:
    received: float | None
    if member.volume_bytes is None:
        received = 0.0 if member.status == "failed" else None
    else:
        received = float(member.volume_bytes)
    return Opportunity(
        contact_id=member.contact_id,
        group_id=group.group_id,
        satellite_id=group.satellite_id,
        satellite_name=group.satellite_name,
        provider=member.provider,
        network=network,
        station_id=station.id,
        station_label=station.label,
        site_id=station.site_id,
        site_name=station.site_name,
        mask_deg=station.mask_deg,
        band=member.band,
        rate_bps=member.rate_bps,
        elevation_deg=elevation,
        aos=member.aos,
        los=member.los,
        executed=member.status in _EXECUTED,
        received_bytes=received,
        invoices=not plan_only,
        occupies=not plan_only,
        payload=member.payload,
        plan_only=plan_only,
        pinned=False,
    )


def _station(station: GroundStation) -> Station:
    site = resolve_site(station)
    if station.antenna:
        place = site.name if site is not None else station.name
        label = f"{place} {station.antenna}"
    else:
        label = station.name
    mask = site.min_elevation_deg if site is not None else _DEFAULT_MASK_DEG
    site_id = site.id if site is not None else station.id
    site_name = site.name if site is not None else station.name
    return Station(
        id=station.id,
        label=label,
        network=station.network,
        site_id=site_id,
        site_name=site_name,
        mask_deg=mask,
    )


def _outages(dataset: CanonicalDataset) -> list[Outage]:
    return [
        Outage(
            id=outage.id,
            station_id=outage.ground_station_id,
            start=outage.start,
            end=outage.end,
            reason=outage.reason or "",
        )
        for outage in dataset.station_outages
    ]


def _external_recorder(member: ExternalMember) -> RecorderSpec:
    capacity = member.recorder_capacity_bytes
    if capacity is None:
        capacity = float(SSR_CAPACITY_BYTES)
    return RecorderSpec(
        capacity_bytes=capacity,
        imaging_rate_bps=member.imaging_rate_bps or float(IMAGING_RATE_BPS),
        collect_seconds=member.collect_seconds or COLLECT_SECONDS,
        initial_fraction=member.initial_fraction,
        phase_seconds=member.phase_seconds,
        orbit_period_s=period_seconds(),
    )


def _add_external(
    item: ExternalPass,
    rows: list[Opportunity],
    offers: list[Opportunity],
    blackouts: list[Blackout],
    stations: list[Station],
) -> None:
    if item.decision == "refuse":
        blackouts.append(
            Blackout(
                satellite_id=item.satellite_id,
                start=item.aos,
                end=item.los,
                note=item.note,
            )
        )
        return
    station_id = item.station_id or f"external:{item.satellite_id}"
    if not any(station.id == station_id for station in stations):
        stations.append(
            Station(
                id=station_id,
                label=item.station_label,
                network=item.network,
                site_id=f"site:{station_id}",
                site_name=item.site_name,
                mask_deg=_DEFAULT_MASK_DEG,
            )
        )
    station = next(station for station in stations if station.id == station_id)
    opportunity = Opportunity(
        contact_id=f"external:{item.satellite_id}:{item.aos.strftime('%Y%m%dT%H%M%SZ')}",
        group_id=f"external:{item.satellite_id}:{item.aos.strftime('%Y%m%dT%H%M%SZ')}",
        satellite_id=item.satellite_id,
        satellite_name=item.satellite_name,
        provider=item.provider,
        network=station.network,
        station_id=station.id,
        station_label=station.label,
        site_id=station.site_id,
        site_name=station.site_name,
        mask_deg=station.mask_deg,
        band=item.band,
        rate_bps=item.rate_bps,
        elevation_deg=item.elevation_deg,
        aos=item.aos,
        los=item.los,
        executed=False,
        received_bytes=None,
        invoices=False,
        occupies=True,
        payload=item.rate_bps is not None and item.rate_bps >= 10_000_000,
        plan_only=False,
        pinned=item.decision == "require",
    )
    if item.decision == "offer":
        offers.append(opportunity)
    else:
        rows.append(opportunity)


def _span(
    span: tuple[datetime, datetime] | None,
    rows: list[Opportunity],
    offers: list[Opportunity],
    blackouts: list[Blackout],
) -> tuple[datetime, datetime]:
    """Use the gsda span. Extend it only for an external window that falls outside."""
    if span is None:
        start = datetime(2027, 1, 18, tzinfo=UTC)
        stop = start + timedelta(days=7)
    else:
        start, stop = span
    extra: list[datetime] = []
    for item in (*rows, *offers):
        if item.contact_id.startswith("external:"):
            extra.extend((item.aos, item.los))
    for blackout in blackouts:
        extra.extend((blackout.start, blackout.end))
    if not extra:
        return start, stop
    first = min(extra).astimezone(UTC)
    last = max(extra).astimezone(UTC)
    if first < start:
        start = first.replace(hour=0, minute=0, second=0, microsecond=0)
    end = last.replace(hour=0, minute=0, second=0, microsecond=0)
    if end <= last:
        end += timedelta(days=1)
    if end > stop:
        stop = end
    return start, stop
