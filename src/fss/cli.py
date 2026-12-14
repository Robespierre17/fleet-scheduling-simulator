"""Command line for the Helios fleet plan."""

from __future__ import annotations

from datetime import UTC, datetime
from importlib.metadata import version
from pathlib import Path
from typing import NoReturn

import typer
from gsda.errors import GsdaError
from sire.load import load_timeline

from fss.assumptions import assumption_lines
from fss.formatutil import gb, hours, minutes_label, money, percent
from fss.models import Report, dump_report
from fss.page import render_page
from fss.scenario import Wake, helios_wakes, run_helios

app = typer.Typer(
    add_completion=False,
    no_args_is_help=True,
    help="Replan a Helios Imaging week from a gsda timeline.",
)


def _version(value: bool) -> None:
    if value:
        typer.echo(version("fss"))
        raise typer.Exit


@app.callback()
def main(
    version_flag: bool = typer.Option(
        False,
        "--version",
        callback=_version,
        is_eager=True,
        help="Print the package version and exit.",
    ),
) -> None:
    """Replan a Helios Imaging week from a gsda timeline."""


@app.command("summary")
def summary_command(
    source: Path | None = typer.Argument(
        None, help="Canonical timeline JSON. Defaults to the Helios week vendored in sire."
    ),
    wake: str | None = typer.Option(
        None,
        "--wake",
        help="ISO-8601 time that replaces the Tuesday booking review.",
    ),
) -> None:
    """Print baseline against the replanned week."""
    report = _load(source, wake)
    _print(report)


@app.command("plan")
def plan_command(
    source: Path | None = typer.Argument(
        None, help="Canonical timeline JSON. Defaults to the Helios week vendored in sire."
    ),
    html: Path | None = typer.Option(None, "--html", help="Write the self-contained plan page."),
    json_out: Path | None = typer.Option(None, "--json", help="Write the plan report as JSON."),
    wake: str | None = typer.Option(
        None,
        "--wake",
        help="ISO-8601 time that replaces the Tuesday booking review.",
    ),
) -> None:
    """Write the comparison page and the headline deltas."""
    report = _load(source, wake)
    if html is not None:
        html.write_text(render_page(report), encoding="utf-8")
        typer.echo(f"wrote {html}")
    if json_out is not None:
        json_out.write_text(dump_report(report), encoding="utf-8")
        typer.echo(f"wrote {json_out}")
    _print(report)


@app.command("assumptions")
def assumptions_command() -> None:
    """Print the model behind the plan."""
    for line in assumption_lines():
        typer.echo(line)
        typer.echo()


def _print(report: Report) -> None:
    delivered = report.delivered_bytes
    latency = report.latency_seconds
    plain = report.unweighted_latency_seconds
    conflict = report.station_conflict_seconds
    deadline = report.deadline_fraction
    play = report.playback_latency_seconds
    typer.echo("Scheduling, both value-first")
    typer.echo(f"  Payload delivered   {gb(delivered.baseline)} -> {gb(delivered.replanned)}")
    typer.echo(f"  Value-weighted      {hours(latency.baseline)} -> {hours(latency.replanned)}")
    typer.echo(f"  Unweighted          {hours(plain.baseline)} -> {hours(plain.replanned)}")
    typer.echo(
        f"  On time             {percent(deadline.baseline)} -> {percent(deadline.replanned)}"
    )
    typer.echo(f"  Cancelled bookings  {money(report.cost_cancelled_usd)}")
    typer.echo(f"  Trim refunds        {money(report.cost_trimmed_usd)}")
    typer.echo(
        "  Station conflict    "
        f"{minutes_label(conflict.baseline)} -> {minutes_label(conflict.replanned)}"
    )
    typer.echo(
        "Playback policy, booked plan only  "
        f"{hours(play.baseline)} -> {hours(play.replanned)} value-weighted"
    )
    typer.echo()
    for note in report.notes:
        typer.echo(note)
    typer.echo()
    for wake in report.wakes:
        typer.echo(f"{wake.id}  {wake.booking_changes} booking changes")


def _load(source: Path | None, wake: str | None = None) -> Report:
    if source is not None and not source.is_file():
        _fail(f"not a file: {source}")
    try:
        dataset = load_timeline(source)
        wakes = _wakes(wake)
    except (GsdaError, OSError, ValueError) as exc:
        _fail(str(exc))
    return run_helios(dataset, wakes=wakes)


def _wakes(wake: str | None) -> tuple[Wake, ...] | None:
    if wake is None:
        return None
    text = wake.replace("Z", "+00:00")
    moment = datetime.fromisoformat(text)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return helios_wakes(ops_at=moment.astimezone(UTC))


def _fail(message: str) -> NoReturn:
    typer.echo(message, err=True)
    raise typer.Exit(1)
