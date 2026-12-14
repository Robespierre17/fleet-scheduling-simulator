"""Display helpers for the CLI and the HTML page."""

from __future__ import annotations

from sire.formatutil import day_label, gb, human_delay, minutes_label, stamp_short

__all__ = [
    "day_label",
    "gb",
    "hours",
    "human_delay",
    "minutes_label",
    "money",
    "percent",
    "stamp_short",
]


def money(usd: float) -> str:
    """Fictional contract dollars."""
    return f"${usd:,.2f}"


def hours(seconds: float) -> str:
    """Hours to one decimal, for a latency tile."""
    return f"{seconds / 3600.0:.1f} h"


def percent(fraction: float) -> str:
    """A share, rounded to the nearest percent."""
    return f"{fraction * 100:.0f}%"
