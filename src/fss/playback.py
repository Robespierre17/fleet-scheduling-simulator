"""Recorder fill and customer latency.

Dump size comes from the plan. Order is oldest-first, or customer value after
the playback list could have been uplinked. Fill accounting follows sire:
imaging is integrated up to the event, then the dump is applied at AOS.
Customers receive the product at LOS.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta

from fss.assumptions import (
    CUSTOMERS,
    PRIOR_CUSTOMER_ID,
    PRIOR_DEADLINE_S,
    PRIOR_VALUE,
    customer_for_index,
)
from fss.engine import dump_size
from fss.types import Booking, RecorderSpec, World


@dataclass
class Segment:
    """One product on the recorder."""

    id: str
    satellite_id: str
    customer_id: str
    value: float
    created: datetime
    deadline: datetime
    nbytes: float
    remaining: float
    delivered_at: datetime | None = None


@dataclass
class SatResult:
    """One spacecraft after a playback simulation."""

    satellite_id: str
    name: str
    capacity_bytes: float
    dumped_bytes: float
    peak_bytes: float
    end_bytes: float
    clipped: bool
    deficits: tuple[str, ...]
    samples: tuple[tuple[datetime, float], ...]
    days: dict[str, float] = field(default_factory=dict)
    segments: tuple[Segment, ...] = ()


@dataclass
class PlayResult:
    """Fleet playback for one plan."""

    satellites: tuple[SatResult, ...]

    @property
    def dumped_bytes(self) -> float:
        return sum(item.dumped_bytes for item in self.satellites)

    def customer_latency_s(self, stop: datetime) -> float:
        """Value-weighted seconds from collect end to delivery, excluding backlog."""
        num = 0.0
        den = 0.0
        for sat in self.satellites:
            for segment in sat.segments:
                if segment.customer_id == PRIOR_CUSTOMER_ID or segment.nbytes <= 0:
                    continue
                end = segment.delivered_at if _done(segment) else stop
                if end is None:
                    end = stop
                weight = segment.value * segment.nbytes
                latency = max(0.0, (end - segment.created).total_seconds())
                num += weight * latency
                den += weight
        if den <= 0:
            return 0.0
        return num / den

    def deadline_fraction(self) -> float:
        """Value-weighted share of customer bytes that finished by their deadline."""
        num = 0.0
        den = 0.0
        for sat in self.satellites:
            for segment in sat.segments:
                if segment.customer_id == PRIOR_CUSTOMER_ID or segment.nbytes <= 0:
                    continue
                weight = segment.value * segment.nbytes
                den += weight
                if (
                    _done(segment)
                    and segment.delivered_at is not None
                    and segment.delivered_at <= segment.deadline
                ):
                    num += weight
        if den <= 0:
            return 1.0
        return num / den

    def unweighted_latency_s(self, stop: datetime) -> float:
        """Byte-weighted seconds. Customer value does not enter."""
        num = 0.0
        den = 0.0
        for sat in self.satellites:
            for segment in sat.segments:
                if segment.customer_id == PRIOR_CUSTOMER_ID or segment.nbytes <= 0:
                    continue
                end = segment.delivered_at if _done(segment) else stop
                if end is None:
                    end = stop
                latency = max(0.0, (end - segment.created).total_seconds())
                num += segment.nbytes * latency
                den += segment.nbytes
        if den <= 0:
            return 0.0
        return num / den

    def customer_bytes(self) -> dict[str, tuple[float, float, float]]:
        """Customer id to delivered bytes, on-time bytes, and bytes still aboard."""
        totals: dict[str, list[float]] = {}
        for sat in self.satellites:
            for segment in sat.segments:
                if segment.customer_id == PRIOR_CUSTOMER_ID or segment.nbytes <= 0:
                    continue
                delivered = max(0.0, segment.nbytes - segment.remaining)
                undelivered = max(0.0, segment.remaining)
                on_time = 0.0
                if (
                    _done(segment)
                    and segment.delivered_at is not None
                    and segment.delivered_at <= segment.deadline
                ):
                    on_time = segment.nbytes
                bucket = totals.setdefault(segment.customer_id, [0.0, 0.0, 0.0])
                bucket[0] += delivered
                bucket[1] += on_time
                bucket[2] += undelivered
        return {key: (value[0], value[1], value[2]) for key, value in totals.items()}

    def end_fill_bytes(self) -> float:
        """Bytes still in the recorders at the end of the week."""
        return sum(item.end_bytes for item in self.satellites)


def simulate(
    world: World,
    bookings: list[Booking],
    *,
    seed: int,
    priority_after: datetime | None,
) -> PlayResult:
    """Project every recorder in ``world`` under ``bookings``."""
    names = world.name_map()
    sizes = {item.contact_id: dump_size(item, bookings, seed) for item in bookings}
    results: list[SatResult] = []
    for satellite_id, spec in world.recorders:
        owned = [item for item in bookings if item.satellite_id == satellite_id]
        results.append(
            _one(
                satellite_id=satellite_id,
                name=names.get(satellite_id, satellite_id),
                spec=spec,
                bookings=owned,
                sizes=sizes,
                start=world.start,
                stop=world.stop,
                priority_after=priority_after,
            )
        )
    results.sort(key=lambda item: item.satellite_id)
    return PlayResult(satellites=tuple(results))


def _done(segment: Segment) -> bool:
    return segment.remaining <= 1.0 and segment.delivered_at is not None


def _one(
    *,
    satellite_id: str,
    name: str,
    spec: RecorderSpec,
    bookings: list[Booking],
    sizes: dict[str, float],
    start: datetime,
    stop: datetime,
    priority_after: datetime | None,
) -> SatResult:
    capacity = spec.capacity_bytes
    fill = min(max(capacity * spec.initial_fraction, 0.0), capacity)
    bulk = Segment(
        id=f"{satellite_id}-prior",
        satellite_id=satellite_id,
        customer_id=PRIOR_CUSTOMER_ID,
        value=PRIOR_VALUE,
        created=start,
        deadline=start + timedelta(seconds=PRIOR_DEADLINE_S),
        nbytes=fill,
        remaining=fill,
    )
    segments: list[Segment] = [bulk] if fill > 0 else []
    events = _events(satellite_id, spec, bookings, sizes, start, stop)
    imaging = False
    open_segment: Segment | None = None
    cursor = start
    peak = fill
    clipped = False
    deficits: list[str] = []
    dumped = 0.0
    days: dict[str, float] = {}
    samples: list[tuple[datetime, float]] = [(start, fill)]

    def advance(moment: datetime) -> None:
        nonlocal fill, cursor, peak, clipped, open_segment
        if moment < cursor:
            return
        elapsed = (moment - cursor).total_seconds()
        if imaging and elapsed > 0 and open_segment is not None:
            incoming = spec.imaging_rate_bps * elapsed / 8.0
            room = max(0.0, capacity - fill)
            stored = min(incoming, room)
            if incoming - stored > 1.0:
                clipped = True
            fill += stored
            open_segment.nbytes += stored
            open_segment.remaining += stored
        cursor = moment
        peak = max(peak, fill)

    for moment, kind, booking in events:
        advance(moment)
        if kind == "img_on":
            imaging = True
            index = _collect_index(moment, start, spec)
            customer = customer_for_index(index)
            open_segment = Segment(
                id=f"{satellite_id}-c{index}",
                satellite_id=satellite_id,
                customer_id=customer.id,
                value=customer.value,
                created=moment + timedelta(seconds=spec.collect_seconds),
                deadline=moment + timedelta(seconds=spec.collect_seconds + customer.deadline_s),
                nbytes=0.0,
                remaining=0.0,
            )
        elif kind == "img_off":
            imaging = False
            if open_segment is not None and open_segment.nbytes > 0:
                segments.append(open_segment)
            open_segment = None
        elif booking is not None:
            budget = sizes.get(booking.contact_id, 0.0)
            if booking.executed and budget > fill + 1.0:
                deficits.append(booking.contact_id)
            take = min(budget, fill)
            if take > 0:
                pool = list(segments)
                if open_segment is not None and open_segment.remaining > 0:
                    pool.append(open_segment)
                _drain(pool, take, moment, booking.los, priority_after)
                fill = max(0.0, fill - take)
                dumped += take
                day = booking.los.strftime("%Y-%m-%d")
                days[day] = days.get(day, 0.0) + take
            peak = max(peak, fill)
        samples.append((moment, fill))
    advance(stop)
    if open_segment is not None and open_segment.nbytes > 0:
        segments.append(open_segment)
    samples.append((stop, fill))
    return SatResult(
        satellite_id=satellite_id,
        name=name,
        capacity_bytes=capacity,
        dumped_bytes=dumped,
        peak_bytes=peak,
        end_bytes=fill,
        clipped=clipped,
        deficits=tuple(deficits),
        samples=tuple(samples),
        days=days,
        segments=tuple(segments),
    )


def _events(
    satellite_id: str,
    spec: RecorderSpec,
    bookings: list[Booking],
    sizes: dict[str, float],
    start: datetime,
    stop: datetime,
) -> list[tuple[datetime, str, Booking | None]]:
    """img_off, then dump, then img_on, matching sire's event order."""
    events: list[tuple[datetime, int, str, Booking | None]] = []
    collect_at = start + timedelta(seconds=spec.phase_seconds)
    index = 0
    while collect_at < stop:
        events.append((collect_at, 2, "img_on", None))
        off = collect_at + timedelta(seconds=spec.collect_seconds)
        if off < stop:
            events.append((off, 0, "img_off", None))
        index += 1
        collect_at = start + timedelta(seconds=spec.phase_seconds + index * spec.orbit_period_s)
    for booking in bookings:
        if sizes.get(booking.contact_id, 0.0) <= 0:
            continue
        if start <= booking.aos < stop:
            events.append((booking.aos, 1, "dump", booking))
    events.sort(
        key=lambda item: (
            item[0],
            item[1],
            item[3].contact_id if item[3] is not None else satellite_id,
        )
    )
    return [(moment, kind, booking) for moment, _order, kind, booking in events]


