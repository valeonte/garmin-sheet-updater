"""Unit tests for Google Sheets synchronization logic."""

from __future__ import annotations

import logging
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from googleapiclient.errors import HttpError

from garmin_sheet_updater.config import GoogleSheetsConfig
from garmin_sheet_updater.metrics import DailyHealthMetrics
from garmin_sheet_updater.sheets_sync import (
    SheetsAuthError,
    SheetsSyncError,
    build_sheets_service,
    build_structural_requests,
    column_index_to_letter,
    find_header_row,
    make_cell_a1,
    metric_row_to_sheet_values,
    parse_sheet_snapshot,
    parse_sleep_duration_hours,
    plan_sheet_sync,
    quote_sheet_title,
    sleep_seconds_to_hours,
    sync_metrics_to_sheets,
)


def _sample_sheet_values(*, include_prepopulated_formulas: bool = True) -> list[list[Any]]:
    """Build a realistic Daily Dashboard grid mirroring the live spreadsheet layout."""
    rows: list[list[Any]] = [
        [],
        ["", "Fitness & Nutrition Tracker — Daily Dashboard"],
        [],
        ["", "Physio Targets Reference", "Calories"],
        ["", "Target", "<= 2,000 kcal/day"],
        [],
        [],
        [],
        [
            "",
            "Date",
            "Weight (kg)",
            "Calories (kcal)",
            "Cal Target Met",
            "Protein (g)",
            "Protein Target Met",
            "Carbs (g)",
            "Fat (g)",
            "Steps",
            "Steps Target Met",
            "Sleep (hrs)",
            "Sleep Target Met",
            "Lifting Done?",
            "Weekly Lifting Count",
            "Basketball Done?",
            "Weekly Basketball Count",
            "Resting HR (bpm)",
            "Sleep Score",
            "Body Fat (%)",
            "Notes",
        ],
        [
            "",
            "2026-12-19",
            100.98,
            '=IF(B10="","",SUMIF(Food!B:B,B10,Food!E:E))',
            '=IF(D10<=2000,"Yes","No")',
            '=IF(B10="","",SUMIF(Food!B:B,B10,Food!F:F))',
            '=IF(F10>=150,"Yes","No")',
            '=IF(B10="","",SUMIF(Food!B:B,B10,Food!G:G))',
            '=IF(B10="","",SUMIF(Food!B:B,B10,Food!H:H))',
            6029,
            '=IF(J10>=10000,"Yes","No")',
            7.57,
            '=IF(L10>=8,"Yes","No")',
            "Yes",
            '=COUNTIFS($B$10:$B$42,">="&(B10-6))',
            "",
            '=COUNTIFS($B$10:$B$42,">="&(B10-6))',
            56,
            56,
            0.211,
            "felt great",
        ],
        [
            "",
            "2026-12-20",
            "",
            '=IF(B11="","",SUMIF(Food!B:B,B11,Food!E:E))',
            '=IF(D11<=2000,"Yes","No")',
            '=IF(B11="","",SUMIF(Food!B:B,B11,Food!F:F))',
            '=IF(F11>=150,"Yes","No")',
            '=IF(B11="","",SUMIF(Food!B:B,B11,Food!G:G))',
            '=IF(B11="","",SUMIF(Food!B:B,B11,Food!H:H))',
            10792,
            '=IF(J11>=10000,"Yes","No")',
            "",
            '=IF(L11>=8,"Yes","No")',
            "",
            '=COUNTIFS($B$10:$B$42,">="&(B11-6))',
            "",
            '=COUNTIFS($B$10:$B$42,">="&(B11-6))',
            54,
            66,
            "",
            "",
        ],
    ]
    if include_prepopulated_formulas:
        # Row 12 already has formulas pre-filled, with an empty Date cell.
        rows.append(
            [
                "",
                "",
                "",
                '=IF(B12="","",SUMIF(Food!B:B,B12,Food!E:E))',
                '=IF(D12<=2000,"Yes","No")',
                '=IF(B12="","",SUMIF(Food!B:B,B12,Food!F:F))',
                '=IF(F12>=150,"Yes","No")',
                '=IF(B12="","",SUMIF(Food!B:B,B12,Food!G:G))',
                '=IF(B12="","",SUMIF(Food!B:B,B12,Food!H:H))',
                "",
                '=IF(J12>=10000,"Yes","No")',
                "",
                '=IF(L12>=8,"Yes","No")',
                "",
                '=COUNTIFS($B$10:$B$42,">="&(B12-6))',
                "",
                '=COUNTIFS($B$10:$B$42,">="&(B12-6))',
            ]
        )
    return rows


