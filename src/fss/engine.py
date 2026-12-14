"""Greedy plan repair: one invoice, a free dish, a shortened handover.

Each wake clones the bookings it is given and edits only rows the lead time
still allows. A second wake on the result is a no-op once the plan is stable.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from sire.assumptions import (
    NOMINAL_PLAYBACK_FRACTION,
    PAYLOAD_RATE_FLOOR_BPS,
    PLAN_PROVIDER,
    SETUP_SECONDS,
    TEARDOWN_SECONDS,
)

from fss.assumptions import (
    AWS_LEAD_S,
    AWS_X_USD_PER_MIN,
    BILLING_MINIMUM_S,
    EXTERNAL_LEAD_S,
    HANDOVER_GUARD_S,
    KSAT_LEAD_S,
    KSAT_S_USD_PER_MIN,
    KSAT_X_USD_PER_MIN,
    PLAN_LEAD_S,
    REMAINDER_MIN_S,
    SEARCH_PASSES,
    tie_rank,
)
from fss.types import Booking, Opportunity, Station, World

# Re-export the sire floor so price and payload agree with the replay.
_PAYLOAD_FLOOR = PAYLOAD_RATE_FLOOR_BPS


def baseline_bookings(world: World) -> list[Booking]:
    """What is on the books: every included opportunity, unchanged."""
    rows = [_booking(item) for item in world.opportunities]
    rows.sort(key=lambda item: (item.aos, item.contact_id))
    return rows


def replan(
    world: World,
    bookings: list[Booking],
    now: datetime,
    *,
    seed: int,
    avoid: frozenset[str] | set[str] = frozenset(),
    decline_earliest_trims: int = 0,
) -> list[Booking]:
    """Edit a copy of ``bookings`` for contacts that are still movable at ``now``."""
    current = [item.clone() for item in bookings]
    blocked = frozenset(avoid)
    for _ in range(SEARCH_PASSES):
        changed = False
        changed = _apply_blackouts(world, current, now) or changed
        changed = _one_provider(current, now, seed, blocked) or changed
        changed = _reject_mask(current, now) or changed
        changed = _clear_outages(world, current, now) or changed
        changed = _resolve_stations(world, current, now, seed) or changed
        changed = _trim_handovers(current, now, seed, decline_earliest_trims) or changed
        changed = _accept_offers(world, current, now) or changed
        if not changed:
            break
    current.sort(key=lambda item: (item.aos, item.contact_id))
    return current


def lead_seconds(provider: str) -> float:
    """How long before AOS a provider still accepts a change."""
    if provider == "aws-ground-station":
        return AWS_LEAD_S
    if provider == PLAN_PROVIDER:
        return PLAN_LEAD_S
    if provider == "external":
        return EXTERNAL_LEAD_S
    return KSAT_LEAD_S


def frozen(booking: Booking, now: datetime) -> bool:
    """True when the row can no longer be moved, shortened, or cancelled."""
    if booking.pinned or booking.status == "cancelled":
        return True
    if booking.executed and booking.los <= now:
        return True
    return booking.aos < now + timedelta(seconds=lead_seconds(booking.provider))


def invoice_usd(booking: Booking) -> float:
    """Fictional contract cost of one booking. Cancelled rows are zero."""
    if booking.status == "cancelled" or not booking.invoices:
        return 0.0
    minutes = max(duration_s(booking) / 60.0, BILLING_MINIMUM_S / 60.0)
    return minutes * _rate_usd(booking)


def savings_breakdown(baseline: list[Booking], replanned: list[Booking]) -> tuple[float, float]:
    """Dollars dropped by cancellation, then by a pro-rata shorten."""
    before = {item.contact_id: item for item in baseline}
    cancelled = 0.0
    trimmed = 0.0
    for item in replanned:
        prior = before.get(item.contact_id)
        if prior is None:
            continue
        old = invoice_usd(prior)
        new = invoice_usd(item)
        if old <= new + 1e-9:
            continue
        if item.status == "cancelled":
            cancelled += old - new
        else:
            trimmed += old - new
    return cancelled, trimmed


def duration_s(booking: Booking) -> float:
    """Scheduled seconds."""
    return max(0.0, (booking.los - booking.aos).total_seconds())


def overlap_s(left: Booking, right: Booking) -> float:
    """Seconds shared by two windows."""
    start = max(left.aos, right.aos)
    end = min(left.los, right.los)
    return max(0.0, (end - start).total_seconds())


def station_conflict_seconds(bookings: list[Booking]) -> float:
    """Open time with two spacecraft on one aperture."""
    active = _occupying(bookings)
    total = 0.0
    for index, left in enumerate(active):
        for right in active[index + 1 :]:
            if left.station_id != right.station_id:
                continue
            if left.satellite_id == right.satellite_id:
                continue
            total += overlap_s(left, right)
    return total


def handover_overlap_seconds(bookings: list[Booking]) -> float:
    """Same-spacecraft payload overlap on two apertures."""
    active = [item for item in _occupying(bookings) if item.payload]
    total = 0.0
    for index, left in enumerate(active):
        for right in active[index + 1 :]:
            if left.satellite_id != right.satellite_id or left.group_id == right.group_id:
                continue
            if left.station_id == right.station_id:
                continue
            total += overlap_s(left, right)
    return total


def dump_size(booking: Booking, bookings: list[Booking], seed: int) -> float:
    """Payload bytes this row contributes. Duplicate reports are counted once."""
    if booking.status == "cancelled" or not booking.payload or not booking.occupies:
        return 0.0
    group = [
        item
        for item in bookings
        if item.group_id == booking.group_id
        and item.payload
        and item.status != "cancelled"
        and item.occupies
    ]
    measured = [item for item in group if _has_actual(item)]
    if measured:
        best = max(item.received_bytes or 0.0 for item in measured)
        carrier = min(
            (item for item in measured if (item.received_bytes or 0.0) == best),
            key=lambda item: (item.aos, item.contact_id),
        )
        if booking.contact_id != carrier.contact_id:
            return 0.0
        return best
    if not group:
        return 0.0
    preferred = max(group, key=lambda item: (_capacity(item), _dish_key(item, seed)))
    if preferred.contact_id != booking.contact_id:
        return 0.0
    withheld = _handover_withhold(booking, bookings, seed) + _station_withhold(
        booking, bookings, seed
    )
    useful = max(0.0, duration_s(booking) - withheld)
    rate = booking.rate_bps or 0.0
    return NOMINAL_PLAYBACK_FRACTION * rate * useful / 8.0


def signature(booking: Booking) -> tuple[str, str, datetime, datetime, str]:
    """Identity of a row for change counts and idempotence checks."""
    return (booking.status, booking.station_id, booking.aos, booking.los, booking.change)


def _booking(item: Opportunity) -> Booking:
    change = "historical" if item.executed else "kept"
    return Booking(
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
        original_station_id=item.station_id,
        original_aos=item.aos,
        original_los=item.los,
        executed=item.executed,
        received_bytes=item.received_bytes,
        invoices=item.invoices,
        occupies=item.occupies,
        payload=item.payload,
        plan_only=item.plan_only,
        pinned=item.pinned,
        status="booked",
        change=change,
        reason="",
    )


def _rate_usd(booking: Booking) -> float:
    payload = booking.band == "X" or (
        booking.rate_bps is not None and booking.rate_bps >= _PAYLOAD_FLOOR
    )
    if not payload:
        return KSAT_S_USD_PER_MIN
    if booking.provider == "aws-ground-station":
        return AWS_X_USD_PER_MIN
    return KSAT_X_USD_PER_MIN


def _occupying(bookings: list[Booking]) -> list[Booking]:
    return [item for item in bookings if item.occupies and item.status != "cancelled"]


def _has_actual(booking: Booking) -> bool:
    """File bytes apply only when the replan left the window and dish alone."""
    if booking.received_bytes is None or booking.change not in {"kept", "historical"}:
        return False
    return (
        booking.station_id == booking.original_station_id
        and booking.aos == booking.original_aos
        and booking.los == booking.original_los
    )


def _capacity(booking: Booking) -> float:
    rate = booking.rate_bps or 0.0
    return rate * duration_s(booking)


def _dish_key(booking: Booking, seed: int) -> tuple[float, int]:
    """Higher sorts later. The higher key keeps the dish."""
    elevation = booking.elevation_deg if booking.elevation_deg is not None else -1.0
    return (elevation, -tie_rank(seed, booking.contact_id))


def _payload_key(booking: Booking, seed: int) -> tuple[float, float, int]:
    """Higher sorts later. The higher key keeps a handover overlap."""
    rate = booking.rate_bps or 0.0
    elevation = booking.elevation_deg if booking.elevation_deg is not None else -1.0
    return (rate, elevation, -tie_rank(seed, booking.contact_id))


def _provider_key(
    booking: Booking, seed: int, avoid: frozenset[str]
) -> tuple[int, float, float, int]:
    """Lower sorts first. The first flexible row is the one we keep."""
    avoided = 1 if booking.provider in avoid else 0
    elevation = booking.elevation_deg if booking.elevation_deg is not None else -1.0
    return (avoided, -_capacity(booking), -elevation, tie_rank(seed, booking.contact_id))


def _cancel(booking: Booking, reason: str) -> None:
    booking.status = "cancelled"
    booking.change = "cancelled"
    booking.reason = reason
    booking.occupies = False


def _move(booking: Booking, station: Station, reason: str) -> None:
    booking.station_id = station.id
    booking.station_label = station.label
    booking.site_id = station.site_id
    booking.site_name = station.site_name
    booking.mask_deg = station.mask_deg
    if booking.change != "cancelled":
        booking.change = "moved"
    booking.reason = reason


def _trim(booking: Booking, aos: datetime, los: datetime, reason: str) -> None:
    booking.aos = aos
    booking.los = los
    if booking.change not in {"moved", "cancelled"}:
        booking.change = "trimmed"
    booking.reason = reason


def _blackout(world: World, booking: Booking) -> bool:
    for item in world.blackouts:
        if item.satellite_id != booking.satellite_id:
            continue
        if booking.aos < item.end and booking.los > item.start:
            return True
    return False


def _apply_blackouts(world: World, bookings: list[Booking], now: datetime) -> bool:
    changed = False
    for booking in bookings:
        if frozen(booking, now) or booking.pinned:
            continue
        if _blackout(world, booking):
            _cancel(booking, "spacecraft refused the window")
            changed = True
    return changed


def _one_provider(
    bookings: list[Booking],
    now: datetime,
    seed: int,
    avoid: frozenset[str],
) -> bool:
    """Keep every frozen commercial row, and at most one flexible row."""
    groups: dict[str, list[Booking]] = {}
    for booking in bookings:
        if not booking.invoices or booking.plan_only or booking.status == "cancelled":
            continue
        groups.setdefault(booking.group_id, []).append(booking)
    changed = False
    for group in groups.values():
        if len(group) < 2:
            continue
        held = [item for item in group if frozen(item, now) or item.pinned]
        flexible = [item for item in group if item not in held]
        keep: set[str] = {item.contact_id for item in held}
        if not held and flexible:
            chosen = min(flexible, key=lambda item: _provider_key(item, seed, avoid))
            keep.add(chosen.contact_id)
        for item in flexible:
            if item.contact_id in keep:
                continue
            _cancel(item, "second commercial booking")
            changed = True
    return changed


def _reject_mask(bookings: list[Booking], now: datetime) -> bool:
    changed = False
    for booking in bookings:
        if frozen(booking, now) or booking.pinned or booking.status == "cancelled":
            continue
        elevation = booking.elevation_deg
        if elevation is not None and elevation < booking.mask_deg:
            _cancel(booking, "below the station mask")
            changed = True
    return changed


def _clear_outages(world: World, bookings: list[Booking], now: datetime) -> bool:
    changed = False
    for booking in list(bookings):
        if frozen(booking, now) or booking.pinned or booking.status == "cancelled":
            continue
        outage = _hit_outage(world, booking)
        if outage is None:
            continue
        if booking.plan_only or not booking.occupies:
            _cancel(booking, "plan intersects maintenance")
            changed = True
            continue
        dest = _free_sibling(world, booking, bookings)
        if dest is not None:
            _move(booking, dest, f"moved off maintenance to {dest.label}")
            changed = True
            continue
        block_start, block_end = outage
        piece = _outside(booking, block_start, block_end)
        if piece is None or (piece[1] - piece[0]).total_seconds() < REMAINDER_MIN_S:
            _cancel(booking, "maintenance")
            changed = True
            continue
        _trim(booking, piece[0], piece[1], "trimmed around maintenance")
        changed = True
    return changed


def _hit_outage(world: World, booking: Booking) -> tuple[datetime, datetime] | None:
    for outage in world.outages:
        if outage.station_id != booking.station_id:
            continue
        if booking.aos < outage.end and booking.los > outage.start:
            return (outage.start, outage.end)
    return None


def _outside(
    booking: Booking, block_start: datetime, block_end: datetime
) -> tuple[datetime, datetime] | None:
    """The longer fragment of ``booking`` that misses ``[block_start, block_end]``."""
    pieces: list[tuple[datetime, datetime]] = []
    if booking.aos < block_start:
        pieces.append((booking.aos, min(booking.los, block_start)))
    if booking.los > block_end:
        pieces.append((max(booking.aos, block_end), booking.los))
    pieces = [item for item in pieces if item[1] > item[0]]
    if not pieces:
        return None
    return max(pieces, key=lambda item: (item[1] - item[0]).total_seconds())


def _resolve_stations(world: World, bookings: list[Booking], now: datetime, seed: int) -> bool:
    changed = False
    active = _occupying(bookings)
    pairs: list[tuple[Booking, Booking]] = []
    for index, left in enumerate(active):
        for right in active[index + 1 :]:
            if left.station_id != right.station_id or left.satellite_id == right.satellite_id:
                continue
            if overlap_s(left, right) <= 0:
                continue
            pairs.append((left, right))
    pairs.sort(key=lambda item: (item[0].aos, item[0].contact_id, item[1].contact_id))
    for left, right in pairs:
        if left.status == "cancelled" or right.status == "cancelled":
            continue
        if overlap_s(left, right) <= 0 or left.station_id != right.station_id:
            continue
        loser = left if _dish_key(left, seed) < _dish_key(right, seed) else right
        if frozen(loser, now) or loser.pinned:
            continue
        dest = _free_sibling(world, loser, bookings)
        if dest is not None:
            _move(loser, dest, f"moved to {dest.label}, the other dish was free")
        else:
            _cancel(loser, "antenna conflict and no free sibling")
        changed = True
    return changed


def _free_sibling(world: World, booking: Booking, bookings: list[Booking]) -> Station | None:
    candidates = [
        station
        for station in world.stations
        if station.site_id == booking.site_id
        and station.network == booking.network
        and station.id != booking.station_id
    ]
    candidates.sort(key=lambda station: station.id)
    for station in candidates:
        if _idle(station.id, booking.aos, booking.los, bookings, booking.contact_id):
            return station
    return None


def _idle(
    station_id: str,
    start: datetime,
    end: datetime,
    bookings: list[Booking],
    ignore: str,
) -> bool:
    for other in bookings:
        if other.contact_id == ignore or not other.occupies or other.status == "cancelled":
            continue
        if other.station_id != station_id:
            continue
        if _turnaround_overlaps(start, end, other.aos, other.los):
            return False
    return True


def _turnaround_overlaps(
    left_aos: datetime,
    left_los: datetime,
    right_aos: datetime,
    right_los: datetime,
) -> bool:
    """True when either pass would steal the other's setup or teardown."""
    left_start = left_aos - timedelta(seconds=SETUP_SECONDS)
    left_end = left_los + timedelta(seconds=TEARDOWN_SECONDS)
    right_start = right_aos - timedelta(seconds=SETUP_SECONDS)
    right_end = right_los + timedelta(seconds=TEARDOWN_SECONDS)
    return left_start < right_end and right_start < left_end


