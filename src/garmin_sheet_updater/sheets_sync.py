"""Non-destructive, idempotent Google Sheets synchronization for Daily Dashboard metrics."""

from __future__ import annotations

import logging
import math
import re
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

from google.oauth2 import service_account
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

from garmin_sheet_updater.config import GoogleSheetsConfig
from garmin_sheet_updater.metrics import DailyHealthMetrics

SHEETS_SCOPES: tuple[str, ...] = ("https://www.googleapis.com/auth/spreadsheets",)

DATE_HEADER = "Date"
WEIGHT_HEADER = "Weight (kg)"
STEPS_HEADER = "Steps"
SLEEP_HEADER = "Sleep (hrs)"
RESTING_HR_HEADER = "Resting HR (bpm)"
SLEEP_SCORE_HEADER = "Sleep Score"
BODY_FAT_HEADER = "Body Fat (%)"
BASKETBALL_DONE_HEADER = "Basketball Done?"

METRIC_HEADERS: tuple[str, ...] = (
    WEIGHT_HEADER,
    STEPS_HEADER,
    SLEEP_HEADER,
    RESTING_HR_HEADER,
    SLEEP_SCORE_HEADER,
    BODY_FAT_HEADER,
)
OPTIONAL_METRIC_HEADERS: tuple[str, ...] = (BASKETBALL_DONE_HEADER,)
REQUIRED_HEADERS: tuple[str, ...] = (DATE_HEADER, *METRIC_HEADERS)

RETRYABLE_HTTP_STATUS_CODES: frozenset[int] = frozenset({429, 500, 502, 503, 504})
DEFAULT_MAX_RETRY_ATTEMPTS = 4
DEFAULT_RETRY_BASE_DELAY_SECONDS = 1.0

_SLEEP_DURATION_RE = re.compile(
    r"^\s*(?:(?P<hours>\d+)\s*h)?\s*(?:(?P<minutes>\d+)\s*m)?\s*$",
    re.IGNORECASE,
)
_SHEETS_EPOCH = date(1899, 12, 30)


class SheetsSyncError(RuntimeError):
    """Raised when reading from or writing to Google Sheets fails."""


class SheetsAuthError(SheetsSyncError):
    """Raised when Google Service Account credentials or sheet configuration are missing/invalid."""


@dataclass(frozen=True, slots=True)
class CellUpdate:
    """A single planned or executed cell write in Google Sheets."""

    row_number: int
    col_index: int
    header: str
    a1_range: str
    old_value: Any
    new_value: int | float | str


@dataclass(frozen=True, slots=True)
class RowCreation:
    """A planned or executed new date row below the last existing date."""

    row_number: int
    calendar_date: date
    template_row_number: int | None
    formula_col_indices: tuple[int, ...]
    copy_format: bool


@dataclass(frozen=True, slots=True)
class SheetSnapshot:
    """Parsed structure and current contents of the target Google Sheet tab."""

    sheet_id: int
    sheet_tab: str
    row_count: int
    header_row_number: int
    header_map: dict[str, int]
    table_min_col: int
    table_max_col: int
    date_to_row: dict[date, int]
    rows_by_number: dict[int, list[Any]]
    last_date: date | None
    last_date_row: int | None


@dataclass(frozen=True, slots=True)
class SyncPlan:
    """Complete deterministic plan of structural row updates and value writes."""

    created_rows: tuple[RowCreation, ...]
    cell_updates: tuple[CellUpdate, ...]
    updated_dates: tuple[date, ...]
    skipped_dates: tuple[date, ...]
    missing_past_dates: tuple[date, ...]
    formula_protected_cells: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class SyncSummary:
    """Summary returned after running (or dry-running) a Google Sheets sync."""

    spreadsheet_id: str
    sheet_tab: str
    dry_run: bool
    created_rows: tuple[RowCreation, ...]
    updated_cells: tuple[CellUpdate, ...]
    updated_dates: tuple[date, ...]
    skipped_dates: tuple[date, ...]
    missing_past_dates: tuple[date, ...]
    formula_protected_cells: tuple[str, ...]


def column_index_to_letter(index: int) -> str:
    """Convert a 0-based column index to A1 column letters (0 -> 'A', 26 -> 'AA')."""
    if index < 0:
        raise ValueError(f"Column index must be non-negative, got {index}.")
    letters: list[str] = []
    current = index + 1
    while current > 0:
        current, remainder = divmod(current - 1, 26)
        letters.append(chr(ord("A") + remainder))
    return "".join(reversed(letters))