class FakeHttpResponse:
    def __init__(self, status: int, reason: str = "Error") -> None:
        self.status = status
        self.reason = reason


class FakeRequest:
    def __init__(self, fn: Any) -> None:
        self._fn = fn

    def execute(self) -> Any:
        return self._fn()


class FakeSheetsService:
    """In-memory mock for Google Sheets API v4 client."""

    def __init__(
        self,
        *,
        values: list[list[Any]],
        sheet_tab: str = "Daily Dashboard",
        sheet_id: int = 0,
        row_count: int = 100,
        get_failures: list[Exception] | None = None,
        batch_update_failures: list[Exception] | None = None,
    ) -> None:
        self.grid_values = values
        self.sheet_tab = sheet_tab
        self.sheet_id = sheet_id
        self.row_count = row_count
        self.get_failures = list(get_failures or [])
        self.batch_update_failures = list(batch_update_failures or [])
        self.structural_calls: list[dict[str, Any]] = []
        self.value_update_calls: list[dict[str, Any]] = []

    def spreadsheets(self) -> FakeSheetsService:
        return self

    def get(self, **kwargs: Any) -> FakeRequest:
        def _run() -> dict[str, Any]:
            if self.get_failures:
                raise self.get_failures.pop(0)
            return {
                "sheets": [
                    {
                        "properties": {
                            "sheetId": self.sheet_id,
                            "title": self.sheet_tab,
                            "gridProperties": {"rowCount": self.row_count},
                        }
                    }
                ]
            }

        return FakeRequest(_run)

    def batchUpdate(self, *, spreadsheetId: str, body: dict[str, Any]) -> FakeRequest:  # noqa: N802, N803
        def _run() -> dict[str, Any]:
            if self.batch_update_failures:
                raise self.batch_update_failures.pop(0)
            self.structural_calls.append({"spreadsheetId": spreadsheetId, "body": body})
            return {"spreadsheetId": spreadsheetId}

        return FakeRequest(_run)

    def values(self) -> _FakeValuesResource:
        return _FakeValuesResource(self)


class _FakeValuesResource:
    def __init__(self, parent: FakeSheetsService) -> None:
        self._parent = parent

    def get(self, **kwargs: Any) -> FakeRequest:
        return FakeRequest(lambda: {"values": self._parent.grid_values})

    def batchUpdate(self, *, spreadsheetId: str, body: dict[str, Any]) -> FakeRequest:  # noqa: N802, N803
        def _run() -> dict[str, Any]:
            if self._parent.batch_update_failures:
                raise self._parent.batch_update_failures.pop(0)
            self._parent.value_update_calls.append({"spreadsheetId": spreadsheetId, "body": body})
            return {"totalUpdatedCells": len(body.get("data", []))}

        return FakeRequest(_run)


def test_column_index_and_a1_helpers() -> None:
    assert column_index_to_letter(0) == "A"
    assert column_index_to_letter(1) == "B"
    assert column_index_to_letter(25) == "Z"
    assert column_index_to_letter(26) == "AA"
    assert column_index_to_letter(27) == "AB"
    with pytest.raises(ValueError, match="non-negative"):
        column_index_to_letter(-1)

    assert quote_sheet_title("Daily Dashboard") == "'Daily Dashboard'"
    assert quote_sheet_title("Joe's Sheet") == "'Joe''s Sheet'"
    assert make_cell_a1("Daily Dashboard", 10, 2) == "'Daily Dashboard'!C10"


def test_sleep_duration_conversions() -> None:
    assert sleep_seconds_to_hours(None) is None
    assert sleep_seconds_to_hours(7 * 3600 + 34 * 60) == 7.57
    assert parse_sleep_duration_hours("7h 34m") == 7.57
    assert parse_sleep_duration_hours("8h") == 8.0
    assert parse_sleep_duration_hours("45m") == 0.75
    with pytest.raises(ValueError, match="Invalid sleep duration"):
        parse_sleep_duration_hours("invalid")
    with pytest.raises(ValueError, match="Invalid sleep duration"):
        parse_sleep_duration_hours("   ")