def _trim_handovers(
    bookings: list[Booking], now: datetime, seed: int, decline_earliest: int
) -> bool:
    changed = False
    declined = sum(1 for item in bookings if item.change == "declined")
    active = [item for item in _occupying(bookings) if item.payload]
    pairs: list[tuple[Booking, Booking]] = []
    for index, left in enumerate(active):
        for right in active[index + 1 :]:
            if left.satellite_id != right.satellite_id or left.group_id == right.group_id:
                continue
            if left.station_id == right.station_id:
                continue
            if overlap_s(left, right) <= 0:
                continue
            pairs.append((left, right))
    pairs.sort(key=lambda item: (item[0].aos, item[0].contact_id, item[1].contact_id))
    for left, right in pairs:
        if left.status == "cancelled" or right.status == "cancelled":
            continue
        if overlap_s(left, right) <= 0:
            continue
        slower = left if _payload_key(left, seed) < _payload_key(right, seed) else right
        faster = right if slower is left else left
        if frozen(slower, now) or slower.pinned or slower.change == "declined":
            continue
        if declined < decline_earliest:
            slower.change = "declined"
            slower.reason = "provider declined the shorten"
            declined += 1
            changed = True
            continue
        guard = timedelta(seconds=HANDOVER_GUARD_S)
        piece = _outside(slower, faster.aos - guard, faster.los + guard)
        if piece is None or (piece[1] - piece[0]).total_seconds() < REMAINDER_MIN_S:
            _cancel(slower, "handover remainder below 60 s")
        else:
            _trim(
                slower,
                piece[0],
                piece[1],
                f"shortened where {faster.station_label} has the beam",
            )
        changed = True
    return changed