def _collect_index(moment: datetime, start: datetime, spec: RecorderSpec) -> int:
    period = spec.orbit_period_s
    if period <= 0:
        return 0
    offset = (moment - start).total_seconds() - spec.phase_seconds
    return max(0, int(offset / period + 1e-6))


def _drain(
    segments: list[Segment],
    budget: float,
    moment: datetime,
    delivered: datetime,
    priority_after: datetime | None,
) -> None:
    priority = priority_after is not None and moment >= priority_after
    order = sorted(segments, key=lambda item: _order_key(item, moment, priority))
    left = budget
    for segment in order:
        if left <= 0:
            break
        if segment.remaining <= 0:
            continue
        take = min(segment.remaining, left)
        segment.remaining -= take
        left -= take
        if segment.remaining <= 1.0:
            segment.remaining = 0.0
            segment.delivered_at = delivered


def _order_key(
    segment: Segment, moment: datetime, priority: bool
) -> tuple[float, float, datetime, str]:
    if not priority:
        return (0.0, 0.0, segment.created, segment.id)
    slack = (segment.deadline - moment).total_seconds()
    return (-segment.value, slack, segment.created, segment.id)


def customer_names() -> tuple[str, ...]:
    """Display names, in rotation order. Tests use this to stay aligned."""
    return tuple(item.name for item in CUSTOMERS)