def test_metric_row_to_sheet_values_skips_missing() -> None:
    full = DailyHealthMetrics(
        calendar_date=date(2026, 12, 19),
        weight_kg=100.984,
        steps=10792,
        sleep_seconds=7 * 3600 + 34 * 60,
        resting_hr=54,
        sleep_score=66,
        body_fat_pct=21.1,
        basketball_done=True,
    )
    assert metric_row_to_sheet_values(full) == {
        "Weight (kg)": 100.98,
        "Steps": 10792,
        "Sleep (hrs)": 7.57,
        "Resting HR (bpm)": 54,
        "Sleep Score": 66,
        "Body Fat (%)": "21.10%",
        "Basketball Done?": "Yes",
    }

    partial = DailyHealthMetrics(
        calendar_date=date(2026, 12, 20),
        steps=5000,
        basketball_done=False,
    )
    assert metric_row_to_sheet_values(partial) == {"Steps": 5000}


def test_find_header_row_supports_reordered_columns_and_detects_missing() -> None:
    reordered = [
        ["Title Row"],
        [
            "Date",
            "Body Fat (%)",
            "Sleep Score",
            "Resting HR (bpm)",
            "Sleep (hrs)",
            "Steps",
            "Weight (kg)",
        ],
    ]
    row_num, header_map, min_col, max_col = find_header_row(reordered)
    assert row_num == 2
    assert header_map["Date"] == 0
    assert header_map["Body Fat (%)"] == 1
    assert header_map["Weight (kg)"] == 6
    assert (min_col, max_col) == (0, 6)

    with pytest.raises(SheetsSyncError, match="Could not find"):
        find_header_row([["Only", "Title"]])

    with pytest.raises(SheetsSyncError, match="missing required columns"):
        find_header_row([["Date", "Weight (kg)"]])


def test_plan_sheet_sync_idempotent_non_destructive_and_partial_metrics() -> None:
    snapshot = parse_sheet_snapshot(
        _sample_sheet_values(),
        sheet_id=0,
        sheet_tab="Daily Dashboard",
        row_count=100,
    )

    # 2026-12-19 is completely unchanged -> skipped.
    # 2026-12-20 has new weight + sleep and missing body fat -> updates only Weight & Sleep,
    # leaving Steps/HR/Score untouched.
    metrics = [
        DailyHealthMetrics(
            calendar_date=date(2026, 12, 19),
            weight_kg=100.98,
            steps=6029,
            sleep_seconds=7 * 3600 + 34 * 60,
            resting_hr=56,
            sleep_score=56,
            body_fat_pct=21.1,
        ),
        DailyHealthMetrics(
            calendar_date=date(2026, 12, 20),
            weight_kg=100.5,
            steps=None,
            sleep_seconds=8 * 3600,
            resting_hr=54,
            sleep_score=66,
            body_fat_pct=None,
        ),
    ]

    plan = plan_sheet_sync(snapshot, metrics)
    assert plan.created_rows == ()
    assert plan.skipped_dates == (date(2026, 12, 19),)
    assert plan.updated_dates == (date(2026, 12, 20),)
    assert [(u.a1_range, u.new_value) for u in plan.cell_updates] == [
        ("'Daily Dashboard'!C11", 100.5),
        ("'Daily Dashboard'!L11", 8.0),
    ]