def _accept_offers(world: World, bookings: list[Booking], now: datetime) -> bool:
    changed = False
    known = {item.contact_id for item in bookings}
    for offer in world.offers:
        if offer.contact_id in known:
            continue
        booking = _booking(offer)
        if frozen(booking, now) and booking.aos < now:
            continue
        if _blackout(world, booking):
            continue
        if not _idle(booking.station_id, booking.aos, booking.los, bookings, booking.contact_id):
            continue
        if _satellite_busy(booking, bookings):
            continue
        booking.change = "added"
        booking.reason = "external offer accepted"
        bookings.append(booking)
        known.add(booking.contact_id)
        changed = True
    return changed


def _satellite_busy(booking: Booking, bookings: list[Booking]) -> bool:
    if not booking.payload:
        return False
    for other in bookings:
        if other.status == "cancelled" or not other.payload or not other.occupies:
            continue
        if other.satellite_id != booking.satellite_id:
            continue
        if overlap_s(booking, other) > 0:
            return True
    return False


def _station_withhold(booking: Booking, bookings: list[Booking], seed: int) -> float:
    """Seconds the higher spacecraft already has the dish. The tail still delivers."""
    withheld = 0.0
    own = _dish_key(booking, seed)
    for other in bookings:
        if other.contact_id == booking.contact_id or other.status == "cancelled":
            continue
        if not other.occupies or other.station_id != booking.station_id:
            continue
        if other.satellite_id == booking.satellite_id:
            continue
        shared = overlap_s(booking, other)
        if shared <= 0:
            continue
        if own < _dish_key(other, seed):
            withheld += shared
    return min(withheld, duration_s(booking))


def _handover_withhold(booking: Booking, bookings: list[Booking], seed: int) -> float:
    withheld = 0.0
    own = _payload_key(booking, seed)
    for other in bookings:
        if other.contact_id == booking.contact_id or other.status == "cancelled":
            continue
        if not other.payload or not other.occupies:
            continue
        if other.satellite_id != booking.satellite_id or other.group_id == booking.group_id:
            continue
        if other.station_id == booking.station_id:
            continue
        shared = overlap_s(booking, other)
        if shared <= 0:
            continue
        if own < _payload_key(other, seed):
            withheld += shared
    return min(withheld, duration_s(booking))
