"""The Helios week: two wakes, then baseline against the resulting plan."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from gsda.models import CanonicalDataset
from sire.assumptions import period_seconds
from sire.formatutil import day_label, gb, minutes_label, stamp_short
from sire.load import load_timeline
from sire.replay import build_replay

from fss.assumptions import PLAYBACK_UPLINK_ORBITS, SEED, assumption_lines
from fss.engine import (
    baseline_bookings,
    handover_overlap_seconds,
    invoice_usd,
    replan,
    signature,
    station_conflict_seconds,
)
from fss.external import ExternalMember
from fss.models import (
    ChangeRow,
    DayRow,
    Delta,
    Focus,
    FocusBar,
    Mark,
    PlanName,
    RecorderRow,
    Report,
    WakeRow,
)
from fss.playback import PlayResult, simulate
from fss.types import Booking, World
from fss.world import build_world


@dataclass(frozen=True)
class Wake:
    """One time the scheduler is allowed to look at the week again."""

    id: str
    at: datetime
    summary: str
    playback: str
    adjust_bookings: bool
    avoid_providers: tuple[str, ...] = ()


def helios_wakes() -> tuple[Wake, ...]:
    """Frame-sync review, then the Tuesday mission-ops review."""
    return (
        Wake(
            id="tr4-framesync",
            at=datetime.fromisoformat("2027-01-18T18:40:00+00:00"),
            summary=(
                "Second frame-sync hole closes on Troll TR-4. The missing bytes are "
                "not replayed. One orbit later the playback list becomes customer value first."
            ),
            playback="priority",
            adjust_bookings=False,
        ),
        Wake(
            id="ops-review",
            at=datetime.fromisoformat("2027-01-19T12:00:00+00:00"),
            summary=(
                "Mission-ops review of the open week. One commercial booking per pass, "
                "the Troll conflict moves onto the free dish, and handovers are shortened "
                "where the lead time allows. AWS is dropped where KSAT already covers the "
                "pass: the earlier no-carrier contact was a mission profile, and the KSAT "
                "window is longer."
            ),
            playback="priority",
            adjust_bookings=True,
            avoid_providers=("aws-ground-station",),
        ),
    )


def run_helios(
    dataset: CanonicalDataset | None = None,
    *,
    seed: int = SEED,
    external: tuple[ExternalMember, ...] | list[ExternalMember] = (),
    wakes: tuple[Wake, ...] | None = None,
) -> Report:
    """Baseline versus the plan after every wake. Deterministic for a given seed."""
    source = dataset if dataset is not None else load_timeline()
    world = build_world(source, external)
    chosen = wakes if wakes is not None else helios_wakes()
    baseline = baseline_bookings(world)
    replanned, wake_rows = apply_wakes(world, baseline, chosen, seed)
    priority_after = _priority_after(chosen)
    base_play = simulate(world, baseline, seed=seed, priority_after=None)
    next_play = simulate(world, replanned, seed=seed, priority_after=priority_after)
    replay = build_replay(source)
    return _report(
        world,
        baseline,
        replanned,
        base_play,
        next_play,
        wake_rows,
        seed=seed,
        lede=replay.findings[0].text,
        unrecovered=replay.headlines.physical_loss_bytes,
        accounted=replay.headlines.accounted_loss_bytes,
        external_passes=sum(len(member.passes) for member in external),
    )


def apply_wakes(
    world: World,
    bookings: list[Booking],
    wakes: tuple[Wake, ...] | list[Wake],
    seed: int,
) -> tuple[list[Booking], list[WakeRow]]:
    """Run wakes in time order. A playback-only wake does not edit bookings."""
    current = [item.clone() for item in bookings]
    avoid: set[str] = set()
    rows: list[WakeRow] = []
    for wake in sorted(wakes, key=lambda item: (item.at, item.id)):
        avoid.update(wake.avoid_providers)
        before = [item.clone() for item in current]
        if wake.adjust_bookings:
            current = replan(world, current, wake.at, seed=seed, avoid=avoid)
        rows.append(
            WakeRow(
                id=wake.id,
                at=wake.at,
                summary=wake.summary,
                booking_changes=_change_count(before, current),
            )
        )
    return current, rows


def _priority_after(wakes: tuple[Wake, ...] | list[Wake]) -> datetime | None:
    moments = [
        wake.at + timedelta(seconds=PLAYBACK_UPLINK_ORBITS * period_seconds())
        for wake in wakes
        if wake.playback == "priority"
    ]
    if not moments:
        return None
    return min(moments)


def _change_count(before: list[Booking], after: list[Booking]) -> int:
    prev = {item.contact_id: signature(item) for item in before}
    nxt = {item.contact_id: signature(item) for item in after}
    changed = sum(1 for key, value in nxt.items() if prev.get(key) != value)
    changed += sum(1 for key in prev if key not in nxt)
    return changed


def _report(
    world: World,
    baseline: list[Booking],
    replanned: list[Booking],
    base_play: PlayResult,
    next_play: PlayResult,
    wakes: list[WakeRow],
    *,
    seed: int,
    lede: str,
    unrecovered: float,
    accounted: float,
    external_passes: int,
) -> Report:
    base_days = _days(base_play)
    next_days = _days(next_play)
    labels = {station.id: station.label for station in world.stations}
    changes = _changes(replanned, labels)
    notes = _notes(
        world,
        baseline,
        replanned,
        labels,
        lede,
        unrecovered,
    )
    recorders = _recorders(base_play, next_play)
    margin = _margin_note(recorders)
    if margin:
        notes.append(margin)
    focus = _focus(baseline, replanned, labels)
    days = _day_rows(world, base_days, next_days)
    return Report(
        operator=world.operator,
        seed=seed,
        start=world.start,
        stop=world.stop,
        delivered_bytes=Delta(baseline=base_play.dumped_bytes, replanned=next_play.dumped_bytes),
        latency_seconds=Delta(
            baseline=base_play.customer_latency_s(world.stop),
            replanned=next_play.customer_latency_s(world.stop),
        ),
        deadline_fraction=Delta(
            baseline=base_play.deadline_fraction(),
            replanned=next_play.deadline_fraction(),
        ),
        cost_usd=Delta(baseline=_cost(baseline), replanned=_cost(replanned)),
        station_conflict_seconds=Delta(
            baseline=station_conflict_seconds(baseline),
            replanned=station_conflict_seconds(replanned),
        ),
        handover_overlap_seconds=Delta(
            baseline=handover_overlap_seconds(baseline),
            replanned=handover_overlap_seconds(replanned),
        ),
        recorder_free_bytes=Delta(
            baseline=_free(base_play),
            replanned=_free(next_play),
        ),
        unrecovered_bytes=unrecovered,
        accounted_loss_bytes=accounted,
        external_passes=external_passes,
        notes=notes,
        changes=changes,
        wakes=wakes,
        days=days,
        marks=_marks(baseline, replanned),
        focus=focus,
        recorders=recorders,
        assumptions=assumption_lines(),
    )


def _cost(bookings: list[Booking]) -> float:
    return sum(invoice_usd(item) for item in bookings)


def _free(play: PlayResult) -> float:
    if not play.satellites:
        return 0.0
    return min(item.capacity_bytes - item.peak_bytes for item in play.satellites)


def _days(play: PlayResult) -> dict[str, float]:
    merged: dict[str, float] = {}
    for sat in play.satellites:
        for day, amount in sat.days.items():
            merged[day] = merged.get(day, 0.0) + amount
    return merged


def _day_rows(
    world: World, baseline: dict[str, float], replanned: dict[str, float]
) -> list[DayRow]:
    rows: list[DayRow] = []
    cursor = world.start
    while cursor < world.stop:
        key = cursor.strftime("%Y-%m-%d")
        rows.append(
            DayRow(
                day=key,
                label=day_label(cursor),
                baseline_bytes=baseline.get(key, 0.0),
                replanned_bytes=replanned.get(key, 0.0),
            )
        )
        cursor += timedelta(days=1)
    return rows


def _marks(baseline: list[Booking], replanned: list[Booking]) -> list[Mark]:
    rows: list[Mark] = []
    plans: tuple[tuple[PlanName, list[Booking]], ...] = (
        ("baseline", baseline),
        ("replanned", replanned),
    )
    for plan, bookings in plans:
        for booking in bookings:
            if not booking.payload or booking.status == "cancelled":
                continue
            kind = booking.change
            if plan == "baseline" and _in_station_conflict(booking, bookings):
                kind = "conflict"
            rows.append(
                Mark(
                    plan=plan,
                    satellite=booking.satellite_name,
                    aos=booking.aos,
                    los=booking.los,
                    kind=kind,
                )
            )
    return rows


def _in_station_conflict(booking: Booking, bookings: list[Booking]) -> bool:
    for other in bookings:
        if other.contact_id == booking.contact_id or other.status == "cancelled":
            continue
        if not other.occupies or other.station_id != booking.station_id:
            continue
        if other.satellite_id == booking.satellite_id:
            continue
        if booking.aos < other.los and booking.los > other.aos:
            return True
    return False


def _changes(bookings: list[Booking], labels: dict[str, str]) -> list[ChangeRow]:
    rows: list[ChangeRow] = []
    trimmed = 0
    for booking in bookings:
        if booking.change == "moved":
            origin = labels.get(booking.original_station_id, booking.original_station_id)
            rows.append(
                ChangeRow(
                    kind="moved",
                    text=(
                        f"{booking.satellite_name} {stamp_short(booking.aos)} "
                        f"{origin} to {booking.station_label}. {booking.reason}."
                    ),
                )
            )
        elif booking.change == "cancelled" and booking.invoices:
            rows.append(
                ChangeRow(
                    kind="cancelled",
                    text=(
                        f"{booking.satellite_name} {stamp_short(booking.aos)} "
                        f"{booking.station_label}, {booking.provider}. {booking.reason}."
                    ),
                )
            )
        elif booking.change == "cancelled" and booking.plan_only:
            rows.append(
                ChangeRow(
                    kind="cancelled",
                    text=(
                        f"Operator plan {booking.satellite_name} {stamp_short(booking.aos)} "
                        f"{booking.station_label}. {booking.reason}."
                    ),
                )
            )
        elif booking.change == "trimmed":
            trimmed += 1
        elif booking.change == "added":
            rows.append(
                ChangeRow(
                    kind="added",
                    text=(
                        f"{booking.satellite_name} {stamp_short(booking.aos)} "
                        f"{booking.station_label}. {booking.reason}."
                    ),
                )
            )
    if trimmed:
        noun = "handover" if trimmed == 1 else "handovers"
        rows.append(ChangeRow(kind="trimmed", text=f"{trimmed} {noun} shortened."))
    return rows


def _notes(
    world: World,
    baseline: list[Booking],
    replanned: list[Booking],
    labels: dict[str, str],
    lede: str,
    unrecovered: float,
) -> list[str]:
    notes = [lede]
    before = station_conflict_seconds(baseline)
    after = station_conflict_seconds(replanned)
    notes.append(
        f"Station conflict {minutes_label(before)} on the booked plan, "
        f"{minutes_label(after)} after the review."
    )
    hand_before = handover_overlap_seconds(baseline)
    hand_after = handover_overlap_seconds(replanned)
    notes.append(
        f"Same-spacecraft overlap {minutes_label(hand_before)} booked, "
        f"{minutes_label(hand_after)} left inside provider lead time."
    )
    notes.append(
        f"{gb(unrecovered)} stays missing. Playback is one-shot, so the replan does not "
        "put those bytes back on the recorder."
    )
    for booking in replanned:
        if booking.change != "moved":
            continue
        origin = labels.get(booking.original_station_id, booking.original_station_id)
        notes.append(
            f"{booking.satellite_name} moves from {origin} to {booking.station_label} "
            f"at {stamp_short(booking.aos)}."
        )
    maintenance = _maintenance_note(world, replanned)
    if maintenance:
        notes.append(maintenance)
    return notes


def _maintenance_note(world: World, bookings: list[Booking]) -> str:
    for outage in world.outages:
        hits = [
            item
            for item in bookings
            if item.station_id == outage.station_id
            and item.status != "cancelled"
            and item.aos < outage.end
            and item.los > outage.start
        ]
        if not hits:
            continue
        group_ids = {item.group_id for item in hits}
        flown = any(
            item.executed and item.group_id in group_ids and item.received_bytes
            for item in bookings
        )
        if flown or any(item.executed for item in hits):
            label = hits[0].station_label
            return (
                f"{label} maintenance overlaps a contact that already flew. "
                "The incident replay reads that outage as a stale record, so it stays."
            )
    return ""


def _focus(
    baseline: list[Booking],
    replanned: list[Booking],
    labels: dict[str, str],
) -> Focus | None:
    moved = next((item for item in replanned if item.change == "moved"), None)
    if moved is None:
        return None
    start = moved.aos - timedelta(minutes=20)
    end = moved.los + timedelta(minutes=20)
    site = moved.site_id
    lanes = sorted(
        {
            labels.get(item.station_id, item.station_label)
            for plan in (baseline, replanned)
            for item in plan
            if item.site_id == site and item.occupies and item.status != "cancelled"
        }
    )
    bars: list[FocusBar] = []
    plans: tuple[tuple[PlanName, list[Booking]], ...] = (
        ("baseline", baseline),
        ("replanned", replanned),
    )
    for plan_name, plan in plans:
        for item in plan:
            if item.site_id != site or not item.occupies or item.status == "cancelled":
                continue
            if item.los <= start or item.aos >= end:
                continue
            kind = item.change
            if plan_name == "baseline" and _in_station_conflict(item, plan):
                kind = "conflict"
            bars.append(
                FocusBar(
                    plan=plan_name,
                    lane=labels.get(item.station_id, item.station_label),
                    satellite=item.satellite_name,
                    aos=item.aos,
                    los=item.los,
                    kind=kind,
                )
            )
    title = f"{moved.site_name}, {stamp_short(moved.aos)}"
    return Focus(title=title, start=start, end=end, lanes=lanes, bars=bars)


def _margin_note(rows: list[RecorderRow]) -> str:
    """Say when the rescued downlink misses the tightest point on the recorder."""
    if not rows:
        return ""
    tight = min(rows, key=lambda row: row.capacity_bytes - row.baseline_peak)
    base_free = tight.capacity_bytes - tight.baseline_peak
    next_free = tight.capacity_bytes - tight.replanned_peak
    end_delta = sum(row.baseline_end - row.replanned_end for row in rows)
    if abs(base_free - next_free) < 1_000_000:
        return (
            f"The tightest recorder margin stays {gb(base_free)} on {tight.name}. "
            f"The rescued downlink is after that peak, so the fleet ends {gb(end_delta)} emptier."
        )
    return f"Tightest free space moves from {gb(base_free)} to {gb(next_free)} on {tight.name}."


def _recorders(baseline: PlayResult, replanned: PlayResult) -> list[RecorderRow]:
    after = {item.satellite_id: item for item in replanned.satellites}
    rows: list[RecorderRow] = []
    for item in baseline.satellites:
        other = after.get(item.satellite_id)
        if other is None:
            continue
        rows.append(
            RecorderRow(
                name=item.name,
                capacity_bytes=item.capacity_bytes,
                baseline_peak=item.peak_bytes,
                replanned_peak=other.peak_bytes,
                baseline_end=item.end_bytes,
                replanned_end=other.end_bytes,
            )
        )
    return rows
