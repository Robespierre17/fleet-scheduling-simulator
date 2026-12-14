"""Greedy repairs on a handful of passes."""

from __future__ import annotations

from datetime import timedelta

from fss.assumptions import BILLING_MINIMUM_S, HANDOVER_GUARD_S, KSAT_X_USD_PER_MIN, SEED, tie_rank
from fss.engine import (
    dump_size,
    frozen,
    invoice_usd,
    replan,
    signature,
    station_conflict_seconds,
)
from fss.types import Blackout, Outage
from tests.helpers import START, booking, offer_from, station, world


def test_seed_breaks_a_tie_and_is_stable() -> None:
    assert tie_rank(SEED, "a") == tie_rank(SEED, "a")
    assert tie_rank(1, "alpha") != tie_rank(2, "alpha")


def test_second_commercial_booking_is_cancelled() -> None:
    shared = START + timedelta(days=2)
    ksat = booking("ksat-long", aos=shared, los=shared + timedelta(minutes=10), elevation_deg=40)
    aws = booking(
        "aws-short",
        group_id="ksat-long",
        provider="aws-ground-station",
        network="aws-ground-station",
        station_id="aws-1",
        aos=shared,
        los=shared + timedelta(minutes=8),
        elevation_deg=40,
    )
    plan = world((station("tr-3"), station("aws-1", network="aws-ground-station", site_id="puq")))
    result = replan(plan, [ksat, aws], START, seed=SEED, avoid={"aws-ground-station"})
    by_id = {item.contact_id: item for item in result}
    assert by_id["ksat-long"].status == "booked"
    assert by_id["aws-short"].status == "cancelled"
    assert by_id["aws-short"].reason == "second commercial booking"


def test_a_frozen_booking_is_not_cancelled() -> None:
    now = START
    done = booking(
        "already",
        aos=now - timedelta(hours=3),
        los=now - timedelta(hours=2),
        executed=True,
        received_bytes=10.0,
    )
    assert frozen(done, now)
    upcoming = booking("soon", aos=now + timedelta(hours=2))
    assert frozen(upcoming, now)
    later = booking("later", aos=now + timedelta(hours=20))
    assert not frozen(later, now)


def test_lower_spacecraft_moves_to_the_free_dish() -> None:
    shared = START + timedelta(days=1)
    high = booking(
        "high",
        satellite_id="norad:99902",
        satellite_name="HELIOS-2",
        aos=shared,
        los=shared + timedelta(minutes=10),
        elevation_deg=80,
    )
    low = booking(
        "low",
        aos=shared + timedelta(minutes=2),
        los=shared + timedelta(minutes=12),
        elevation_deg=30,
    )
    plan = world((station("tr-3", label="Troll TR-3"), station("tr-4", label="Troll TR-4")))
    result = replan(plan, [high, low], START, seed=SEED)
    moved = next(item for item in result if item.contact_id == "low")
    assert moved.station_id == "tr-4"
    assert moved.change == "moved"
    assert station_conflict_seconds(result) == 0


def test_conflict_with_no_sibling_cancels_the_lower_pass() -> None:
    shared = START + timedelta(days=1)
    high = booking("high", aos=shared, elevation_deg=70, satellite_id="norad:99902")
    low = booking(
        "low",
        aos=shared + timedelta(minutes=1),
        los=shared + timedelta(minutes=11),
        elevation_deg=20,
    )
    plan = world((station("tr-3"),))
    result = replan(plan, [high, low], START, seed=SEED)
    loser = next(item for item in result if item.contact_id == "low")
    assert loser.status == "cancelled"
    assert station_conflict_seconds(result) == 0


def test_handover_shortens_the_slower_side() -> None:
    start = START + timedelta(days=1)
    fast = booking(
        "fast",
        station_id="tr-3",
        aos=start,
        los=start + timedelta(minutes=8),
        rate_bps=320_000_000.0,
    )
    slow = booking(
        "slow",
        station_id="puq",
        site_id="punta-arenas",
        aos=start + timedelta(minutes=6),
        los=start + timedelta(minutes=16),
        rate_bps=150_000_000.0,
    )
    plan = world((station("tr-3"), station("puq", site_id="punta-arenas")))
    result = replan(plan, [fast, slow], START, seed=SEED)
    trimmed = next(item for item in result if item.contact_id == "slow")
    assert trimmed.change == "trimmed"
    assert trimmed.aos == fast.los + timedelta(seconds=HANDOVER_GUARD_S)
    assert dump_size(trimmed, result, SEED) > 0