def quote_sheet_title(title: str) -> str:
    """Quote a worksheet title safely for A1 range notation."""
    escaped = title.replace("'", "''")
    return f"'{escaped}'"


def make_cell_a1(sheet_tab: str, row_number: int, col_index: int) -> str:
    """Build an A1 cell range like `'Daily Dashboard'!C12`."""
    col_letter = column_index_to_letter(col_index)
    return f"{quote_sheet_title(sheet_tab)}!{col_letter}{row_number}"


def sleep_seconds_to_hours(sleep_seconds: int | None) -> float | None:
    """Convert total sleep seconds to decimal hours rounded to 2 decimal places."""
    if sleep_seconds is None:
        return None
    return round(sleep_seconds / 3600.0, 2)


def parse_sleep_duration_hours(duration: str) -> float:
    """Convert a string like `'7h 34m'` to decimal hours rounded to 2 decimal places."""
    match = _SLEEP_DURATION_RE.match(duration)
    if not match or (match.group("hours") is None and match.group("minutes") is None):
        raise ValueError(f"Invalid sleep duration string: {duration!r}")
    hours = int(match.group("hours") or 0)
    minutes = int(match.group("minutes") or 0)
    return round(hours + minutes / 60.0, 2)


def _is_missing_value(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, str):
        cleaned = value.strip()
        return cleaned == "" or cleaned == "-"
    return False


def _parse_sheet_date(value: Any) -> date | None:
    if isinstance(value, str):
        cleaned = value.strip()
        if not cleaned:
            return None
        try:
            return date.fromisoformat(cleaned[:10])
        except ValueError:
            return None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        days = int(value)
        if 1 <= days <= 200000:
            return _SHEETS_EPOCH + timedelta(days=days)
    return None


def _is_formula(value: Any) -> bool:
    return isinstance(value, str) and value.startswith("=")


def metric_row_to_sheet_values(row: DailyHealthMetrics) -> dict[str, int | float | str]:
    """Map non-null API metrics from a `DailyHealthMetrics` row to sheet column values."""
    values: dict[str, int | float | str] = {}

    if not _is_missing_value(row.weight_kg):
        assert row.weight_kg is not None
        values[WEIGHT_HEADER] = round(float(row.weight_kg), 2)

    if not _is_missing_value(row.steps):
        assert row.steps is not None
        values[STEPS_HEADER] = int(row.steps)

    sleep_hours = sleep_seconds_to_hours(row.sleep_seconds)
    if sleep_hours is not None:
        values[SLEEP_HEADER] = sleep_hours

    if not _is_missing_value(row.resting_hr):
        assert row.resting_hr is not None
        values[RESTING_HR_HEADER] = int(row.resting_hr)

    if not _is_missing_value(row.sleep_score):
        assert row.sleep_score is not None
        values[SLEEP_SCORE_HEADER] = int(row.sleep_score)

    if not _is_missing_value(row.body_fat_pct):
        assert row.body_fat_pct is not None
        values[BODY_FAT_HEADER] = f"{float(row.body_fat_pct):.2f}%"

    if row.basketball_done is True:
        values[BASKETBALL_DONE_HEADER] = "Yes"

    return values


