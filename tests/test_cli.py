"""Unit tests for the CLI entry point."""

from __future__ import annotations

import json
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
    assert "[sleep] sleep_data -> get_sleep_data" in out
    assert "[sleep] hrv_data -> get_hrv_data" in out
    assert "[daily]" not in out


def test_cli_list_methods(capsys: pytest.CaptureFixture[str]) -> None:
    exit_code = main(["list-methods", "--filter", "hrv"])
    assert exit_code == 0
    out = capsys.readouterr().out
    assert "get_hrv_data(" in out
    assert "Total matching methods:" in out


def test_cli_explore_text_and_snapshot(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    class FakeClient:
        def get_user_summary(self, cdate: str) -> dict[str, Any]:
            return {"calendarDate": cdate, "totalSteps": 12345}

    monkeypatch.setattr(
        "garmin_sheet_updater.cli.authenticate",
        lambda _config, interactive=True: FakeClient(),
    )

    out_file = tmp_path / "out.json"
    exit_code = main(
        [
            "explore",
            "--date",
            "2026-12-22",
            "--probe",
            "user_summary",
            "--output",
            str(out_file),
            "--no-interactive",
        ]
    )

    assert exit_code == 0
    stdout = capsys.readouterr().out
    assert "Garmin Connect Metric Exploration — 2026-12-22" in stdout
    assert "12345" in stdout
    assert f"Saved raw snapshot to {out_file}" in stdout
    assert out_file.exists()


def test_cli_explore_json_output(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    class FakeClient:
        def get_user_summary(self, cdate: str) -> dict[str, Any]:
            return {"calendarDate": cdate, "totalSteps": 5000}

    monkeypatch.setattr(
        "garmin_sheet_updater.cli.authenticate",
        lambda _config, interactive=True: FakeClient(),
    )

    exit_code = main(["explore", "--date", "2026-12-22", "--probe", "user_summary", "--json"])
    assert exit_code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["target_date"] == "2026-12-22"
    assert payload["results"][0]["name"] == "user_summary"
    assert payload["results"][0]["status"] == "ok"


def test_cli_explore_handles_auth_error(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def _fail_auth(_config: Any, interactive: bool = True) -> Any:
        raise GarminAuthError("bad credentials")

    monkeypatch.setattr("garmin_sheet_updater.cli.authenticate", _fail_auth)

    exit_code = main(["explore", "--probe", "user_summary"])
    assert exit_code == 1
    assert "Error: bad credentials" in capsys.readouterr().err


def test_cli_explore_rejects_unknown_probe(capsys: pytest.CaptureFixture[str]) -> None:
    exit_code = main(["explore", "--probe", "not_a_real_probe"])
    assert exit_code == 1
    assert "Unknown probes" in capsys.readouterr().err


def test_cli_explore_rejects_invalid_date(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc_info:
        main(["explore", "--date", "22-12-2026"])
    assert exc_info.value.code == 2
    assert "Invalid date" in capsys.readouterr().err