def test_mask_and_blackout_cancel_flexible_rows() -> None:
    low = booking("low-el", elevation_deg=3.2, aos=START + timedelta(days=1))
    blocked = booking("blocked", aos=START + timedelta(days=1, hours=3))
    plan = world(
        (station("tr-3"),),
        blackouts=(
            Blackout(
                satellite_id="norad:99901",
                start=blocked.aos - timedelta(minutes=1),
                end=blocked.los + timedelta(minutes=1),
                note="refuse",
            ),
        ),
    )
    result = replan(plan, [low, blocked], START, seed=SEED)
    by_id = {item.contact_id: item for item in result}
    assert by_id["low-el"].status == "cancelled"
    assert by_id["blocked"].status == "cancelled"


def test_outage_moves_then_trims_then_cancels() -> None:
    when = START + timedelta(days=1)
    row = booking("hit", aos=when, los=when + timedelta(minutes=10))
    outage = Outage(
        id="maint",
        station_id="tr-3",
        start=when,
        end=when + timedelta(minutes=4),
        reason="maintenance",
    )
    with_sibling = world(
        (station("tr-3", label="Troll TR-3"), station("tr-4", label="Troll TR-4")),
        outages=(outage,),
    )
    moved = replan(with_sibling, [row], START, seed=SEED)
    assert moved[0].station_id == "tr-4"

    alone = world((station("tr-3"),), outages=(outage,))
    trimmed = replan(alone, [row.clone()], START, seed=SEED)
    assert trimmed[0].change == "trimmed"
    assert trimmed[0].aos == outage.end

    covered = Outage(
        id="all",
        station_id="tr-3",
        start=when - timedelta(minutes=1),
        end=when + timedelta(minutes=20),
        reason="maintenance",
    )
    dropped = replan(world((station("tr-3"),), outages=(covered,)), [row.clone()], START, seed=SEED)
    assert dropped[0].status == "cancelled"


def test_offer_is_accepted_when_the_dish_is_free() -> None:
    extra = booking(
        "offer-1",
        aos=START + timedelta(days=1),
        provider="external",
        network="external",
    )
    plan = world((station("tr-3"),), offers=(offer_from(extra),))
    result = replan(plan, [], START, seed=SEED)
    assert len(result) == 1
    assert result[0].change == "added"


def test_pinned_row_survives_the_mask() -> None:
    row = booking("pinned", elevation_deg=1.0, pinned=True, aos=START + timedelta(days=1))
    result = replan(world((station("tr-3"),)), [row], START, seed=SEED)
    assert result[0].status == "booked"


def test_invoice_uses_the_billing_minimum_and_ignores_a_cancellation() -> None:
    short = booking("short", aos=START, los=START + timedelta(seconds=30), rate_bps=320_000_000)
    assert invoice_usd(short) == (BILLING_MINIMUM_S / 60.0) * KSAT_X_USD_PER_MIN
    short.status = "cancelled"
    assert invoice_usd(short) == 0


def test_replan_is_idempotent() -> None:
    shared = START + timedelta(days=1)
    rows = [
        booking("a", aos=shared, elevation_deg=70, satellite_id="norad:99902"),
        booking(
            "b",
            aos=shared + timedelta(minutes=2),
            los=shared + timedelta(minutes=12),
            elevation_deg=20,
        ),
    ]
    plan = world((station("tr-3", label="Troll TR-3"), station("tr-4", label="Troll TR-4")))
    once = replan(plan, rows, START, seed=SEED)
    twice = replan(plan, once, START, seed=SEED)
    assert [signature(item) for item in once] == [signature(item) for item in twice]


def test_station_loser_keeps_the_non_overlapping_tail() -> None:
    shared = START + timedelta(days=1)
    high = booking(
        "high",
        satellite_id="norad:99902",
        aos=shared,
        los=shared + timedelta(minutes=10),
        elevation_deg=80,
    )
    low = booking(
        "low",
        aos=shared + timedelta(minutes=1),
        los=shared + timedelta(minutes=11),
        elevation_deg=20,
    )
    rate = 150_000_000.0
    tail = 0.9 * rate * 60.0 / 8.0
    whole = 0.9 * rate * 600.0 / 8.0
    assert dump_size(low, [high, low], SEED) == tail
    assert dump_size(high, [high, low], SEED) == whole


