"""Self-contained HTML comparison. The page loads nothing else."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from html import escape

from fss.formatutil import gb, hours, minutes_label, money, percent
from fss.models import AblationCell, CustomerRow, Focus, FocusBar, Report

_CSS = """
:root { color-scheme: light; }
* { box-sizing: border-box; }
body { margin: 0; background: #f4f1ea; color: #1c1915;
  font-family: "Segoe UI", Helvetica, sans-serif; line-height: 1.45; }
main { max-width: 40rem; margin: 0 auto; padding: 1rem 1rem 2.5rem; }
header h1 { font-size: 1.45rem; line-height: 1.2; margin: 0 0 0.3rem; font-weight: 650; }
.kicker { margin: 0; letter-spacing: 0.08em; text-transform: uppercase;
  font-size: 0.72rem; color: #8c2f2f; font-weight: 650; }
.dek { margin: 0.4rem 0 0; color: #3f3a33; }
.tiles { display: grid; grid-template-columns: 1fr 1fr; gap: 0.5rem; margin: 1rem 0; }
.tile { background: #fffdf8; border: 1px solid #e2dcd0; border-radius: 8px; padding: 0.65rem 0.75rem; }
.tile b { display: block; font-size: 1.15rem; font-weight: 700; letter-spacing: -0.01em; }
.tile span { display: block; color: #5c564c; font-size: 0.82rem; }
.tile em { font-style: normal; color: #1f6b3a; font-weight: 650; }
h2 { font-size: 1.05rem; margin: 1.3rem 0 0.4rem; }
ol.notes { margin: 0; padding-left: 1.2rem; }
ol.notes li { margin: 0.35rem 0; }
figure { margin: 0.6rem 0 0; }
svg { width: 100%; height: auto; background: #fffdf8; border: 1px solid #e2dcd0; border-radius: 8px; }
.legend { display: flex; flex-wrap: wrap; gap: 0.7rem; font-size: 0.82rem; color: #3f3a33; margin-top: 0.35rem; }
.swatch { display: inline-block; width: 0.8rem; height: 0.35rem; margin-right: 0.3rem; vertical-align: middle; }
figcaption, .note { color: #5c564c; font-size: 0.82rem; }
.days { list-style: none; margin: 0; padding: 0; }
.days li { display: grid; grid-template-columns: 6.2rem 1fr; gap: 0.4rem;
  padding: 0.35rem 0; border-top: 1px solid #e2dcd0; font-size: 0.9rem; }
article { background: #fffdf8; border: 1px solid #e2dcd0; border-left: 4px solid #1e4d7b;
  border-radius: 8px; padding: 0.8rem 0.9rem; margin: 0.7rem 0; }
article h3 { margin: 0 0 0.35rem; font-size: 1.02rem; }
.changes { list-style: none; margin: 0; padding: 0; }
.changes li { padding: 0.35rem 0; border-top: 1px solid #e2dcd0; font-size: 0.9rem; }
.rec { list-style: none; margin: 0; padding: 0; }
.rec li, .ablation li, .cust { padding: 0.4rem 0; border-top: 1px solid #e2dcd0; font-size: 0.9rem; }
.cust { background: #fffdf8; border: 1px solid #e2dcd0; border-radius: 8px; padding: 0.55rem 0.7rem; margin: 0.4rem 0; }
.cust b { display: block; }
.cust span { display: block; color: #5c564c; font-size: 0.82rem; }
.ablation { list-style: none; margin: 0; padding: 0; }
footer { color: #5c564c; font-size: 0.82rem; }
footer li { margin: 0.35rem 0; }
"""

_KIND_COLOR = {
    "conflict": "#8c2f2f",
    "moved": "#1f6b3a",
    "trimmed": "#a15c07",
    "added": "#1f6b3a",
    "historical": "#1e4d7b",
    "kept": "#1e4d7b",
}


def render_page(report: Report) -> str:
    """Return one HTML document for a phone or a laptop."""
    title = f"{report.operator} fleet plan"
    body = "\n".join(
        [
            _header(report, title),
            _tiles(report),
            _costs(report),
            _ablation(report),
            _customers(report),
            _notes(report),
            _focus(report.focus),
            _days(report),
            _wakes(report),
            _changes(report),
            _recorders(report),
            _footer(report),
        ]
    )
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{escape(title)}</title>
<style>{_CSS}</style>
</head>
<body>
<main>
{body}
</main>
</body>
</html>
"""


def _header(report: Report, title: str) -> str:
    start = report.days[0].label if report.days else "the week"
    end = report.days[-1].label if report.days else ""
    span = f"{start} to {end}" if end else start
    return (
        "<header>"
        '<p class="kicker">Helios Imaging</p>'
        f"<h1>{escape(title)}</h1>"
        f'<p class="dek">{escape(span)}, UTC. Tiles are the scheduling delta: both plans '
        "play value-first. Oldest-first is the ablation, not the headline.</p>"
        "</header>"
    )


def _signed_gb(nbytes: float) -> str:
    if nbytes > 0:
        return f"+{gb(nbytes)}"
    return gb(nbytes)


def _tiles(report: Report) -> str:
    delivered = report.delivered_bytes
    latency = report.latency_seconds
    conflict = report.station_conflict_seconds
    deadline = report.deadline_fraction
    gained = delivered.replanned - delivered.baseline
    plain = report.unweighted_latency_seconds
    tiles = [
        (
            _signed_gb(gained),
            f"net; one pass +{gb(report.rescued_pass_bytes)}, gaps {gb(report.shorten_bytes)}",
        ),
        (
            hours(latency.replanned),
            f"value-weighted latency, from {hours(latency.baseline)}",
        ),
        (
            hours(plain.replanned),
            f"unweighted latency, from {hours(plain.baseline)}",
        ),
        (
            money(report.cost_cancelled_usd),
            "cancelled bookings, not trims",
        ),
        (
            minutes_label(conflict.replanned),
            f"station conflict, from {minutes_label(conflict.baseline)}",
        ),
        (
            percent(deadline.replanned),
            f"on-time bytes, from {percent(deadline.baseline)}",
        ),
    ]
    cells = "".join(
        f'<div class="tile"><b>{escape(value)}</b><span>{escape(label)}</span></div>'
        for value, label in tiles
    )
    return f'<section class="tiles">{cells}</section>'


def _costs(report: Report) -> str:
    return (
        '<p class="note">Trim refunds, pro rata, '
        f"{escape(money(report.cost_trimmed_usd))}. "
        "Many providers bill the reserved minutes, so that line is only a saving "
        "when they agree. Playback policy, same booked plan: value-weighted latency "
        f"{escape(hours(report.playback_latency_seconds.baseline))} to "
        f"{escape(hours(report.playback_latency_seconds.replanned))}, "
        f"unweighted {escape(hours(report.playback_unweighted_latency_seconds.baseline))} to "
        f"{escape(hours(report.playback_unweighted_latency_seconds.replanned))}, "
        f"on time {escape(percent(report.playback_deadline_fraction.baseline))} to "
        f"{escape(percent(report.playback_deadline_fraction.replanned))}. "
        "Bytes left on board "
        f"{escape(gb(report.playback_left_on_board_bytes.baseline))} either way.</p>"
    )


def _ablation(report: Report) -> str:
    items = "".join(_ablation_row(cell) for cell in report.ablation)
    return (
        "<h2>Ablation</h2>"
        '<p class="note">Booked or replanned, oldest-first or value-first. '
        "Delivered gigabytes do not move with the queue. Latency does.</p>"
        f'<ul class="ablation">{items}</ul>'
    )


def _ablation_row(cell: AblationCell) -> str:
    plan = "Booked" if cell.plan == "baseline" else "Replanned"
    queue = "oldest-first" if cell.playback == "fifo" else "value-first"
    text = (
        f"{hours(cell.latency_seconds)} value-weighted, "
        f"{hours(cell.unweighted_latency_seconds)} unweighted, "
        f"{percent(cell.deadline_fraction)} on time, "
        f"{gb(cell.delivered_bytes)} down"
    )
    return f"<li><b>{escape(plan)}, {escape(queue)}</b><span>{escape(text)}</span></li>"


def _customers(report: Report) -> str:
    cards = "".join(_customer(row) for row in report.customers)
    return (
        "<h2>Customers</h2>"
        '<p class="note">Synthetic. They rotate with the orbit index. '
        "Oldest-first and value-first are the booked plan. "
        "Replanned is value-first on the new bookings.</p>"
        f"{cards}"
    )


def _customer(row: CustomerRow) -> str:
    def line(label: str, delivered: float, on_time: float, left: float) -> str:
        return f"{label}: {gb(delivered)} down, {percent(on_time)} on time, {gb(left)} still aboard"

    body = " ".join(
        [
            line(
                "Oldest-first",
                row.fifo_delivered_bytes,
                row.fifo_on_time,
                row.fifo_undelivered_bytes,
            ),
            line(
                "Value-first",
                row.priority_delivered_bytes,
                row.priority_on_time,
                row.priority_undelivered_bytes,
            ),
            line(
                "Replanned",
                row.replanned_delivered_bytes,
                row.replanned_on_time,
                row.replanned_undelivered_bytes,
            ),
        ]
    )
    return f'<div class="cust"><b>{escape(row.name)}</b><span>{escape(body)}</span></div>'


def _notes(report: Report) -> str:
    items = "".join(f"<li>{escape(line)}</li>" for line in report.notes)
    return f'<h2>What changed</h2><ol class="notes">{items}</ol>'


def _focus(focus: Focus | None) -> str:
    if focus is None or not focus.lanes:
        return ""
    svg = _focus_svg(focus)
    caption = _focus_caption(focus) + " Red is two spacecraft on one dish. Green moved."
    legend = (
        '<span><i class="swatch" style="background:#8c2f2f"></i>conflict</span>'
        '<span><i class="swatch" style="background:#1f6b3a"></i>moved</span>'
        '<span><i class="swatch" style="background:#1e4d7b"></i>kept</span>'
    )
    return (
        f"<h2>{escape(focus.title)}</h2>"
        f'<figure>{svg}<div class="legend">{legend}</div>'
        f"<figcaption>{escape(caption)}</figcaption></figure>"
    )


def _focus_svg(focus: Focus) -> str:
    width, lane_h, left, top = 360.0, 22.0, 78.0, 8.0
    plans = ("baseline", "replanned")
    height = top + lane_h * len(focus.lanes) * len(plans) + 8
    span = max((focus.end - focus.start).total_seconds(), 1.0)
    plot = width - left - 8

    def x_of(moment: datetime) -> float:
        fraction = (moment - focus.start).total_seconds() / span
        return left + max(0.0, min(1.0, fraction)) * plot

    parts: list[str] = []
    index = 0
    plan_word = {"baseline": "was", "replanned": "now"}
    for plan in plans:
        for lane in focus.lanes:
            y = top + index * lane_h
            short = lane.split()[-1]
            parts.append(
                f'<text x="{left - 4:.0f}" y="{y + 13:.0f}" text-anchor="end" '
                f'font-size="8" fill="#5c564c">{escape(plan_word[plan])} {escape(short)}</text>'
            )
            parts.append(
                f'<line x1="{left:.0f}" y1="{y + lane_h - 4:.0f}" x2="{width - 8:.0f}" '
                f'y2="{y + lane_h - 4:.0f}" stroke="#efeae1"/>'
            )
            for bar in focus.bars:
                if bar.plan != plan or bar.lane != lane:
                    continue
                _bar(parts, bar, x_of, y)
            index += 1
    svg = (
        f'<svg viewBox="0 0 {width:.0f} {height:.0f}" role="img" '
        f'aria-label="{escape(focus.title)}">'
        f"{''.join(parts)}</svg>"
    )
    return svg


def _bar(
    parts: list[str],
    bar: FocusBar,
    x_of: Callable[[datetime], float],
    y: float,
) -> None:
    x1 = x_of(bar.aos)
    x2 = x_of(bar.los)
    color = _KIND_COLOR.get(bar.kind, "#1e4d7b")
    width = max(2.0, x2 - x1)
    parts.append(
        f'<rect x="{x1:.1f}" y="{y + 4:.1f}" width="{width:.1f}" height="12" '
        f'rx="2" fill="{color}"><title>{escape(bar.satellite)}</title></rect>'
    )


def _focus_caption(focus: Focus) -> str:
    parts: list[str] = []
    for plan, word in (("baseline", "Booked"), ("replanned", "Replanned")):
        bits: list[str] = []
        for lane in focus.lanes:
            names = [bar.satellite for bar in focus.bars if bar.plan == plan and bar.lane == lane]
            short = lane.split()[-1]
            if names:
                bits.append(f"{short} {' and '.join(names)}")
            else:
                bits.append(f"{short} empty")
        parts.append(f"{word}: {', '.join(bits)}.")
    return " ".join(parts)


def _days(report: Report) -> str:
    if not report.days:
        return ""
    width, height, left, top = 360.0, 120.0, 36.0, 8.0
    plot_w = width - left - 8
    plot_h = height - top - 18
    peak = max(max(day.baseline_bytes, day.replanned_bytes) for day in report.days)
    peak = max(peak, 1.0)
    slot = plot_w / len(report.days)
    parts: list[str] = []
    for index, day in enumerate(report.days):
        x = left + index * slot
        base_h = day.baseline_bytes / peak * plot_h
        next_h = day.replanned_bytes / peak * plot_h
        parts.append(
            f'<rect x="{x + 2:.1f}" y="{top + plot_h - base_h:.1f}" width="{slot * 0.38:.1f}" '
            f'height="{base_h:.1f}" fill="#1e4d7b"/>'
        )
        parts.append(
            f'<rect x="{x + 2 + slot * 0.4:.1f}" y="{top + plot_h - next_h:.1f}" '
            f'width="{slot * 0.38:.1f}" height="{next_h:.1f}" fill="#1f6b3a"/>'
        )
        parts.append(
            f'<text x="{x + slot / 2:.1f}" y="{height - 4:.0f}" text-anchor="middle" '
            f'font-size="8" fill="#5c564c">{escape(day.label.split()[1] if " " in day.label else day.day[-2:])}</text>'
        )
    svg = (
        f'<svg viewBox="0 0 {width:.0f} {height:.0f}" role="img" aria-label="Delivered payload by day">'
        f"{''.join(parts)}</svg>"
    )
    legend = (
        '<span><i class="swatch" style="background:#1e4d7b"></i>booked</span>'
        '<span><i class="swatch" style="background:#1f6b3a"></i>replanned</span>'
    )
    rows = []
    for day in report.days:
        rows.append(
            f"<li><b>{escape(day.label)}</b><span>"
            f"{escape(gb(day.baseline_bytes))} booked, "
            f"{escape(gb(day.replanned_bytes))} replanned</span></li>"
        )
    return (
        "<h2>Downlink by day</h2>"
        f'<figure>{svg}<div class="legend">{legend}</div>'
        "<figcaption>Payload bytes attributed to LOS. History matches the file. "
        "Future passes use 90% of the information rate on the window that survives.</figcaption></figure>"
        f'<ul class="days">{"".join(rows)}</ul>'
    )


def _wakes(report: Report) -> str:
    if not report.wakes:
        return ""
    blocks: list[str] = []
    for wake in report.wakes:
        if wake.booking_changes == 0:
            detail = "Bookings held. Later passes can still change playback order."
        elif wake.booking_changes == 1:
            detail = "1 booking change."
        else:
            detail = f"{wake.booking_changes} booking changes."
        blocks.append(
            "<article>"
            f"<h3>{escape(wake.at.strftime('%d %b %H:%MZ'))}</h3>"
            f"<p>{escape(wake.summary)}</p>"
            f'<p class="note">{escape(detail)}</p>'
            "</article>"
        )
    return f"<h2>Wakes</h2>{''.join(blocks)}"


def _changes(report: Report) -> str:
    if not report.changes:
        return ""
    items = "".join(f"<li>{escape(row.text)}</li>" for row in report.changes)
    return f'<h2>Bookings</h2><ul class="changes">{items}</ul>'


def _recorders(report: Report) -> str:
    if not report.recorders:
        return ""
    items: list[str] = []
    for row in report.recorders:
        base_free = row.capacity_bytes - row.baseline_peak
        next_free = row.capacity_bytes - row.replanned_peak
        items.append(
            f"<li><b>{escape(row.name)}</b> free at peak {escape(gb(base_free))} → "
            f"{escape(gb(next_free))}. End fill {escape(gb(row.baseline_end))} → "
            f"{escape(gb(row.replanned_end))}.</li>"
        )
    return f'<h2>Recorder</h2><ul class="rec">{"".join(items)}</ul>'


def _footer(report: Report) -> str:
    items = "".join(f"<li>{escape(line)}</li>" for line in report.assumptions)
    extra = ""
    if report.external_passes:
        extra = f"<p>{report.external_passes} external passes were included.</p>"
    return (
        "<footer><h2>Assumptions</h2>"
        f"{extra}<ul>{items}</ul>"
        "<p>Synthetic. Not for operations or pointing.</p></footer>"
    )