def test_plan_sheet_sync_updates_basketball_done_idempotently_and_skips_missing_column() -> None:
    values = _sample_sheet_values()
    # Set 2026-12-19 Basketball Done? (col 15 / P) to "Yes" and 2026-12-20 to "No".
    values[9][15] = "Yes"
    values[10][15] = "No"
    snapshot = parse_sheet_snapshot(
        values,
        sheet_id=0,
        sheet_tab="Daily Dashboard",
        row_count=100,
    )

    # 2026-12-19 already "Yes" -> skipped (idempotent).
    # 2026-12-20 had "No" but Garmin recorded basketball -> updated to "Yes".
    plan = plan_sheet_sync(
        snapshot,
        [
            DailyHealthMetrics(calendar_date=date(2026, 12, 19), basketball_done=True),
            DailyHealthMetrics(calendar_date=date(2026, 12, 20), basketball_done=True),
        ],
    )
    assert plan.skipped_dates == (date(2026, 12, 19),)
    assert plan.updated_dates == (date(2026, 12, 20),)
    assert [(u.a1_range, u.old_value, u.new_value) for u in plan.cell_updates] == [
        ("'Daily Dashboard'!P11", "No", "Yes"),
    ]

    # When basketball_done is None, an existing "Yes" is never overwritten.
    preserve_plan = plan_sheet_sync(
        snapshot,
        [DailyHealthMetrics(calendar_date=date(2026, 12, 19), basketball_done=None)],
    )
    assert preserve_plan.cell_updates == ()
    assert preserve_plan.skipped_dates == (date(2026, 12, 19),)

    # Sheet without optional "Basketball Done?" column gracefully skips that field.
    minimal_snapshot = parse_sheet_snapshot(
        [
            [
                "Date",
                "Weight (kg)",
                "Steps",
                "Sleep (hrs)",
                "Resting HR (bpm)",
                "Sleep Score",
                "Body Fat (%)",
            ],
            ["2026-12-19", 100.0, 5000, 7.5, 55, 70, "20.00%"],
        ],
        sheet_id=0,
        sheet_tab="Daily Dashboard",
        row_count=10,
    )
    minimal_plan = plan_sheet_sync(
        minimal_snapshot,
        [DailyHealthMetrics(calendar_date=date(2026, 12, 19), basketball_done=True)],
    )
    assert minimal_plan.cell_updates == ()
    assert minimal_plan.skipped_dates == (date(2026, 12, 19),)


def test_plan_sheet_sync_adds_future_dates_one_by_one_and_preserves_prepopulated_formulas() -> None:
    snapshot = parse_sheet_snapshot(
        _sample_sheet_values(include_prepopulated_formulas=True),
        sheet_id=0,
        sheet_tab="Daily Dashboard",
        row_count=12,
    )

    # Last sheet date is 2026-12-20 (row 11).
    # Row 12 already has formulas; Row 13 does not and exceeds row_count=12!
    # Syncing 2026-12-22 must create 2026-12-21 (row 12) and 2026-12-22 (row 13) one by one.
    metrics = [
        DailyHealthMetrics(
            calendar_date=date(2026, 12, 22),
            steps=11200,
            resting_hr=52,
        )
    ]

    plan = plan_sheet_sync(snapshot, metrics)
    assert len(plan.created_rows) == 2

    row12 = plan.created_rows[0]
    assert row12.row_number == 12
    assert row12.calendar_date == date(2026, 12, 21)
    # Row 12 already had formulas, so nothing needs to be copied over them.
    assert row12.formula_col_indices == ()
    assert row12.copy_format is False

    row13 = plan.created_rows[1]
    assert row13.row_number == 13
    assert row13.calendar_date == date(2026, 12, 22)
    assert row13.template_row_number == 11
    assert row13.copy_format is True
    # All 10 formula columns detected dynamically from row 11.
    assert row13.formula_col_indices == (3, 4, 5, 6, 7, 8, 10, 12, 14, 16)

    requests = build_structural_requests(snapshot, plan.created_rows)
    # Must append 1 row (13 - 12), copy format for row 13, and copy 5 contiguous formula spans.
    assert requests[0] == {"appendDimension": {"sheetId": 0, "dimension": "ROWS", "length": 1}}
    paste_types = [r["copyPaste"]["pasteType"] for r in requests[1:]]
    assert paste_types[0] == "PASTE_FORMAT"
    assert all(pt == "PASTE_FORMULA" for pt in paste_types[1:])
    # Contiguous spans of (3,4,5,6,7,8, 10, 12, 14, 16) -> 5 spans.
    assert len(paste_types[1:]) == 5

    # Date written to both row 12 and row 13, metrics only to row 13.
    assert [(u.a1_range, u.new_value) for u in plan.cell_updates] == [
        ("'Daily Dashboard'!B12", "2026-12-21"),
        ("'Daily Dashboard'!B13", "2026-12-22"),
        ("'Daily Dashboard'!J13", 11200),
        ("'Daily Dashboard'!R13", 52),
    ]