def test_a_close_neighbour_blocks_the_sibling() -> None:
    shared = START + timedelta(days=1)
    high = booking(
        "high",
        satellite_id="norad:99902",
        aos=shared,
        los=shared + timedelta(minutes=10),
        elevation_deg=80,
    )
    low = booking(
        "low",
        aos=shared,
        los=shared + timedelta(minutes=10),
        elevation_deg=20,
    )
    neighbour = booking(
        "neighbour",
        satellite_id="norad:99902",
        station_id="tr-4",
        station_label="Troll TR-4",
        aos=shared + timedelta(minutes=12),
        los=shared + timedelta(minutes=22),
        elevation_deg=40,
    )
    plan = world((station("tr-3", label="Troll TR-3"), station("tr-4", label="Troll TR-4")))
    result = replan(plan, [high, low, neighbour], START, seed=SEED)
    moved = next(item for item in result if item.contact_id == "low")
    assert moved.status == "cancelled"
    assert moved.station_id == "tr-3"


def test_avoid_list_changes_an_equal_window() -> None:
    shared = START + timedelta(days=2)
    ksat_rank = tie_rank(SEED, "ksat-eq")
    aws_id = "aws-eq"
    for suffix in range(40):
        candidate = f"aws-eq-{suffix}"
        if tie_rank(SEED, candidate) < ksat_rank:
            aws_id = candidate
            break
    assert tie_rank(SEED, aws_id) < ksat_rank
    ksat = booking("ksat-eq", aos=shared, los=shared + timedelta(minutes=10), elevation_deg=40)
    aws = booking(
        aws_id,
        group_id="ksat-eq",
        provider="aws-ground-station",
        network="aws-ground-station",
        station_id="aws-1",
        aos=shared,
        los=shared + timedelta(minutes=10),
        elevation_deg=40,
    )
    plan = world((station("tr-3"), station("aws-1", network="aws-ground-station", site_id="puq")))
    avoided = replan(plan, [ksat, aws], START, seed=SEED, avoid={"aws-ground-station"})
    plain = replan(plan, [ksat.clone(), aws.clone()], START, seed=SEED, avoid=set())
    kept = {item.contact_id: item.status for item in avoided}
    other = {item.contact_id: item.status for item in plain}
    assert kept["ksat-eq"] == "booked"
    assert kept[aws_id] == "cancelled"
    assert other[aws_id] == "booked"
    assert other["ksat-eq"] == "cancelled"


def test_provider_declines_the_earliest_shorten() -> None:
    first = START + timedelta(days=1)
    second = START + timedelta(days=1, hours=4)
    rows = [
        booking("fast-1", aos=first, los=first + timedelta(minutes=8), rate_bps=320_000_000),
        booking(
            "slow-1",
            station_id="puq",
            site_id="punta-arenas",
            aos=first + timedelta(minutes=6),
            los=first + timedelta(minutes=16),
            rate_bps=150_000_000,
        ),
        booking(
            "fast-2",
            aos=second,
            los=second + timedelta(minutes=8),
            rate_bps=320_000_000,
        ),
        booking(
            "slow-2",
            station_id="puq",
            site_id="punta-arenas",
            aos=second + timedelta(minutes=6),
            los=second + timedelta(minutes=16),
            rate_bps=150_000_000,
        ),
    ]
    plan = world((station("tr-3"), station("puq", site_id="punta-arenas")))
    once = replan(plan, rows, START, seed=SEED, decline_earliest_trims=1)
    by_id = {item.contact_id: item for item in once}
    assert by_id["slow-1"].change == "declined"
    assert by_id["slow-2"].change == "trimmed"
    twice = replan(plan, once, START, seed=SEED, decline_earliest_trims=1)
    assert [signature(item) for item in once] == [signature(item) for item in twice]


def test_duplicate_future_pass_is_downlinked_once() -> None:
    shared = START + timedelta(days=1)
    long = booking("long", aos=shared, los=shared + timedelta(minutes=10), group_id="same")
    short = booking(
        "short",
        group_id="same",
        provider="aws-ground-station",
        aos=shared,
        los=shared + timedelta(minutes=8),
    )
    assert dump_size(short, [long, short], SEED) == 0
    assert dump_size(long, [long, short], SEED) > 0
