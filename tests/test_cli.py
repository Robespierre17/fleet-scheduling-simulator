"""CLI smoke tests."""

from __future__ import annotations

from pathlib import Path

from typer.testing import CliRunner

from fss.cli import app

runner = CliRunner()


def test_summary_and_assumptions() -> None:
    summary = runner.invoke(app, ["summary"])
    assert summary.exit_code == 0, summary.stdout + summary.stderr
    assert "Payload delivered" in summary.stdout
    assert "Station conflict" in summary.stdout
    assumptions = runner.invoke(app, ["assumptions"])
    assert assumptions.exit_code == 0
    assert "one-shot" in assumptions.stdout
    version = runner.invoke(app, ["--version"])
    assert version.exit_code == 0
    assert version.stdout.strip() == "1.0.0"


def test_plan_writes_html_and_json(tmp_path: Path) -> None:
    html = tmp_path / "plan.html"
    document = tmp_path / "plan.json"
    result = runner.invoke(app, ["plan", "--html", str(html), "--json", str(document)])
    assert result.exit_code == 0, result.stdout + result.stderr
    assert html.is_file()
    assert "viewport" in html.read_text(encoding="utf-8")
    assert document.is_file()
    assert '"schema_version": "1.0.0"' in document.read_text(encoding="utf-8")


def test_summary_wake_inside_the_ksat_lead_keeps_the_conflict() -> None:
    result = runner.invoke(app, ["summary", "--wake", "2027-01-23T20:00:00Z"])
    assert result.exit_code == 0, result.stdout + result.stderr
    assert "8 min -> 8 min" in result.stdout


def test_missing_file_fails() -> None:
    result = runner.invoke(app, ["summary", "/tmp/not-a-timeline.json"])
    assert result.exit_code == 1
    assert "not a file" in result.stderr