def test_plan_sheet_sync_handles_empty_table_missing_past_and_formula_guard() -> None:
    # 1. Completely empty table below header row.
    empty_values = [
        [
            "Date",
            "Weight (kg)",
            "Steps",
            "Sleep (hrs)",
            "Resting HR (bpm)",
            "Sleep Score",
            "Body Fat (%)",
        ]
    ]
    empty_snapshot = parse_sheet_snapshot(
        empty_values,
        sheet_id=5,
        sheet_tab="Daily Dashboard",
        row_count=50,
    )
    assert plan_sheet_sync(empty_snapshot, []).created_rows == ()

    plan_empty = plan_sheet_sync(
        empty_snapshot,
        [DailyHealthMetrics(calendar_date=date(2026, 12, 22), steps=8000)],
    )
    assert len(plan_empty.created_rows) == 1
    assert plan_empty.created_rows[0].row_number == 2
    assert plan_empty.created_rows[0].template_row_number is None
    assert build_structural_requests(empty_snapshot, plan_empty.created_rows) == []

    # 2. Missing past date + formula in a metric column + serial date parsing.
    guarded_values = [
        [
            "Date",
            "Weight (kg)",
            "Steps",
            "Sleep (hrs)",
            "Resting HR (bpm)",
            "Sleep Score",
            "Body Fat (%)",
        ],
        [46375, "=C2*2", "6,029", "7.57", 56, 56, "21.10%"],  # 46375 == 2026-12-19
    ]
    guarded_snapshot = parse_sheet_snapshot(
        guarded_values,
        sheet_id=0,
        sheet_tab="Daily Dashboard",
        row_count=50,
    )
    assert date(2026, 12, 19) in guarded_snapshot.date_to_row
    plan_guarded = plan_sheet_sync(
        guarded_snapshot,
        [
            DailyHealthMetrics(calendar_date=date(2026, 12, 10), steps=1000),
            DailyHealthMetrics(
                calendar_date=date(2026, 12, 19),
                weight_kg=99.0,  # protected formula cell!
                steps=6029,
                sleep_seconds=7 * 3600 + 34 * 60,
                resting_hr=56,
                sleep_score=56,
                body_fat_pct=21.1,
            ),
        ],
    )
    assert plan_guarded.missing_past_dates == (date(2026, 12, 10),)
    assert plan_guarded.formula_protected_cells == ("'Daily Dashboard'!B2",)
    assert plan_guarded.cell_updates == ()


def test_sync_metrics_to_sheets_dry_run_and_write_paths(caplog: pytest.LogCaptureFixture) -> None:
    service = FakeSheetsService(values=_sample_sheet_values(include_prepopulated_formulas=False))
    config = GoogleSheetsConfig(spreadsheet_id="sheet-123", sheet_tab="Daily Dashboard")
    metrics = [
        DailyHealthMetrics(calendar_date=date(2026, 12, 20), weight_kg=100.25),
        DailyHealthMetrics(calendar_date=date(2026, 12, 21), steps=9500, body_fat_pct=20.9),
    ]

    with caplog.at_level(logging.INFO):
        dry_summary = sync_metrics_to_sheets(metrics, config, dry_run=True, service=service)
    assert dry_summary.dry_run is True
    assert len(dry_summary.created_rows) == 1
    assert len(dry_summary.updated_cells) == 4
    assert service.structural_calls == []
    assert service.value_update_calls == []
    assert "[DRY RUN]" in caplog.text

    live_summary = sync_metrics_to_sheets(metrics, config, dry_run=False, service=service)
    assert live_summary.dry_run is False
    assert len(service.structural_calls) == 1
    assert len(service.value_update_calls) == 1
    body = service.value_update_calls[0]["body"]
    assert body["valueInputOption"] == "USER_ENTERED"
    assert {item["range"]: item["values"] for item in body["data"]} == {
        "'Daily Dashboard'!C11": [[100.25]],
        "'Daily Dashboard'!B12": [["2026-12-21"]],
        "'Daily Dashboard'!J12": [[9500]],
        "'Daily Dashboard'!T12": [["20.90%"]],
    }


