"""Oldest-first versus customer value, on one orbit."""

from __future__ import annotations

from datetime import timedelta

from fss.playback import simulate
from fss.types import RecorderSpec
from tests.helpers import START, booking, world


def test_priority_dumps_the_customer_before_the_backlog() -> None:
    spec = RecorderSpec(
        capacity_bytes=5_000,
        imaging_rate_bps=800,
        collect_seconds=10,
        initial_fraction=0.5,
        phase_seconds=0.0,
        orbit_period_s=10_000,
    )
    opened = START
    closed = opened + timedelta(hours=1)
    plan = world(
        recorders=(("norad:99901", spec),),
        start=opened,
        stop=closed,
    )
    # 0.9 * 1000 bps * 10 s / 8 = 1125 bytes. One collect is 1000 bytes.
    contact = booking(
        "pass",
        aos=opened + timedelta(seconds=20),
        los=opened + timedelta(seconds=30),
        rate_bps=1_000,
        payload=True,
    )
    fifo = simulate(plan, [contact], seed=1, priority_after=None)
    priority = simulate(plan, [contact], seed=1, priority_after=opened)
    assert fifo.customer_latency_s(closed) > priority.customer_latency_s(closed)
    assert fifo.deadline_fraction() < priority.deadline_fraction()
    assert priority.deadline_fraction() == 1
    assert not fifo.satellites[0].clipped
    assert fifo.satellites[0].deficits == ()
