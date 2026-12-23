"""Unit tests for the CLI entry point."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from garmin_sheet_updater import __version__
from garmin_sheet_updater.cli import main
from garmin_sheet_updater.garmin_client import GarminAuthError


def test_package_version_is_defined() -> None:
    assert __version__ == "0.1.0"


def test_cli_list_probes(capsys: pytest.CaptureFixture[str]) -> None:
    exit_code = main(["list-probes", "--category", "sleep"])
    assert exit_code == 0
    out = capsys.readouterr().out
    assert "[sleep] daily_sleep -> get_daily_sleep" in out
    assert "[sleep] daily_hrv -> get_daily_hrv" in out
    assert "[daily]" not in out


def test_cli_list_methods(capsys: pytest.CaptureFixture[str]) -> None:
    exit_code = main(["list-methods", "--filter", "hrv"])
    assert exit_code == 0
    out = capsys.readouterr().out
    assert "get_daily_hrv(" in out
    assert "Total matching methods:" in out


def test_cli_explore_text_snapshot_and_closes_client(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    class FakeClient:
        def __init__(self) -> None:
            self.closed = False

        def get_daily_summaries(self, start_date: date, end_date: date) -> dict[str, Any]:
            return {"calendarDate": start_date.isoformat(), "totalSteps": 12345}

        def close(self) -> None:
            self.closed = True

    fake_client = FakeClient()
    seen_force_refresh: list[bool] = []

    def _fake_auth(_config: Any, *, force_refresh: bool = False) -> FakeClient:
        seen_force_refresh.append(force_refresh)
        return fake_client

    monkeypatch.setattr("garmin_sheet_updater.cli.authenticate", _fake_auth)

    out_file = tmp_path / "out.json"
    exit_code = main(
        [
            "explore",
            "--date",
            "2026-12-22",
            "--probe",
            "daily_summaries",
            "--output",
            str(out_file),
            "--force-refresh-token",
        ]
    )

    assert exit_code == 0
    assert seen_force_refresh == [True]
    assert fake_client.closed is True
    stdout = capsys.readouterr().out
    assert "Garmin Personal API Metric Exploration — 2026-12-22" in stdout
    assert "12345" in stdout
    assert f"Saved raw snapshot to {out_file}" in stdout
    assert out_file.exists()


def test_cli_explore_json_output(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    class FakeClient:
        def get_daily_summaries(self, start_date: date, end_date: date) -> dict[str, Any]:
            return {"calendarDate": start_date.isoformat(), "totalSteps": 5000}

    monkeypatch.setattr(
        "garmin_sheet_updater.cli.authenticate",
        lambda _config, *, force_refresh=False: FakeClient(),
    )

    exit_code = main(["explore", "--date", "2026-12-22", "--probe", "daily_summaries", "--json"])
    assert exit_code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["target_date"] == "2026-12-22"
    assert payload["results"][0]["name"] == "daily_summaries"
    assert payload["results"][0]["status"] == "ok"


def test_cli_explore_handles_auth_error(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def _fail_auth(_config: Any, *, force_refresh: bool = False) -> Any:
        raise GarminAuthError("missing API key")

    monkeypatch.setattr("garmin_sheet_updater.cli.authenticate", _fail_auth)

    exit_code = main(["explore", "--probe", "daily_summaries"])
    assert exit_code == 1
    assert "Error: missing API key" in capsys.readouterr().err


def test_cli_explore_rejects_unknown_probe(capsys: pytest.CaptureFixture[str]) -> None:
    exit_code = main(["explore", "--probe", "not_a_real_probe"])
    assert exit_code == 1
    assert "Unknown probes" in capsys.readouterr().err


def test_cli_explore_rejects_invalid_date(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc_info:
        main(["explore", "--date", "22-12-2026"])
    assert exc_info.value.code == 2
    assert "Invalid date" in capsys.readouterr().err
