"""Unified daily health metrics combining Garmin (sleep, resting HR, activities) and Withings."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from garmin_sheet_updater.garmin_client import (
    DEFAULT_MAX_RETRY_ATTEMPTS,
    DEFAULT_RETRY_BASE_DELAY_SECONDS,
    execute_garmin_with_retry,
)
from garmin_sheet_updater.withings_client import WithingsMeasureType, scale_withings_measure

ACTIVITIES_PAGE_SIZE = 50

BODY_MEASURE_FIELD_MAP: dict[int, str] = {
    int(WithingsMeasureType.WEIGHT): "weight_kg",
    int(WithingsMeasureType.FAT_RATIO): "body_fat_pct",
    int(WithingsMeasureType.FAT_MASS_WEIGHT): "fat_mass_kg",
    int(WithingsMeasureType.MUSCLE_MASS): "muscle_mass_kg",
    int(WithingsMeasureType.BONE_MASS): "bone_mass_kg",
}


@dataclass(frozen=True, slots=True)
class DailyHealthMetrics:
    """Normalized daily health row merged across Garmin and Withings."""

    calendar_date: date
    # Garmin
    sleep_seconds: int | None = None
    deep_sleep_seconds: int | None = None
    light_sleep_seconds: int | None = None
    rem_sleep_seconds: int | None = None
    awake_sleep_seconds: int | None = None
    sleep_score: int | None = None
    resting_hr: int | None = None
    basketball_done: bool | None = None
    # Withings
    steps: int | None = None
    weight_kg: float | None = None
    body_fat_pct: float | None = None
    fat_mass_kg: float | None = None
    muscle_mass_kg: float | None = None
    bone_mass_kg: float | None = None

    def to_dict(self) -> dict[str, Any]:
        """Serialize this daily row into a flat JSON-friendly dictionary."""
        return {
            "date": self.calendar_date.isoformat(),
            "sleep_seconds": self.sleep_seconds,
            "deep_sleep_seconds": self.deep_sleep_seconds,
            "light_sleep_seconds": self.light_sleep_seconds,
            "rem_sleep_seconds": self.rem_sleep_seconds,
            "awake_sleep_seconds": self.awake_sleep_seconds,
            "sleep_score": self.sleep_score,
            "resting_hr": self.resting_hr,
            "basketball_done": self.basketball_done,
            "steps": self.steps,
            "weight_kg": self.weight_kg,
            "body_fat_pct": self.body_fat_pct,
            "fat_mass_kg": self.fat_mass_kg,
            "muscle_mass_kg": self.muscle_mass_kg,
            "bone_mass_kg": self.bone_mass_kg,
        }


def _optional_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return round(value)
    return None


def _parse_date(raw: Any) -> date | None:
    if not isinstance(raw, str):
        return None
    try:
        return date.fromisoformat(raw[:10])
    except ValueError:
        return None


def _resolve_timezone(tz_name: Any) -> timezone | ZoneInfo:
    if isinstance(tz_name, str) and tz_name.strip():
        try:
            return ZoneInfo(tz_name.strip())
        except ZoneInfoNotFoundError:
            return UTC
    return UTC


def extract_garmin_sleep_by_date(payload: Any) -> dict[date, dict[str, int | None]]:
    """Extract sleep duration, stage durations, and score by date from Garmin sleep summaries."""
    items = payload if isinstance(payload, list) else []
    by_date: dict[date, dict[str, int | None]] = {}
    for entry in items:
        if not isinstance(entry, Mapping):
            continue
        day = _parse_date(entry.get("calendarDate"))
        if day is None:
            continue
        scores = entry.get("sleepScores")
        overall_score = (
            scores.get("overall", {}).get("value")
            if isinstance(scores, Mapping) and isinstance(scores.get("overall"), Mapping)
            else None
        )
        by_date[day] = {
            "sleep_seconds": _optional_int(entry.get("sleepTimeSeconds")),
            "deep_sleep_seconds": _optional_int(entry.get("deepSleepSeconds")),
            "light_sleep_seconds": _optional_int(entry.get("lightSleepSeconds")),
            "rem_sleep_seconds": _optional_int(entry.get("remSleepSeconds")),
            "awake_sleep_seconds": _optional_int(entry.get("awakeSleepSeconds")),
            "sleep_score": _optional_int(overall_score),
        }
    return by_date


def extract_garmin_resting_hr_by_date(payload: Any) -> dict[date, int | None]:
    """Extract daily resting heart rate by date from Garmin `get_daily_summaries` payload."""
    if isinstance(payload, Mapping) and isinstance(payload.get("data"), list):
        items = payload["data"]
    elif isinstance(payload, list):
        items = payload
    else:
        items = []

    by_date: dict[date, int | None] = {}
    for entry in items:
        if not isinstance(entry, Mapping):
            continue
        day = _parse_date(entry.get("calendarDate"))
        if day is None:
            continue
        hr = entry.get("heartRate")
        if isinstance(hr, Mapping):
            resting = _optional_int(hr.get("restingValue"))
        else:
            resting = _optional_int(entry.get("restingHeartRate"))
        by_date[day] = resting
    return by_date


def is_basketball_activity(activity: Mapping[str, Any]) -> bool:
    """Return True if a Garmin activity summary represents a basketball session."""
    activity_type = activity.get("activityType")
    if isinstance(activity_type, Mapping):
        type_key = activity_type.get("typeKey")
        if isinstance(type_key, str) and "basketball" in type_key.lower():
            return True
    elif isinstance(activity_type, str) and "basketball" in activity_type.lower():
        return True

    activity_name = activity.get("activityName")
    return isinstance(activity_name, str) and "basketball" in activity_name.lower()


def extract_garmin_basketball_dates(
    payload: Any,
    *,
    start_date: date | None = None,
    end_date: date | None = None,
) -> set[date]:
    """Extract local calendar dates with at least one logged Garmin basketball activity."""
    if isinstance(payload, Mapping) and isinstance(payload.get("data"), list):
        items = payload["data"]
    elif isinstance(payload, list):
        items = payload
    else:
        items = []

    basketball_dates: set[date] = set()
    for entry in items:
        if not isinstance(entry, Mapping) or not is_basketball_activity(entry):
            continue
        day = (
            _parse_date(entry.get("startTimeLocal"))
            or _parse_date(entry.get("startTimeGMT"))
            or _parse_date(entry.get("calendarDate"))
        )
        if day is None:
            continue
        if start_date is not None and day < start_date:
            continue
        if end_date is not None and day > end_date:
            continue
        basketball_dates.add(day)
    return basketball_dates


def _fetch_garmin_activities(
    garmin_client: Any,
    *,
    start_date: date,
    end_date: date,
    page_size: int = ACTIVITIES_PAGE_SIZE,
    max_retry_attempts: int = DEFAULT_MAX_RETRY_ATTEMPTS,
    retry_base_delay: float = DEFAULT_RETRY_BASE_DELAY_SECONDS,
    sleep_fn: Callable[[float], None] = time.sleep,
    logger: logging.Logger | None = None,
) -> list[Any]:
    """Fetch all Garmin activities in `[start_date, end_date]` across paginated search results."""
    activities: list[Any] = []
    start = 0
    while True:
        page = execute_garmin_with_retry(
            lambda current_start=start: garmin_client.search_activities(
                start=current_start,
                limit=page_size,
                start_date=start_date,
                end_date=end_date,
            ),
            operation="search_activities",
            max_attempts=max_retry_attempts,
            base_delay=retry_base_delay,
            sleep_fn=sleep_fn,
            logger=logger,
        )
        if isinstance(page, Mapping) and isinstance(page.get("data"), list):
            items = page["data"]
        elif isinstance(page, list):
            items = page
        else:
            break

        if not items:
            break
        activities.extend(items)
        if len(items) < page_size:
            break
        start += len(items)
    return activities


def extract_withings_body_comp_by_date(
    payload: Mapping[str, Any],
    *,
    start_date: date,
    end_date: date,
) -> dict[date, dict[str, float | None]]:
    """Extract first-of-day weight and body composition readings from Withings `getmeas`.

    When multiple weigh-ins occur on the same local calendar day, the earliest weigh-in
    is kept (sorted by measurement timestamp, then creation timestamp).
    """
    tz = _resolve_timezone(payload.get("timezone"))
    raw_groups = payload.get("measuregrps")
    if not isinstance(raw_groups, list):
        return {}

    candidates: list[tuple[date, int, int, dict[str, float]]] = []
    for group in raw_groups:
        if not isinstance(group, Mapping):
            continue
        category = group.get("category")
        if category is not None and category != 1:
            continue

        epoch = group.get("date")
        if not isinstance(epoch, (int, float)):
            continue
        local_day = datetime.fromtimestamp(float(epoch), tz=tz).date()
        if not (start_date <= local_day <= end_date):
            continue

        measures = group.get("measures")
        if not isinstance(measures, list):
            continue

        extracted: dict[str, float] = {}
        for measure in measures:
            if not isinstance(measure, Mapping):
                continue
            meas_type = measure.get("type")
            field_name = (
                BODY_MEASURE_FIELD_MAP.get(meas_type) if isinstance(meas_type, int) else None
            )
            if field_name is None:
                continue
            raw_val = measure.get("value")
            raw_unit = measure.get("unit")
            if isinstance(raw_val, (int, float)) and isinstance(raw_unit, int):
                extracted[field_name] = scale_withings_measure(raw_val, raw_unit)

        if not extracted:
            continue

        created_raw = group.get("created")
        created_ts = int(created_raw) if isinstance(created_raw, (int, float)) else int(epoch)
        candidates.append((local_day, int(epoch), created_ts, extracted))

    # Sort chronologically so the first weigh-in of each day wins.
    candidates.sort(key=lambda item: (item[0], item[1], item[2]))

    by_date: dict[date, dict[str, float | None]] = {}
    for local_day, _epoch, _created, extracted in candidates:
        if local_day in by_date:
            continue
        by_date[local_day] = {
            "weight_kg": extracted.get("weight_kg"),
            "body_fat_pct": extracted.get("body_fat_pct"),
            "fat_mass_kg": extracted.get("fat_mass_kg"),
            "muscle_mass_kg": extracted.get("muscle_mass_kg"),
            "bone_mass_kg": extracted.get("bone_mass_kg"),
        }
    return by_date


def extract_withings_steps_by_date(
    activities: Sequence[Mapping[str, Any]],
    *,
    start_date: date,
    end_date: date,
) -> dict[date, int]:
    """Extract daily step totals from Withings `getactivity` records.

    If multiple device records exist for the same calendar date, tracker records
    (`is_tracker=True`) are preferred, breaking ties by the highest step count.
    """
    best_by_date: dict[date, tuple[bool, int]] = {}
    for entry in activities:
        day = _parse_date(entry.get("date"))
        if day is None or not (start_date <= day <= end_date):
            continue
        steps = _optional_int(entry.get("steps"))
        if steps is None:
            continue
        is_tracker = bool(entry.get("is_tracker", False))
        candidate = (is_tracker, steps)
        existing = best_by_date.get(day)
        if existing is None or candidate > existing:
            best_by_date[day] = candidate

    return {day: steps for day, (_is_tracker, steps) in best_by_date.items()}


def fetch_daily_health_metrics(
    *,
    start_date: date,
    end_date: date,
    garmin_client: Any | None = None,
    withings_client: Any | None = None,
    max_retry_attempts: int = DEFAULT_MAX_RETRY_ATTEMPTS,
    retry_base_delay: float = DEFAULT_RETRY_BASE_DELAY_SECONDS,
    sleep_fn: Callable[[float], None] = time.sleep,
    logger: logging.Logger | None = None,
) -> list[DailyHealthMetrics]:
    """Fetch and merge daily health metrics from Garmin and/or Withings over a date range."""
    if end_date < start_date:
        raise ValueError("end_date must be greater than or equal to start_date.")

    sleep_by_date: dict[date, dict[str, int | None]] = {}
    resting_hr_by_date: dict[date, int | None] = {}
    basketball_dates: set[date] = set()
    if garmin_client is not None:
        sleep_payload = execute_garmin_with_retry(
            lambda: garmin_client.get_daily_sleep_summaries(start_date, end_date),
            operation="get_daily_sleep_summaries",
            max_attempts=max_retry_attempts,
            base_delay=retry_base_delay,
            sleep_fn=sleep_fn,
            logger=logger,
        )
        summary_payload = execute_garmin_with_retry(
            lambda: garmin_client.get_daily_summaries(start_date, end_date),
            operation="get_daily_summaries",
            max_attempts=max_retry_attempts,
            base_delay=retry_base_delay,
            sleep_fn=sleep_fn,
            logger=logger,
        )
        activities_payload = _fetch_garmin_activities(
            garmin_client,
            start_date=start_date,
            end_date=end_date,
            max_retry_attempts=max_retry_attempts,
            retry_base_delay=retry_base_delay,
            sleep_fn=sleep_fn,
            logger=logger,
        )
        sleep_by_date = extract_garmin_sleep_by_date(sleep_payload)
        resting_hr_by_date = extract_garmin_resting_hr_by_date(summary_payload)
        basketball_dates = extract_garmin_basketball_dates(
            activities_payload,
            start_date=start_date,
            end_date=end_date,
        )

    body_by_date: dict[date, dict[str, float | None]] = {}
    steps_by_date: dict[date, int] = {}
    if withings_client is not None:
        meas_payload = withings_client.get_body_measurements(start_date, end_date)
        activity_payload = withings_client.get_daily_activity(start_date, end_date)
        body_by_date = extract_withings_body_comp_by_date(
            meas_payload,
            start_date=start_date,
            end_date=end_date,
        )
        steps_by_date = extract_withings_steps_by_date(
            activity_payload,
            start_date=start_date,
            end_date=end_date,
        )

    day_count = (end_date - start_date).days + 1
    rows: list[DailyHealthMetrics] = []
    for offset in range(day_count):
        day = start_date + timedelta(days=offset)
        sleep = sleep_by_date.get(day, {})
        body = body_by_date.get(day, {})
        rows.append(
            DailyHealthMetrics(
                calendar_date=day,
                sleep_seconds=sleep.get("sleep_seconds"),
                deep_sleep_seconds=sleep.get("deep_sleep_seconds"),
                light_sleep_seconds=sleep.get("light_sleep_seconds"),
                rem_sleep_seconds=sleep.get("rem_sleep_seconds"),
                awake_sleep_seconds=sleep.get("awake_sleep_seconds"),
                sleep_score=sleep.get("sleep_score"),
                resting_hr=resting_hr_by_date.get(day),
                basketball_done=True if day in basketball_dates else None,
                steps=steps_by_date.get(day),
                weight_kg=body.get("weight_kg"),
                body_fat_pct=body.get("body_fat_pct"),
                fat_mass_kg=body.get("fat_mass_kg"),
                muscle_mass_kg=body.get("muscle_mass_kg"),
                bone_mass_kg=body.get("bone_mass_kg"),
            )
        )
    return rows


def _fmt_duration(seconds: int | None) -> str:
    if seconds is None:
        return "-"
    hours = seconds // 3600
    minutes = (seconds % 3600) // 60
    return f"{hours}h {minutes:02d}m"


def _fmt_int(value: int | None) -> str:
    return f"{value:,}" if value is not None else "-"


def _fmt_float(value: float | None, *, suffix: str = "") -> str:
    return f"{value:.2f}{suffix}" if value is not None else "-"


def _fmt_bool(value: bool | None) -> str:
    if value is True:
        return "Yes"
    if value is False:
        return "No"
    return "-"


def format_daily_metrics_table(rows: Sequence[DailyHealthMetrics]) -> str:
    """Format daily health metrics as a readable aligned text table."""
    if not rows:
        return "No daily health metrics to display."

    headers = (
        "Date",
        "Sleep",
        "Score",
        "Resting HR",
        "Basketball",
        "Steps",
        "Weight (kg)",
        "Body Fat (%)",
        "Fat (kg)",
        "Muscle (kg)",
        "Bone (kg)",
    )
    table_rows = [
        (
            row.calendar_date.isoformat(),
            _fmt_duration(row.sleep_seconds),
            str(row.sleep_score) if row.sleep_score is not None else "-",
            f"{row.resting_hr} bpm" if row.resting_hr is not None else "-",
            _fmt_bool(row.basketball_done),
            _fmt_int(row.steps),
            _fmt_float(row.weight_kg),
            _fmt_float(row.body_fat_pct, suffix="%"),
            _fmt_float(row.fat_mass_kg),
            _fmt_float(row.muscle_mass_kg),
            _fmt_float(row.bone_mass_kg),
        )
        for row in rows
    ]

    widths = [
        max(len(headers[col]), *(len(r[col]) for r in table_rows)) for col in range(len(headers))
    ]

    def _format_row(cells: Sequence[str]) -> str:
        formatted = [
            cells[0].ljust(widths[0]),
            *(cells[i].rjust(widths[i]) for i in range(1, len(cells))),
        ]
        return " | ".join(formatted)

    start_iso = rows[0].calendar_date.isoformat()
    end_iso = rows[-1].calendar_date.isoformat()
    lines = [
        f"Daily Health Metrics — {start_iso} to {end_iso}",
        "",
        _format_row(headers),
        "-+-".join("-" * width for width in widths),
        *(_format_row(row) for row in table_rows),
    ]
    return "\n".join(lines)
