"""The Helios week is the acceptance test."""

from __future__ import annotations

from datetime import UTC, datetime

from sire.load import load_timeline

from fss.assumptions import SEED, assumption_lines
from fss.engine import (
    baseline_bookings,
    handover_overlap_seconds,
    signature,
    station_conflict_seconds,
)
from fss.external import ExternalMember, ExternalPass
from fss.models import dump_report
from fss.page import render_page
from fss.playback import simulate
from fss.scenario import apply_wakes, helios_wakes, run_helios
from fss.world import build_world

_TROLL_LOSER = "ksat:KS-20270124T051549-TROLL-1"
_AWS_OPEN = "aws-ground-station:d64baee1-9425-4b1d-887a-d48b956ffd73"
_AWS_FLOWN = "aws-ground-station:d43a3967-2185-4cc6-8567-3c31caa70d0e"
_MASK_PLAN = "ccsds-simple-schedule:pkg-singapore-tentative/act-tentative"


def test_assumptions_name_the_contract() -> None:
    text = " ".join(assumption_lines())
    assert "one-shot" in text
    assert "12 h" in text
    assert "384 GB" in text
    assert "$42" in text
    assert "external spacecraft" in text
    assert "Aurora Agri" in text
    assert "not a claim of a global optimum" in text
    assert "synthetic" in text
    assert "pro rata" in text
    assert "provider must accept" in text
    assert "framing overhead" in text
    assert "counterfactual" in text


def test_wakes_change_only_what_the_lead_time_allows() -> None:
    built = build_world(load_timeline())
    baseline = baseline_bookings(built)
    wakes = helios_wakes()
    after_framesync, rows = apply_wakes(built, baseline, wakes[:1], SEED)
    assert rows[0].booking_changes == 0
    assert [signature(item) for item in after_framesync] == [signature(item) for item in baseline]
    final, applied = apply_wakes(built, baseline, wakes, SEED)
    assert applied[0].booking_changes == 0
    assert applied[1].booking_changes > 0
    again, _ = apply_wakes(built, final, wakes[1:], SEED)
    assert [signature(item) for item in again] == [signature(item) for item in final]
    by_id = {item.contact_id: item for item in final}
    assert by_id[_TROLL_LOSER].station_id == "gs:ksat:troll:tr-4"
    assert by_id[_TROLL_LOSER].status == "booked"
    assert by_id[_AWS_OPEN].status == "cancelled"
    assert by_id[_AWS_FLOWN].status == "booked"
    assert by_id[_MASK_PLAN].status == "cancelled"
    assert station_conflict_seconds(baseline) == 482
    assert station_conflict_seconds(final) == 0
    assert handover_overlap_seconds(final) > 0
    assert handover_overlap_seconds(final) < handover_overlap_seconds(baseline)


def test_headline_deltas_match_the_week() -> None:
    report = run_helios()
    assert report.seed == SEED
    assert report.external_passes == 0
    delta = report.delivered_bytes.replanned - report.delivered_bytes.baseline
    assert delta == -3_375_000_000.0
    assert report.rescued_pass_bytes == 8_133_750_000.0
    assert report.shorten_bytes == 11_508_750_000.0
    assert report.cost_cancelled_usd == 198.73333333333332
    assert report.cost_trimmed_usd == 1045.8
    assert report.latency_seconds.baseline == 26635.020425098643
    assert report.latency_seconds.replanned == 26848.40477884014
    assert report.unweighted_latency_seconds.baseline == 45513.44869303771
    assert report.unweighted_latency_seconds.replanned == 46213.627938320715
    assert report.deadline_fraction.baseline == 0.8843537414965986
    assert report.deadline_fraction.replanned == 0.8843537414965986
    assert report.station_conflict_seconds.baseline == 482
    assert report.station_conflict_seconds.replanned == 0
    assert report.playback_latency_seconds.baseline == 42779.61226183334
    assert report.playback_latency_seconds.replanned == 26635.020425098643
    assert report.playback_unweighted_latency_seconds.baseline == 42936.6232213396
    assert report.playback_unweighted_latency_seconds.replanned == 45513.44869303771
    assert report.playback_deadline_fraction.baseline == 0.34523809523809523
    assert report.playback_deadline_fraction.replanned == 0.8843537414965986
    assert (
        report.playback_left_on_board_bytes.baseline
        == report.playback_left_on_board_bytes.replanned
    )
    assert report.playback_left_on_board_bytes.baseline == 234_013_449_137.0
    assert len(report.ablation) == 4
    booked_fifo = report.ablation[0]
    booked_priority = report.ablation[1]
    assert booked_fifo.plan == "baseline" and booked_fifo.playback == "fifo"
    assert booked_priority.playback == "priority"
    assert booked_fifo.delivered_bytes == booked_priority.delivered_bytes
    assert booked_priority.latency_seconds < booked_fifo.latency_seconds
    assert booked_priority.unweighted_latency_seconds > booked_fifo.unweighted_latency_seconds
    archive = next(row for row in report.customers if row.customer_id == "archive-coop")
    assert archive.fifo_undelivered_bytes == 54_000_000_000.0
    assert archive.priority_undelivered_bytes == 187_958_199_137.0
    assert report.unrecovered_bytes == physical_loss_bytes()
    assert report.accounted_loss_bytes > 25.32e9
    assert "1.06 GB" in report.notes[0]
    assert any("TR-4" in note for note in report.notes)
    assert any("does not bind" in note for note in report.notes)
    assert report.focus is not None
    assert report.focus.bars
    built = build_world(load_timeline())
    play = simulate(built, baseline_bookings(built), seed=SEED, priority_after=None)
    assert all(not item.clipped for item in play.satellites)
    assert all(item.deficits == () for item in play.satellites)
    again = run_helios()
    assert dump_report(report) == dump_report(again)