def _parse_numeric(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        cleaned = value.strip().replace(",", "")
        if not cleaned:
            return None
        if cleaned.endswith("%"):
            try:
                return float(cleaned[:-1]) / 100.0
            except ValueError:
                return None
        try:
            return float(cleaned)
        except ValueError:
            return None
    return None


def _cell_matches(header: str, existing: Any, planned: int | float | str) -> bool:
    """Return True if `existing` already represents the same value as `planned`."""
    if _is_missing_value(existing):
        return False

    if header == DATE_HEADER:
        existing_date = _parse_sheet_date(existing)
        planned_date = _parse_sheet_date(planned)
        return existing_date is not None and existing_date == planned_date

    if header == BODY_FAT_HEADER:
        existing_num = _parse_numeric(existing)
        planned_num = _parse_numeric(planned)
        if existing_num is None or planned_num is None:
            return False
        return math.isclose(existing_num, planned_num, rel_tol=0.0, abs_tol=1e-6)

    if header in (WEIGHT_HEADER, SLEEP_HEADER):
        existing_num = _parse_numeric(existing)
        planned_num = _parse_numeric(planned)
        if existing_num is None or planned_num is None:
            return False
        return math.isclose(existing_num, planned_num, rel_tol=0.0, abs_tol=1e-6)

    if header in (STEPS_HEADER, RESTING_HR_HEADER, SLEEP_SCORE_HEADER):
        existing_num = _parse_numeric(existing)
        planned_num = _parse_numeric(planned)
        if existing_num is None or planned_num is None:
            return False
        return round(existing_num) == round(planned_num)

    return str(existing).strip() == str(planned).strip()


def _get_cell(rows_by_number: Mapping[int, Sequence[Any]], row_number: int, col_index: int) -> Any:
    row = rows_by_number.get(row_number)
    if row is None or col_index >= len(row):
        return ""
    return row[col_index]


def find_header_row(
    values: Sequence[Sequence[Any]],
) -> tuple[int, dict[str, int], int, int]:
    """Locate the table header row containing `Date` and map header names to 0-based column indices.

    Returns `(header_row_number_1_based, header_map, table_min_col, table_max_col)`.
    """
    best_candidate: tuple[int, dict[str, int], int, int] | None = None
    best_required_count = -1

    for row_idx, raw_row in enumerate(values, start=1):
        header_map: dict[str, int] = {}
        non_empty_cols: list[int] = []
        for col_idx, cell in enumerate(raw_row):
            if not isinstance(cell, str):
                continue
            label = cell.strip()
            if not label:
                continue
            non_empty_cols.append(col_idx)
            if label not in header_map:
                header_map[label] = col_idx

        if DATE_HEADER not in header_map:
            continue

        matched_required = sum(1 for h in REQUIRED_HEADERS if h in header_map)
        if matched_required > best_required_count:
            best_required_count = matched_required
            best_candidate = (row_idx, header_map, min(non_empty_cols), max(non_empty_cols))

    if best_candidate is None:
        raise SheetsSyncError(f"Could not find a table header row containing '{DATE_HEADER}'.")

    row_number, header_map, min_col, max_col = best_candidate
    missing = [header for header in REQUIRED_HEADERS if header not in header_map]
    if missing:
        raise SheetsSyncError(
            f"Header row {row_number} is missing required columns: {', '.join(missing)}."
        )

    return row_number, header_map, min_col, max_col


def parse_sheet_snapshot(
    values: Sequence[Sequence[Any]],
    *,
    sheet_id: int,
    sheet_tab: str,
    row_count: int,
) -> SheetSnapshot:
    """Parse raw sheet values (fetched with `FORMULA` + `FORMATTED_STRING`) into a snapshot."""
    header_row_number, header_map, min_col, max_col = find_header_row(values)
    date_col = header_map[DATE_HEADER]

    rows_by_number: dict[int, list[Any]] = {
        idx: list(raw_row) for idx, raw_row in enumerate(values, start=1)
    }

    date_to_row: dict[date, int] = {}
    last_date: date | None = None
    last_date_row: int | None = None

    for row_number in range(header_row_number + 1, len(values) + 1):
        cell_val = _get_cell(rows_by_number, row_number, date_col)
        parsed_day = _parse_sheet_date(cell_val)
        if parsed_day is None:
            continue
        date_to_row[parsed_day] = row_number
        if last_date is None or parsed_day >= last_date:
            last_date = parsed_day
            last_date_row = row_number

    return SheetSnapshot(
        sheet_id=sheet_id,
        sheet_tab=sheet_tab,
        row_count=row_count,
        header_row_number=header_row_number,
        header_map=header_map,
        table_min_col=min_col,
        table_max_col=max_col,
        date_to_row=date_to_row,
        rows_by_number=rows_by_number,
        last_date=last_date,
        last_date_row=last_date_row,
    )


def _detect_formula_columns(
    rows_by_number: Mapping[int, Sequence[Any]],
    row_number: int,
) -> tuple[int, ...]:
    row = rows_by_number.get(row_number, ())
    return tuple(col_idx for col_idx, val in enumerate(row) if _is_formula(val))


def plan_sheet_sync(
    snapshot: SheetSnapshot,
    metrics: Sequence[DailyHealthMetrics],
) -> SyncPlan:
    """Compute the minimal, non-destructive set of row creations and cell updates."""
    if not metrics:
        return SyncPlan(
            created_rows=(),
            cell_updates=(),
            updated_dates=(),
            skipped_dates=(),
            missing_past_dates=(),
            formula_protected_cells=(),
        )

    # Deduplicate by date (last row for a given date wins) and order chronologically.
    deduped: dict[date, DailyHealthMetrics] = {row.calendar_date: row for row in metrics}
    ordered_metrics = [deduped[day] for day in sorted(deduped)]

    date_col = snapshot.header_map[DATE_HEADER]
    effective_date_to_row = dict(snapshot.date_to_row)
    created_rows: list[RowCreation] = []
    cell_updates: list[CellUpdate] = []

    max_metric_date = ordered_metrics[-1].calendar_date
    min_metric_date = ordered_metrics[0].calendar_date

    # Add missing future dates one by one chronologically after the sheet's last date.
    dates_to_append: list[date] = []
    next_row_number: int
    template_row_number: int | None
    template_formula_cols: tuple[int, ...] = ()

    if snapshot.last_date is not None and snapshot.last_date_row is not None:
        next_row_number = snapshot.last_date_row + 1
        template_row_number = snapshot.last_date_row
        template_formula_cols = _detect_formula_columns(
            snapshot.rows_by_number,
            template_row_number,
        )
        if max_metric_date > snapshot.last_date:
            cursor = snapshot.last_date + timedelta(days=1)
            while cursor <= max_metric_date:
                dates_to_append.append(cursor)
                cursor += timedelta(days=1)
    else:
        next_row_number = snapshot.header_row_number + 1
        template_row_number = None
        cursor = min_metric_date
        while cursor <= max_metric_date:
            dates_to_append.append(cursor)
            cursor += timedelta(days=1)

    created_date_set: set[date] = set()
    for new_day in dates_to_append:
        row_num = next_row_number
        next_row_number += 1

        existing_row = snapshot.rows_by_number.get(row_num, ())
        existing_has_any_formula = any(_is_formula(v) for v in existing_row)
        missing_formula_cols = tuple(
            col_idx
            for col_idx in template_formula_cols
            if not _is_formula(_get_cell(snapshot.rows_by_number, row_num, col_idx))
        )
        copy_format = template_row_number is not None and not existing_has_any_formula

        created_rows.append(
            RowCreation(
                row_number=row_num,
                calendar_date=new_day,
                template_row_number=template_row_number,
                formula_col_indices=missing_formula_cols,
                copy_format=copy_format,
            )
        )
        effective_date_to_row[new_day] = row_num
        created_date_set.add(new_day)

        cell_updates.append(
            CellUpdate(
                row_number=row_num,
                col_index=date_col,
                header=DATE_HEADER,
                a1_range=make_cell_a1(snapshot.sheet_tab, row_num, date_col),
                old_value=_get_cell(snapshot.rows_by_number, row_num, date_col),
                new_value=new_day.isoformat(),
            )
        )

    updated_dates: list[date] = []
    skipped_dates: list[date] = []
    missing_past_dates: list[date] = []
    formula_protected_cells: list[str] = []

    for metric in ordered_metrics:
        day = metric.calendar_date
        row_num = effective_date_to_row.get(day)
        if row_num is None:
            missing_past_dates.append(day)
            continue

        mapped_values = metric_row_to_sheet_values(metric)
        row_changed = day in created_date_set

        for header, new_value in mapped_values.items():
            col_idx = snapshot.header_map.get(header)
            if col_idx is None:
                continue
            existing_val = _get_cell(snapshot.rows_by_number, row_num, col_idx)
            a1 = make_cell_a1(snapshot.sheet_tab, row_num, col_idx)

            if _is_formula(existing_val):
                formula_protected_cells.append(a1)
                continue

            if _cell_matches(header, existing_val, new_value):
                continue

            cell_updates.append(
                CellUpdate(
                    row_number=row_num,
                    col_index=col_idx,
                    header=header,
                    a1_range=a1,
                    old_value=existing_val,
                    new_value=new_value,
                )
            )
            row_changed = True

        if row_changed:
            updated_dates.append(day)
        else:
            skipped_dates.append(day)

    return SyncPlan(
        created_rows=tuple(created_rows),
        cell_updates=tuple(cell_updates),
        updated_dates=tuple(updated_dates),
        skipped_dates=tuple(skipped_dates),
        missing_past_dates=tuple(missing_past_dates),
        formula_protected_cells=tuple(formula_protected_cells),
    )


def _group_contiguous_indices(indices: Sequence[int]) -> list[tuple[int, int]]:
    """Collapse sorted column indices into `(start_inclusive, end_exclusive)` spans."""
    if not indices:
        return []
    sorted_cols = sorted(set(indices))
    spans: list[tuple[int, int]] = []
    start = prev = sorted_cols[0]
    for col in sorted_cols[1:]:
        if col == prev + 1:
            prev = col
        else:
            spans.append((start, prev + 1))
            start = prev = col
    spans.append((start, prev + 1))
    return spans


def build_structural_requests(
    snapshot: SheetSnapshot,
    created_rows: Sequence[RowCreation],
) -> list[dict[str, Any]]:
    """Build Google Sheets `spreadsheets.batchUpdate` requests for new rows and formula copies."""
    if not created_rows:
        return []

    requests: list[dict[str, Any]] = []
    max_needed_row = max(row.row_number for row in created_rows)
    if max_needed_row > snapshot.row_count:
        requests.append(
            {
                "appendDimension": {
                    "sheetId": snapshot.sheet_id,
                    "dimension": "ROWS",
                    "length": max_needed_row - snapshot.row_count,
                }
            }
        )

    for creation in created_rows:
        if creation.template_row_number is None:
            continue
        src_row_idx = creation.template_row_number - 1
        dst_row_idx = creation.row_number - 1

        if creation.copy_format:
            requests.append(
                {
                    "copyPaste": {
                        "source": {
                            "sheetId": snapshot.sheet_id,
                            "startRowIndex": src_row_idx,
                            "endRowIndex": src_row_idx + 1,
                            "startColumnIndex": snapshot.table_min_col,
                            "endColumnIndex": snapshot.table_max_col + 1,
                        },
                        "destination": {
                            "sheetId": snapshot.sheet_id,
                            "startRowIndex": dst_row_idx,
                            "endRowIndex": dst_row_idx + 1,
                            "startColumnIndex": snapshot.table_min_col,
                            "endColumnIndex": snapshot.table_max_col + 1,
                        },
                        "pasteType": "PASTE_FORMAT",
                    }
                }
            )

        for start_col, end_col in _group_contiguous_indices(creation.formula_col_indices):
            requests.append(
                {
                    "copyPaste": {
                        "source": {
                            "sheetId": snapshot.sheet_id,
                            "startRowIndex": src_row_idx,
                            "endRowIndex": src_row_idx + 1,
                            "startColumnIndex": start_col,
                            "endColumnIndex": end_col,
                        },
                        "destination": {
                            "sheetId": snapshot.sheet_id,
                            "startRowIndex": dst_row_idx,
                            "endRowIndex": dst_row_idx + 1,
                            "startColumnIndex": start_col,
                            "endColumnIndex": end_col,
                        },
                        "pasteType": "PASTE_FORMULA",
                    }
                }
            )

    return requests


def _http_error_status(exc: HttpError) -> int | None:
    resp = getattr(exc, "resp", None)
    status = getattr(resp, "status", None)
    if isinstance(status, int):
        return status
    status_code = getattr(exc, "status_code", None)
    return status_code if isinstance(status_code, int) else None


def _execute_with_retry(
    request_fn: Callable[[], Any],
    *,
    operation: str,
    max_attempts: int = DEFAULT_MAX_RETRY_ATTEMPTS,
    base_delay: float = DEFAULT_RETRY_BASE_DELAY_SECONDS,
    sleep_fn: Callable[[float], None] = time.sleep,
    logger: logging.Logger | None = None,
) -> Any:
    """Execute a Google Sheets API call with exponential backoff on transient failures."""
    last_exc: Exception | None = None
    for attempt in range(max_attempts):
        try:
            return request_fn()
        except HttpError as exc:
            status = _http_error_status(exc)
            last_exc = exc
            if status in RETRYABLE_HTTP_STATUS_CODES and attempt + 1 < max_attempts:
                delay = base_delay * (2**attempt)
                if logger is not None:
                    logger.warning(
                        "Transient Google Sheets API error (HTTP %s) during %s; "
                        "retrying in %.1fs (attempt %d/%d).",
                        status,
                        operation,
                        delay,
                        attempt + 1,
                        max_attempts,
                    )
                sleep_fn(delay)
                continue
            raise SheetsSyncError(
                f"Google Sheets API error during {operation} (HTTP {status or 'unknown'}): {exc}"
            ) from exc
        except OSError as exc:
            last_exc = exc
            if attempt + 1 < max_attempts:
                delay = base_delay * (2**attempt)
                if logger is not None:
                    logger.warning(
                        "Network error during %s (%s); retrying in %.1fs (attempt %d/%d).",
                        operation,
                        exc,
                        delay,
                        attempt + 1,
                        max_attempts,
                    )
                sleep_fn(delay)
                continue
            raise SheetsSyncError(f"Network error during {operation}: {exc}") from exc

    raise SheetsSyncError(f"Google Sheets API {operation} failed: {last_exc}")


def build_sheets_service(config: GoogleSheetsConfig) -> Any:
    """Authenticate via Service Account JSON key and return a Google Sheets v4 service client."""
    if not config.spreadsheet_id:
        raise SheetsAuthError(
            "Missing Google Sheet ID. Set GOOGLE_SHEET_ID in your environment or .env file, "
            "or pass --sheet-id."
        )
    if config.service_account_file is None:
        raise SheetsAuthError(
            "Missing Google Service Account key file. Set GOOGLE_SERVICE_ACCOUNT_FILE in your "
            "environment or .env file, or pass --service-account-file."
        )
    if not config.service_account_file.is_file():
        raise SheetsAuthError(
            f"Google Service Account key file not found: {config.service_account_file}"
        )

    try:
        credentials = service_account.Credentials.from_service_account_file(
            str(config.service_account_file),
            scopes=list(SHEETS_SCOPES),
        )
    except Exception as exc:
        raise SheetsAuthError(
            f"Failed to load Google Service Account credentials from "
            f"{config.service_account_file}: {exc}"
        ) from exc

    return build("sheets", "v4", credentials=credentials, cache_discovery=False)


def _fetch_sheet_snapshot(
    service: Any,
    *,
    spreadsheet_id: str,
    sheet_tab: str,
    sleep_fn: Callable[[float], None],
    logger: logging.Logger | None,
) -> SheetSnapshot:
    meta = _execute_with_retry(
        lambda: (
            service.spreadsheets()
            .get(
                spreadsheetId=spreadsheet_id,
                fields="sheets.properties(sheetId,title,gridProperties.rowCount)",
            )
            .execute()
        ),
        operation="spreadsheets.get",
        sleep_fn=sleep_fn,
        logger=logger,
    )

    sheets = meta.get("sheets", []) if isinstance(meta, Mapping) else []
    target_props: Mapping[str, Any] | None = None
    for entry in sheets:
        props = entry.get("properties", {}) if isinstance(entry, Mapping) else {}
        if props.get("title") == sheet_tab:
            target_props = props
            break

    if target_props is None:
        available = [
            str(entry.get("properties", {}).get("title", ""))
            for entry in sheets
            if isinstance(entry, Mapping)
        ]
        raise SheetsSyncError(
            f"Worksheet tab '{sheet_tab}' not found in spreadsheet '{spreadsheet_id}'. "
            f"Available tabs: {', '.join(available) or '(none)'}."
        )

    sheet_id = int(target_props["sheetId"])
    grid_props = target_props.get("gridProperties", {})
    row_count = int(grid_props.get("rowCount", 0))

    values_resp = _execute_with_retry(
        lambda: (
            service.spreadsheets()
            .values()
            .get(
                spreadsheetId=spreadsheet_id,
                range=quote_sheet_title(sheet_tab),
                valueRenderOption="FORMULA",
                dateTimeRenderOption="FORMATTED_STRING",
            )
            .execute()
        ),
        operation="spreadsheets.values.get",
        sleep_fn=sleep_fn,
        logger=logger,
    )
    raw_values = values_resp.get("values", []) if isinstance(values_resp, Mapping) else []
    return parse_sheet_snapshot(
        raw_values,
        sheet_id=sheet_id,
        sheet_tab=sheet_tab,
        row_count=row_count,
    )


def _log_plan(
    logger: logging.Logger,
    *,
    plan: SyncPlan,
    sheet_tab: str,
    dry_run: bool,
) -> None:
    prefix = "[DRY RUN] " if dry_run else ""

    for missing_day in plan.missing_past_dates:
        logger.warning(
            "%sDate %s is earlier than the last sheet date and not present in '%s'; skipping.",
            prefix,
            missing_day.isoformat(),
            sheet_tab,
        )

    for protected_a1 in plan.formula_protected_cells:
        logger.warning(
            "%sCell %s contains a formula and will not be overwritten.",
            prefix,
            protected_a1,
        )

    for creation in plan.created_rows:
        logger.info(
            "%sCreate row %d for %s (copy %d formula column(s), copy_format=%s).",
            prefix,
            creation.row_number,
            creation.calendar_date.isoformat(),
            len(creation.formula_col_indices),
            creation.copy_format,
        )

    updates_by_row: dict[int, list[CellUpdate]] = {}
    for update in plan.cell_updates:
        updates_by_row.setdefault(update.row_number, []).append(update)

    for row_number in sorted(updates_by_row):
        changes = ", ".join(
            f"{u.header}: {u.old_value!r} -> {u.new_value!r}" for u in updates_by_row[row_number]
        )
        logger.info("%sRow %d updates: %s", prefix, row_number, changes)

    if plan.skipped_dates:
        skipped_list = ", ".join(d.isoformat() for d in plan.skipped_dates)
        logger.info(
            "%sSkipped %d unchanged/empty date(s): %s",
            prefix,
            len(plan.skipped_dates),
            skipped_list,
        )


def sync_metrics_to_sheets(
    metrics: Sequence[DailyHealthMetrics],
    config: GoogleSheetsConfig,
    *,
    dry_run: bool = False,
    service: Any | None = None,
    logger: logging.Logger | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> SyncSummary:
    """Sync daily health metrics into the configured Google Sheet tab."""
    log = logger or logging.getLogger("garmin_sheet_updater.sheets_sync")
    if not config.spreadsheet_id:
        raise SheetsAuthError(
            "Missing Google Sheet ID. Set GOOGLE_SHEET_ID in your environment or .env file, "
            "or pass --sheet-id."
        )

    sheets_service = service if service is not None else build_sheets_service(config)
    snapshot = _fetch_sheet_snapshot(
        sheets_service,
        spreadsheet_id=config.spreadsheet_id,
        sheet_tab=config.sheet_tab,
        sleep_fn=sleep_fn,
        logger=log,
    )

    plan = plan_sheet_sync(snapshot, metrics)
    _log_plan(log, plan=plan, sheet_tab=config.sheet_tab, dry_run=dry_run)

    if dry_run:
        log.info(
            "[DRY RUN] Planned %d new row(s) and %d cell update(s) across %d date(s) "
            "(%d unchanged/skipped). No changes written.",
            len(plan.created_rows),
            len(plan.cell_updates),
            len(plan.updated_dates),
            len(plan.skipped_dates),
        )
    elif not plan.created_rows and not plan.cell_updates:
        log.info(
            "Sheet '%s' is already up to date (%d date(s) checked, 0 writes).",
            config.sheet_tab,
            len(plan.skipped_dates),
        )
    else:
        structural_requests = build_structural_requests(snapshot, plan.created_rows)
        if structural_requests:
            _execute_with_retry(
                lambda: (
                    sheets_service.spreadsheets()
                    .batchUpdate(
                        spreadsheetId=config.spreadsheet_id,
                        body={"requests": structural_requests},
                    )
                    .execute()
                ),
                operation="spreadsheets.batchUpdate",
                sleep_fn=sleep_fn,
                logger=log,
            )

        if plan.cell_updates:
            value_data = [
                {"range": update.a1_range, "values": [[update.new_value]]}
                for update in plan.cell_updates
            ]
            _execute_with_retry(
                lambda: (
                    sheets_service.spreadsheets()
                    .values()
                    .batchUpdate(
                        spreadsheetId=config.spreadsheet_id,
                        body={
                            "valueInputOption": "USER_ENTERED",
                            "data": value_data,
                        },
                    )
                    .execute()
                ),
                operation="spreadsheets.values.batchUpdate",
                sleep_fn=sleep_fn,
                logger=log,
            )

        log.info(
            "Synced '%s': created %d row(s), wrote %d cell(s) across %d date(s), skipped %d.",
            config.sheet_tab,
            len(plan.created_rows),
            len(plan.cell_updates),
            len(plan.updated_dates),
            len(plan.skipped_dates),
        )

    return SyncSummary(
        spreadsheet_id=config.spreadsheet_id,
        sheet_tab=config.sheet_tab,
        dry_run=dry_run,
        created_rows=plan.created_rows,
        updated_cells=plan.cell_updates,
        updated_dates=plan.updated_dates,
        skipped_dates=plan.skipped_dates,
        missing_past_dates=plan.missing_past_dates,
        formula_protected_cells=plan.formula_protected_cells,
    )
