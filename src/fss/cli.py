"""Command line for the Helios fleet plan."""

from __future__ import annotations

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
from fss.scenario import run_helios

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
) -> None:
    """Print baseline against the replanned week."""
    report = _load(source)
    _print(report)


@app.command("plan")
def plan_command(
    source: Path | None = typer.Argument(
        None, help="Canonical timeline JSON. Defaults to the Helios week vendored in sire."
    ),
    html: Path | None = typer.Option(None, "--html", help="Write the self-contained plan page."),
    json_out: Path | None = typer.Option(None, "--json", help="Write the plan report as JSON."),
) -> None:
    """Write the comparison page and the headline deltas."""
    report = _load(source)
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
    cost = report.cost_usd
    conflict = report.station_conflict_seconds
    deadline = report.deadline_fraction
    free = report.recorder_free_bytes
    typer.echo(f"Payload delivered     {gb(delivered.baseline)} -> {gb(delivered.replanned)}")
    typer.echo(f"Customer latency      {hours(latency.baseline)} -> {hours(latency.replanned)}")
    typer.echo(
        f"Deadline hit          {percent(deadline.baseline)} -> {percent(deadline.replanned)}"
    )
    typer.echo(f"Booking cost saved    {money(cost.baseline - cost.replanned)}")
    typer.echo(
        "Station conflict      "
        f"{minutes_label(conflict.baseline)} -> {minutes_label(conflict.replanned)}"
    )
    typer.echo(f"Recorder free at peak {gb(free.baseline)} -> {gb(free.replanned)}")
    typer.echo()
    for note in report.notes:
        typer.echo(note)
    typer.echo()
    for wake in report.wakes:
        typer.echo(f"{wake.id}  {wake.booking_changes} booking changes")


def _load(source: Path | None) -> Report:
    if source is not None and not source.is_file():
        _fail(f"not a file: {source}")
    try:
        dataset = load_timeline(source)
    except (GsdaError, OSError, ValueError) as exc:
        _fail(str(exc))
    return run_helios(dataset)


def _fail(message: str) -> NoReturn:
    typer.echo(message, err=True)
    raise typer.Exit(1)