def test_a_late_wake_cannot_move_the_troll_conflict() -> None:
    late = datetime(2027, 1, 23, 20, 0, tzinfo=UTC)
    report = run_helios(wakes=helios_wakes(ops_at=late))
    assert report.station_conflict_seconds.baseline == 482
    assert report.station_conflict_seconds.replanned == 482
    delta = report.delivered_bytes.replanned - report.delivered_bytes.baseline
    assert delta == -1_518_750_000.0


def physical_loss_bytes() -> float:
    from sire.replay import build_replay

    return build_replay(load_timeline()).headlines.physical_loss_bytes


def test_page_is_self_contained() -> None:
    page = render_page(run_helios())
    assert page == render_page(run_helios())
    assert '<meta name="viewport"' in page
    assert "<script" not in page
    assert "http://" not in page
    assert "https://" not in page
    assert "Troll" in page or "TR-4" in page
    assert "Assumptions" in page
    assert "one-shot" in page
    assert "Ablation" in page
    assert "Archive Co-op" in page
    assert "synthetic" in page.lower() or "Synthetic" in page


def test_external_member_is_a_fleet_peer() -> None:
    demo = ExternalMember(
        satellite_id="demo-1",
        satellite_name="DEMO-1",
        images=True,
        recorder_capacity_bytes=10_000_000_000,
        passes=[
            ExternalPass(
                satellite_id="demo-1",
                satellite_name="DEMO-1",
                aos=datetime(2027, 2, 1, 3, 0, tzinfo=UTC),
                los=datetime(2027, 2, 1, 3, 10, tzinfo=UTC),
                decision="require",
                station_id="demo-dish",
                rate_bps=150_000_000,
                elevation_deg=40,
            ),
            ExternalPass(
                satellite_id="demo-1",
                satellite_name="DEMO-1",
                aos=datetime(2027, 2, 1, 5, 0, tzinfo=UTC),
                los=datetime(2027, 2, 1, 5, 10, tzinfo=UTC),
                decision="offer",
                station_id="demo-dish",
                rate_bps=150_000_000,
                elevation_deg=40,
            ),
            ExternalPass(
                satellite_id="demo-1",
                satellite_name="DEMO-1",
                aos=datetime(2027, 2, 1, 7, 0, tzinfo=UTC),
                los=datetime(2027, 2, 1, 7, 10, tzinfo=UTC),
                decision="refuse",
                note="onboard autonomy",
            ),
        ],
    )
    built = build_world(load_timeline(), [demo])
    assert built.stop > datetime(2027, 2, 1, tzinfo=UTC)
    assert "demo-1" in built.recorder_map()
    assert any(item.satellite_id == "demo-1" and item.pinned for item in built.opportunities)
    assert any(item.satellite_id == "demo-1" for item in built.offers)
    assert any(item.satellite_id == "demo-1" for item in built.blackouts)
    plain = run_helios()
    quiet = demo.model_copy(update={"images": False})
    with_demo = run_helios(external=(quiet,))
    assert with_demo.external_passes == 3
    assert with_demo.delivered_bytes.baseline == plain.delivered_bytes.baseline
    assert with_demo.delivered_bytes.replanned == plain.delivered_bytes.replanned
    assert with_demo.station_conflict_seconds.replanned == 0
    added = [
        item
        for item in apply_wakes(
            built,
            baseline_bookings(built),
            helios_wakes(),
            SEED,
        )[0]
        if item.change == "added"
    ]
    assert len(added) == 1
    assert added[0].station_id == "demo-dish"
