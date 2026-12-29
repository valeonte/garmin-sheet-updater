"""Unit tests for the CLI entry point."""

from __future__ import annotations

import json
from datetime import UTC, date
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


def test_cli_withings_auth_print_url_only(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("WITHINGS_CLIENT_ID", "cid-1")
    monkeypatch.setenv("WITHINGS_CLIENT_SECRET", "csec-1")
    monkeypatch.setenv("WITHINGS_CALLBACK_URI", "https://example.com/cb")

    exit_code = main(["withings-auth", "--print-url-only"])
    assert exit_code == 0
    out = capsys.readouterr().out
    assert "https://account.withings.com/oauth2_user/authorize2?" in out
    assert "client_id=cid-1" in out


def test_cli_withings_auth_exchanges_code_via_flag_and_prompt(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from garmin_sheet_updater.withings_client import WithingsToken

    seen_exchanges: list[tuple[str, str | None]] = []

    class FakeWithingsClient:
        def __init__(self, config: Any) -> None:
            self.config = config

        def __enter__(self) -> FakeWithingsClient:
            return self

        def __exit__(self, *exc_info: object) -> None:
            return None

        def exchange_authorization_code(
            self,
            code_or_url: str,
            *,
            expected_state: str | None = None,
        ) -> WithingsToken:
            seen_exchanges.append((code_or_url, expected_state))
            return WithingsToken(
                access_token="acc",
                refresh_token="ref",
                expires_at=9999.0,
                scope="user.metrics,user.activity",
                userid="777",
            )

    monkeypatch.setenv("WITHINGS_CLIENT_ID", "cid-1")
    monkeypatch.setenv("WITHINGS_CLIENT_SECRET", "csec-1")
    monkeypatch.setenv("WITHINGS_CALLBACK_URI", "https://example.com/cb")
    monkeypatch.setenv("WITHINGS_TOKEN_CACHE", str(tmp_path / "tokens.json"))
    monkeypatch.setattr("garmin_sheet_updater.cli.WithingsClient", FakeWithingsClient)

    exit_code = main(["withings-auth", "--code", "direct-code-123"])
    assert exit_code == 0
    out = capsys.readouterr().out
    assert "userid=777" in out
    assert seen_exchanges == [("direct-code-123", None)]

    # Interactive prompt path
    monkeypatch.setattr("builtins.input", lambda _prompt: "https://example.com/cb?code=prompted")
    exit_code_prompt = main(["withings-auth"])
    assert exit_code_prompt == 0
    assert seen_exchanges[1][0] == "https://example.com/cb?code=prompted"
    assert seen_exchanges[1][1] is not None


def test_cli_fetch_merged_text_json_and_output(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from datetime import datetime

    class FakeGarmin:
        def __init__(self) -> None:
            self.closed = False

        def get_daily_sleep_summaries(self, start: date, end: date) -> list[dict[str, Any]]:
            return [
                {
                    "calendarDate": "2026-12-22",
                    "sleepTimeSeconds": 25200,
                    "sleepScores": {"overall": {"value": 80}},
                }
            ]

        def get_daily_summaries(self, start: date, end: date) -> dict[str, Any]:
            return {"data": [{"calendarDate": "2026-12-22", "heartRate": {"restingValue": 52}}]}

        def search_activities(
            self,
            *,
            start: int = 0,
            limit: int = 50,
            start_date: date | None = None,
            end_date: date | None = None,
        ) -> list[dict[str, Any]]:
            return [
                {
                    "activityName": "Basketball",
                    "startTimeLocal": "2026-12-22 20:48:49",
                    "activityType": {"typeKey": "basketball"},
                }
            ]

        def close(self) -> None:
            self.closed = True

    class FakeWithings:
        def __init__(self, config: Any) -> None:
            self.config = config
            self.force_refreshed = False
            self.closed = False

        def ensure_access_token(self, *, force_refresh: bool = False) -> str:
            self.force_refreshed = force_refresh
            return "acc"

        def get_body_measurements(self, start: date, end: date) -> dict[str, Any]:
            ts = int(datetime(2026, 12, 22, 8, 0, tzinfo=UTC).timestamp())
            return {
                "timezone": "UTC",
                "measuregrps": [
                    {
                        "category": 1,
                        "date": ts,
                        "measures": [
                            {"type": 1, "value": 81500, "unit": -3},
                            {"type": 6, "value": 1750, "unit": -2},
                            {"type": 76, "value": 63000, "unit": -3},
                            {"type": 88, "value": 3500, "unit": -3},
                        ],
                    }
                ],
            }

        def get_daily_activity(self, start: date, end: date) -> list[dict[str, Any]]:
            return [{"date": "2026-12-22", "steps": 9100, "is_tracker": True}]

        def close(self) -> None:
            self.closed = True

    garmin_inst = FakeGarmin()
    withings_instances: list[FakeWithings] = []

    def _make_withings(config: Any) -> FakeWithings:
        inst = FakeWithings(config)
        withings_instances.append(inst)
        return inst

    monkeypatch.setattr(
        "garmin_sheet_updater.cli.authenticate",
        lambda _cfg, *, force_refresh=False: garmin_inst,
    )
    monkeypatch.setattr("garmin_sheet_updater.cli.WithingsClient", _make_withings)

    out_path = tmp_path / "merged.json"
    exit_code = main(
        [
            "fetch",
            "--start-date",
            "2026-12-22",
            "--end-date",
            "2026-12-22",
            "--force-refresh-token",
            "--output",
            str(out_path),
        ]
    )
    assert exit_code == 0
    assert garmin_inst.closed is True
    assert withings_instances[0].force_refreshed is True
    assert withings_instances[0].closed is True
    text_out = capsys.readouterr().out
    assert "7h 00m" in text_out
    assert "52 bpm" in text_out
    assert "Yes" in text_out
    assert "9,100" in text_out
    assert "81.50" in text_out
    assert f"Saved daily metrics to {out_path}" in text_out
    assert out_path.exists()

    # JSON + single source (--source withings)
    exit_code_json = main(
        ["fetch", "--source", "withings", "--days", "1", "--end-date", "2026-12-22", "--json"]
    )
    assert exit_code_json == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["source"] == "withings"
    assert payload["rows"][0]["steps"] == 9100
    assert payload["rows"][0]["weight_kg"] == 81.5
    assert payload["rows"][0]["resting_hr"] is None


def test_cli_fetch_error_paths(capsys: pytest.CaptureFixture[str]) -> None:
    exit_code = main(["fetch", "--start-date", "2026-12-23", "--end-date", "2026-12-22"])
    assert exit_code == 1
    assert "end-date" in capsys.readouterr().err

    for bad_days in ("0", "-2", "abc"):
        with pytest.raises(SystemExit) as exc_info:
            main(["fetch", "--days", bad_days])
        assert exc_info.value.code == 2
        assert "Invalid integer" in capsys.readouterr().err

    exit_code_conflict = main(["fetch", "--date", "2026-12-22", "--start-date", "2026-12-20"])
    assert exit_code_conflict == 1
    assert "--date cannot be combined" in capsys.readouterr().err


def test_cli_sync_success_dry_run_and_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from garmin_sheet_updater.metrics import DailyHealthMetrics
    from garmin_sheet_updater.sheets_sync import SheetsSyncError, SyncSummary

    seen_pull: list[tuple[date, date]] = []
    seen_sync: list[tuple[Any, bool]] = []

    def _fake_pull(
        args: Any,
        *,
        start_date: date,
        end_date: date,
        logger: Any = None,
    ) -> list[DailyHealthMetrics]:
        seen_pull.append((start_date, end_date))
        return [DailyHealthMetrics(calendar_date=start_date, steps=10500)]

    def _fake_sync(
        rows: Any,
        config: Any,
        *,
        dry_run: bool = False,
        logger: Any = None,
    ) -> SyncSummary:
        seen_sync.append((config, dry_run))
        return SyncSummary(
            spreadsheet_id=config.spreadsheet_id or "",
            sheet_tab=config.sheet_tab,
            dry_run=dry_run,
            created_rows=(),
            updated_cells=(),
            updated_dates=(),
            skipped_dates=(),
            missing_past_dates=(),
            formula_protected_cells=(),
        )

    monkeypatch.setattr("garmin_sheet_updater.cli._pull_metrics", _fake_pull)
    monkeypatch.setattr("garmin_sheet_updater.cli.sync_metrics_to_sheets", _fake_sync)

    log_dir = tmp_path / "logs"
    sa_file = tmp_path / "sa.json"
    sa_file.write_text("{}", encoding="utf-8")

    exit_code = main(
        [
            "sync",
            "--date",
            "2026-12-22",
            "--dry-run",
            "--sheet-id",
            "sheet-xyz",
            "--service-account-file",
            str(sa_file),
            "--tab",
            "Daily Dashboard",
            "--log-dir",
            str(log_dir),
        ]
    )
    assert exit_code == 0
    assert seen_pull == [(date(2026, 12, 22), date(2026, 12, 22))]
    assert seen_sync[0][0].spreadsheet_id == "sheet-xyz"
    assert seen_sync[0][1] is True
    assert list(log_dir.glob("sync-*.log"))

    # Error path logs to stderr and returns exit code 1.
    def _fail_sync(*args: Any, **kwargs: Any) -> SyncSummary:
        raise SheetsSyncError("sheet boom")

    monkeypatch.setattr("garmin_sheet_updater.cli.sync_metrics_to_sheets", _fail_sync)
    exit_code_err = main(["sync", "--days", "3", "--no-log-file", "--sheet-id", "sheet-xyz"])
    assert exit_code_err == 1
    assert "Sync failed: sheet boom" in capsys.readouterr().err


def test_cli_sync_passes_logger_to_clients_and_catches_garmin_api_error(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from garmin_sheet_updater.garmin_client import GarminApiError

    seen_auth_loggers: list[Any] = []
    seen_withings_loggers: list[Any] = []

    class FakeGarmin:
        def get_daily_sleep_summaries(self, start: date, end: date) -> Any:
            raise GarminApiError("Garmin Personal API get_daily_sleep_summaries failed: HTTP 504")

        def close(self) -> None:
            return None

    class FakeWithings:
        def __init__(self, config: Any, *, logger: Any = None) -> None:
            seen_withings_loggers.append(logger)

        def close(self) -> None:
            return None

    def _fake_auth(
        _config: Any,
        *,
        force_refresh: bool = False,
        logger: Any = None,
    ) -> FakeGarmin:
        seen_auth_loggers.append(logger)
        return FakeGarmin()

    monkeypatch.setattr("garmin_sheet_updater.cli.authenticate", _fake_auth)
    monkeypatch.setattr("garmin_sheet_updater.cli.WithingsClient", FakeWithings)

    exit_code = main(["sync", "--days", "1", "--no-log-file", "--sheet-id", "sheet-xyz"])
    assert exit_code == 1
    assert len(seen_auth_loggers) == 1
    assert seen_auth_loggers[0] is not None
    assert len(seen_withings_loggers) == 1
    assert seen_withings_loggers[0] is not None
    assert "Sync failed: Garmin Personal API get_daily_sleep_summaries failed" in (
        capsys.readouterr().err
    )