def test_sync_metrics_to_sheets_noop_when_already_up_to_date(
    caplog: pytest.LogCaptureFixture,
) -> None:
    service = FakeSheetsService(values=_sample_sheet_values())
    config = GoogleSheetsConfig(spreadsheet_id="sheet-123")
    metrics = [
        DailyHealthMetrics(
            calendar_date=date(2026, 12, 19),
            weight_kg=100.98,
            steps=6029,
            sleep_seconds=7 * 3600 + 34 * 60,
            resting_hr=56,
            sleep_score=56,
            body_fat_pct=21.1,
        )
    ]

    with caplog.at_level(logging.INFO):
        summary = sync_metrics_to_sheets(metrics, config, service=service)
    assert summary.updated_cells == ()
    assert service.structural_calls == []
    assert service.value_update_calls == []
    assert "already up to date" in caplog.text


def test_sync_metrics_to_sheets_retries_transient_errors_and_raises_on_fatal() -> None:
    transient_429 = HttpError(FakeHttpResponse(429, "Rate Limit"), b"rate limit")  # type: ignore[arg-type]
    sleeps: list[float] = []
    service = FakeSheetsService(
        values=_sample_sheet_values(),
        get_failures=[transient_429, OSError("connection reset")],
    )
    config = GoogleSheetsConfig(spreadsheet_id="sheet-123")
    summary = sync_metrics_to_sheets(
        [DailyHealthMetrics(calendar_date=date(2026, 12, 20), weight_kg=100.1)],
        config,
        service=service,
        sleep_fn=sleeps.append,
    )
    assert sleeps == [1.0, 2.0]
    assert len(summary.updated_cells) == 1

    # Non-retryable 403 fails immediately without sleeping.
    forbidden = HttpError(FakeHttpResponse(403, "Forbidden"), b"forbidden")  # type: ignore[arg-type]
    bad_service = FakeSheetsService(values=_sample_sheet_values(), get_failures=[forbidden])
    bad_sleeps: list[float] = []
    with pytest.raises(SheetsSyncError, match="HTTP 403"):
        sync_metrics_to_sheets([], config, service=bad_service, sleep_fn=bad_sleeps.append)
    assert bad_sleeps == []

    # Missing tab error.
    wrong_tab_service = FakeSheetsService(values=_sample_sheet_values(), sheet_tab="Other Tab")
    with pytest.raises(SheetsSyncError, match="not found"):
        sync_metrics_to_sheets([], config, service=wrong_tab_service)

    # Missing sheet id error.
    with pytest.raises(SheetsAuthError, match="GOOGLE_SHEET_ID"):
        sync_metrics_to_sheets([], GoogleSheetsConfig(), service=service)


def test_build_sheets_service_validation_and_construction(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with pytest.raises(SheetsAuthError, match="GOOGLE_SHEET_ID"):
        build_sheets_service(GoogleSheetsConfig())

    with pytest.raises(SheetsAuthError, match="GOOGLE_SERVICE_ACCOUNT_FILE"):
        build_sheets_service(GoogleSheetsConfig(spreadsheet_id="sheet-1"))

    missing_file = tmp_path / "missing.json"
    with pytest.raises(SheetsAuthError, match="not found"):
        build_sheets_service(
            GoogleSheetsConfig(spreadsheet_id="sheet-1", service_account_file=missing_file)
        )

    bad_json = tmp_path / "bad.json"
    bad_json.write_text("{not json", encoding="utf-8")
    with pytest.raises(SheetsAuthError, match="Failed to load"):
        build_sheets_service(
            GoogleSheetsConfig(spreadsheet_id="sheet-1", service_account_file=bad_json)
        )

    good_file = tmp_path / "sa.json"
    good_file.write_text("{}", encoding="utf-8")
    sentinel_creds = object()
    sentinel_service = object()

    monkeypatch.setattr(
        "garmin_sheet_updater.sheets_sync.service_account.Credentials.from_service_account_file",
        lambda path, *, scopes: sentinel_creds,
    )
    monkeypatch.setattr(
        "garmin_sheet_updater.sheets_sync.build",
        lambda api, version, *, credentials, cache_discovery: (
            sentinel_service
            if (api == "sheets" and version == "v4" and credentials is sentinel_creds)
            else None
        ),
    )

    assert (
        build_sheets_service(
            GoogleSheetsConfig(spreadsheet_id="sheet-1", service_account_file=good_file)
        )
        is sentinel_service
    )
