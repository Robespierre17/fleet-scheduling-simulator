"""The Helios week: two wakes, then baseline against the resulting plan."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal

from gsda.models import CanonicalDataset
from sire.assumptions import period_seconds
from sire.formatutil import day_label, gb, minutes_label, stamp_short
from sire.load import load_timeline
from sire.replay import build_replay

from fss.assumptions import (
    CUSTOMERS,
    PLAYBACK_UPLINK_ORBITS,
    PROVIDER_DECLINED_TRIMS,
    SEED,
    assumption_lines,
)
from fss.engine import (
    baseline_bookings,
    dump_size,
    handover_overlap_seconds,
    invoice_usd,
    replan,
    savings_breakdown,
    signature,
    station_conflict_seconds,
)
from fss.external import ExternalMember
from fss.models import (
    AblationCell,
    ChangeRow,
    CustomerRow,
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
    decline_earliest_trims: int = 0


def helios_wakes(ops_at: datetime | None = None) -> tuple[Wake, ...]:
    """Frame-sync review, then the booking review. ``ops_at`` replaces Tuesday noon."""
    review_at = ops_at or datetime.fromisoformat("2027-01-19T12:00:00+00:00")
    return (
        Wake(
            id="tr4-framesync",
            at=datetime.fromisoformat("2027-01-18T18:40:00+00:00"),
            summary=(
                "Second frame-sync hole closes on Troll TR-4. The missing bytes are "
                "not replayed. One orbit later a value-first list can be on board. "
                "That list is a counterfactual: it re-labels products inside passes "
                "the file already shows as completed, and the byte counts stay the file's."
            ),
            playback="priority",
            adjust_bookings=False,
        ),
        Wake(
            id="ops-review",
            at=review_at,
            summary=(
                "Booking review. One commercial booking per pass, the Troll conflict "
                "moves onto the free dish when the lead time allows, and handovers are "
                "shortened with a repoint gap. The provider must accept each change. "
                "The earliest shorten is declined. AWS is dropped where the KSAT window "
                "is longer. The earlier no-carrier pass is context, not a second rule."
            ),
            playback="priority",
            adjust_bookings=True,
            decline_earliest_trims=PROVIDER_DECLINED_TRIMS,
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
    plays = {
        ("baseline", "fifo"): simulate(world, baseline, seed=seed, priority_after=None),
        ("baseline", "priority"): simulate(
            world, baseline, seed=seed, priority_after=priority_after
        ),
        ("replanned", "fifo"): simulate(world, replanned, seed=seed, priority_after=None),
        ("replanned", "priority"): simulate(
            world, replanned, seed=seed, priority_after=priority_after
        ),
    }
    replay = build_replay(source)
    return _report(
        world,
        baseline,
        replanned,
        plays,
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
            current = replan(
                world,
                current,
                wake.at,
                seed=seed,
                avoid=avoid,
                decline_earliest_trims=wake.decline_earliest_trims,
            )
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
    plays: dict[tuple[str, str], PlayResult],
    wakes: list[WakeRow],
    *,
    seed: int,
    lede: str,
    unrecovered: float,
    accounted: float,
    external_passes: int,
) -> Report:
    booked = plays[("baseline", "priority")]
    planned = plays[("replanned", "priority")]
    booked_fifo = plays[("baseline", "fifo")]
    base_days = _days(booked)
    next_days = _days(planned)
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
    recorders = _recorders(booked, planned)
    margin = _margin_note(recorders)
    if margin:
        notes.append(margin)
    cancelled, trimmed = savings_breakdown(baseline, replanned)
    rescued, shorten = _byte_split(baseline, replanned, seed)
    focus = _focus(baseline, replanned, labels)
    days = _day_rows(world, base_days, next_days)
    return Report(
        operator=world.operator,
        seed=seed,
        start=world.start,
        stop=world.stop,
        delivered_bytes=Delta(baseline=booked.dumped_bytes, replanned=planned.dumped_bytes),
        latency_seconds=Delta(
            baseline=booked.customer_latency_s(world.stop),
            replanned=planned.customer_latency_s(world.stop),
        ),
        unweighted_latency_seconds=Delta(
            baseline=booked.unweighted_latency_s(world.stop),
            replanned=planned.unweighted_latency_s(world.stop),
        ),
        deadline_fraction=Delta(
            baseline=booked.deadline_fraction(),
            replanned=planned.deadline_fraction(),
        ),
        playback_latency_seconds=Delta(
            baseline=booked_fifo.customer_latency_s(world.stop),
            replanned=booked.customer_latency_s(world.stop),
        ),
        playback_unweighted_latency_seconds=Delta(
            baseline=booked_fifo.unweighted_latency_s(world.stop),
            replanned=booked.unweighted_latency_s(world.stop),
        ),
        playback_deadline_fraction=Delta(
            baseline=booked_fifo.deadline_fraction(),
            replanned=booked.deadline_fraction(),
        ),
        cost_usd=Delta(baseline=_cost(baseline), replanned=_cost(replanned)),
        cost_cancelled_usd=cancelled,
        cost_trimmed_usd=trimmed,
        rescued_pass_bytes=rescued,
        shorten_bytes=shorten,
        station_conflict_seconds=Delta(
            baseline=station_conflict_seconds(baseline),
            replanned=station_conflict_seconds(replanned),
        ),
        handover_overlap_seconds=Delta(
            baseline=handover_overlap_seconds(baseline),
            replanned=handover_overlap_seconds(replanned),
        ),
        recorder_free_bytes=Delta(
            baseline=_free(booked),
            replanned=_free(planned),
        ),
        left_on_board_bytes=Delta(
            baseline=booked.end_fill_bytes(),
            replanned=planned.end_fill_bytes(),
        ),
        playback_left_on_board_bytes=Delta(
            baseline=booked_fifo.end_fill_bytes(),
            replanned=booked.end_fill_bytes(),
        ),
        unrecovered_bytes=unrecovered,
        accounted_loss_bytes=accounted,
        external_passes=external_passes,
        notes=notes,
        ablation=_ablation(plays, world.stop),
        customers=_customers(plays),
        changes=changes,
        wakes=wakes,
        days=days,
        marks=_marks(baseline, replanned),
        focus=focus,
        recorders=recorders,
        assumptions=assumption_lines(),
    )


def _byte_split(
    baseline: list[Booking], replanned: list[Booking], seed: int
) -> tuple[float, float]:
    """Bytes gained by moves, and bytes given up by shortens, versus the booked plan."""
    before = {item.contact_id: item for item in baseline}
    rescued = 0.0
    shorten = 0.0
    for item in replanned:
        prior = before.get(item.contact_id)
        if prior is None:
            continue
        delta = dump_size(item, replanned, seed) - dump_size(prior, baseline, seed)
        if delta > 0:
            rescued += delta
        elif delta < 0:
            shorten += -delta
    return rescued, shorten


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
        elif booking.change == "declined":
            rows.append(
                ChangeRow(
                    kind="declined",
                    text=(
                        f"{booking.satellite_name} {stamp_short(booking.aos)} "
                        f"{booking.station_label}. {booking.reason}."
                    ),
                )
            )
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
        f"{minutes_label(after)} after the review. "
        "The booked plan keeps the lower spacecraft for the seconds that do not overlap. "
        "One rescued pass is the move onto the free dish."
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
    """The recorder is context this week. It is not a scheduling result."""
    if not rows:
        return ""
    peak = max(row.baseline_peak / row.capacity_bytes for row in rows)
    return (
        f"The recorder does not bind this week. The higher peak is {peak:.0%} of capacity. "
        "Free space at that peak is not a scheduling delta."
    )


def _ablation(plays: dict[tuple[str, str], PlayResult], stop: datetime) -> list[AblationCell]:
    order: tuple[tuple[PlanName, Literal["fifo", "priority"]], ...] = (
        ("baseline", "fifo"),
        ("baseline", "priority"),
        ("replanned", "fifo"),
        ("replanned", "priority"),
    )
    cells: list[AblationCell] = []
    for plan, playback in order:
        play = plays[(plan, playback)]
        cells.append(
            AblationCell(
                plan=plan,
                playback=playback,
                delivered_bytes=play.dumped_bytes,
                latency_seconds=play.customer_latency_s(stop),
                unweighted_latency_seconds=play.unweighted_latency_s(stop),
                deadline_fraction=play.deadline_fraction(),
            )
        )
    return cells


def _customers(plays: dict[tuple[str, str], PlayResult]) -> list[CustomerRow]:
    fifo = plays[("baseline", "fifo")].customer_bytes()
    priority = plays[("baseline", "priority")].customer_bytes()
    replanned = plays[("replanned", "priority")].customer_bytes()
    rows: list[CustomerRow] = []
    for customer in CUSTOMERS:
        empty = (0.0, 0.0, 0.0)
        first = fifo.get(customer.id, empty)
        second = priority.get(customer.id, empty)
        third = replanned.get(customer.id, empty)
        rows.append(
            CustomerRow(
                customer_id=customer.id,
                name=customer.name,
                fifo_delivered_bytes=first[0],
                priority_delivered_bytes=second[0],
                replanned_delivered_bytes=third[0],
                fifo_on_time=_fraction(first[1], first[0] + first[2]),
                priority_on_time=_fraction(second[1], second[0] + second[2]),
                replanned_on_time=_fraction(third[1], third[0] + third[2]),
                fifo_undelivered_bytes=first[2],
                priority_undelivered_bytes=second[2],
                replanned_undelivered_bytes=third[2],
            )
        )
    return rows


def _fraction(part: float, whole: float) -> float:
    if whole <= 0:
        return 1.0
    return part / whole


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
