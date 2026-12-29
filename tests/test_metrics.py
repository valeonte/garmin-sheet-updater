"""Unit tests for unified Garmin + Withings daily health metric merging."""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any

import pytest
from garmin_personal_api import HttpError

from garmin_sheet_updater.metrics import (
    DailyHealthMetrics,
    extract_garmin_basketball_dates,
    extract_garmin_resting_hr_by_date,
    extract_garmin_sleep_by_date,
    extract_withings_body_comp_by_date,
    extract_withings_steps_by_date,
    fetch_daily_health_metrics,
    format_daily_metrics_table,
    is_basketball_activity,
)


def test_extract_garmin_sleep_by_date() -> None:
    payload = [
        {
            "calendarDate": "2026-12-22",
            "sleepTimeSeconds": 26940,
            "deepSleepSeconds": 6540,
            "lightSleepSeconds": 16020,
            "remSleepSeconds": 4380,
            "awakeSleepSeconds": 660,
            "sleepScores": {"overall": {"value": 84, "qualifierKey": "GOOD"}},
        },
        {"calendarDate": "invalid-date", "sleepTimeSeconds": 1000},
        "not-a-dict",
    ]
    result = extract_garmin_sleep_by_date(payload)
    assert result == {
        date(2026, 12, 22): {
            "sleep_seconds": 26940,
            "deep_sleep_seconds": 6540,
            "light_sleep_seconds": 16020,
            "rem_sleep_seconds": 4380,
            "awake_sleep_seconds": 660,
            "sleep_score": 84,
        }
    }
    assert extract_garmin_sleep_by_date(None) == {}


def test_extract_garmin_resting_hr_by_date_supports_wrapped_and_flat_payloads() -> None:
    wrapped = {
        "data": [
            {"calendarDate": "2026-12-22", "heartRate": {"restingValue": 50}},
            {"calendarDate": "2026-12-23", "restingHeartRate": 51},
            {"calendarDate": None, "heartRate": {"restingValue": 99}},
            "ignore-me",
        ]
    }
    assert extract_garmin_resting_hr_by_date(wrapped) == {
        date(2026, 12, 22): 50,
        date(2026, 12, 23): 51,
    }
    flat = [{"calendarDate": "2026-12-22", "heartRate": {"restingValue": True}}]
    assert extract_garmin_resting_hr_by_date(flat) == {date(2026, 12, 22): None}
    assert extract_garmin_resting_hr_by_date({"unexpected": 1}) == {}


def test_is_basketball_activity_and_extract_garmin_basketball_dates() -> None:
    assert is_basketball_activity({"activityType": {"typeKey": "basketball"}}) is True
    assert is_basketball_activity({"activityType": "wheelchair_basketball"}) is True
    assert (
        is_basketball_activity(
            {"activityType": {"typeKey": "other"}, "activityName": "Friday Basketball"}
        )
        is True
    )
    assert (
        is_basketball_activity({"activityType": {"typeKey": "running"}, "activityName": "Easy Run"})
        is False
    )

    payload = [
        # Matched via activityType.typeKey + startTimeLocal
        {
            "activityName": "Evening Session",
            "startTimeLocal": "2026-12-18 20:48:49",
            "activityType": {"typeId": 217, "typeKey": "basketball", "parentTypeId": 206},
        },
        # Matched via activityName + startTimeGMT fallback
        {
            "activityName": "Pickup Basketball",
            "startTimeGMT": "2026-12-20 19:00:00",
            "activityType": {"typeKey": "other"},
        },
        # Matched via calendarDate fallback
        {
            "activityName": "Basketball",
            "calendarDate": "2026-12-21",
        },
        # Out-of-range dates filtered out
        {
            "activityName": "Basketball",
            "startTimeLocal": "2026-12-16 20:00:00",
            "activityType": {"typeKey": "basketball"},
        },
        {
            "activityName": "Basketball",
            "startTimeLocal": "2026-12-24 20:00:00",
            "activityType": {"typeKey": "basketball"},
        },
        # Missing date and non-basketball / non-dict entries ignored
        {"activityName": "Basketball"},
        {"activityName": "Running", "startTimeLocal": "2026-12-19 07:00:00"},
        "not-a-dict",
    ]
    assert extract_garmin_basketball_dates(
        payload,
        start_date=date(2026, 12, 17),
        end_date=date(2026, 12, 23),
    ) == {date(2026, 12, 18), date(2026, 12, 20), date(2026, 12, 21)}

    wrapped = {
        "data": [
            {
                "startTimeLocal": "2026-12-18 20:48:49",
                "activityType": {"typeKey": "basketball"},
            }
        ]
    }
    assert extract_garmin_basketball_dates(wrapped) == {date(2026, 12, 18)}
    assert extract_garmin_basketball_dates({"unexpected": 1}) == set()


def test_extract_withings_body_comp_uses_first_weigh_in_of_day_and_parses_all_fields() -> None:
    morning_ts = int(datetime(2026, 12, 22, 7, 30, tzinfo=UTC).timestamp())
    evening_ts = int(datetime(2026, 12, 22, 20, 15, tzinfo=UTC).timestamp())
    next_day_ts = int(datetime(2026, 12, 23, 8, 0, tzinfo=UTC).timestamp())
    out_of_range_ts = int(datetime(2026, 12, 20, 8, 0, tzinfo=UTC).timestamp())

    payload = {
        "timezone": "UTC",
        "measuregrps": [
            # Evening weigh-in appears first in payload, but morning must still win.
            {
                "category": 1,
                "date": evening_ts,
                "created": evening_ts + 5,
                "measures": [
                    {"type": 1, "value": 81200, "unit": -3},
                    {"type": 6, "value": 1950, "unit": -2},
                ],
            },
            # Morning (first) weigh-in with full body composition.
            {
                "category": 1,
                "date": morning_ts,
                "created": morning_ts + 5,
                "measures": [
                    {"type": 1, "value": 80150, "unit": -3},
                    {"type": 6, "value": 1825, "unit": -2},
                    {"type": 8, "value": 14630, "unit": -3},
                    {"type": 76, "value": 62100, "unit": -3},
                    {"type": 88, "value": 3420, "unit": -3},
                    {"type": 11, "value": 58, "unit": 0},  # HR ignored here
                ],
            },
            # Next day with weight only (body fat / muscle / bone unavailable).
            {
                "category": 1,
                "date": next_day_ts,
                "measures": [{"type": 1, "value": 79900, "unit": -3}],
            },
            # Goal entry (category=2) must be ignored.
            {
                "category": 2,
                "date": next_day_ts - 3600,
                "measures": [{"type": 1, "value": 75000, "unit": -3}],
            },
            # Out of requested range.
            {
                "category": 1,
                "date": out_of_range_ts,
                "measures": [{"type": 1, "value": 82000, "unit": -3}],
            },
            # Malformed entries ignored safely.
            "bad-group",
            {"category": 1, "date": "bad", "measures": []},
            {"category": 1, "date": next_day_ts, "measures": "not-a-list"},
            {"category": 1, "date": next_day_ts, "measures": ["not-a-dict", {"type": 999}]},
        ],
    }

    result = extract_withings_body_comp_by_date(
        payload,
        start_date=date(2026, 12, 22),
        end_date=date(2026, 12, 23),
    )

    assert result == {
        date(2026, 12, 22): {
            "weight_kg": 80.15,
            "body_fat_pct": 18.25,
            "fat_mass_kg": 14.63,
            "muscle_mass_kg": 62.1,
            "bone_mass_kg": 3.42,
        },
        date(2026, 12, 23): {
            "weight_kg": 79.9,
            "body_fat_pct": None,
            "fat_mass_kg": None,
            "muscle_mass_kg": None,
            "bone_mass_kg": None,
        },
    }


def test_extract_withings_body_comp_handles_timezone_and_empty_groups() -> None:
    # 2026-12-22 23:30 UTC is 2026-12-23 00:30 in Europe/Paris
    ts = int(datetime(2026, 12, 22, 23, 30, tzinfo=UTC).timestamp())
    result = extract_withings_body_comp_by_date(
        {
            "timezone": "Europe/Paris",
            "measuregrps": [
                {"category": 1, "date": ts, "measures": [{"type": 1, "value": 750, "unit": -1}]}
            ],
        },
        start_date=date(2026, 12, 23),
        end_date=date(2026, 12, 23),
    )
    assert result[date(2026, 12, 23)]["weight_kg"] == 75.0

    # Unknown timezone falls back cleanly to UTC.
    fallback = extract_withings_body_comp_by_date(
        {
            "timezone": "Not/A_Timezone",
            "measuregrps": [
                {"category": 1, "date": ts, "measures": [{"type": 1, "value": 750, "unit": -1}]}
            ],
        },
        start_date=date(2026, 12, 22),
        end_date=date(2026, 12, 22),
    )
    assert fallback[date(2026, 12, 22)]["weight_kg"] == 75.0

    assert (
        extract_withings_body_comp_by_date(
            {"measuregrps": None},
            start_date=date(2026, 12, 22),
            end_date=date(2026, 12, 22),
        )
        == {}
    )


def test_extract_withings_steps_prefers_tracker_and_filters_dates() -> None:
    activities = [
        {"date": "2026-12-21", "steps": 9999, "is_tracker": True},  # out of range
        {"date": "2026-12-22", "steps": 7500, "is_tracker": False},
        {"date": "2026-12-22", "steps": 6800, "is_tracker": True},  # tracker preferred
        {"date": "2026-12-23", "steps": 4000, "is_tracker": True},
        {"date": "2026-12-23", "steps": 5200, "is_tracker": True},  # higher tie-breaker
        {"date": "2026-12-23", "steps": None, "is_tracker": True},
        {"date": "bad", "steps": 100},
    ]
    steps = extract_withings_steps_by_date(
        activities,
        start_date=date(2026, 12, 22),
        end_date=date(2026, 12, 23),
    )
    assert steps == {date(2026, 12, 22): 6800, date(2026, 12, 23): 5200}


def test_fetch_daily_health_metrics_merges_garmin_and_withings() -> None:
    class FakeGarmin:
        def get_daily_sleep_summaries(self, start: date, end: date) -> list[dict[str, Any]]:
            return [
                {
                    "calendarDate": "2026-12-22",
                    "sleepTimeSeconds": 27000,
                    "deepSleepSeconds": 6000,
                    "lightSleepSeconds": 15000,
                    "remSleepSeconds": 6000,
                    "awakeSleepSeconds": 300,
                    "sleepScores": {"overall": {"value": 84}},
                }
            ]

        def get_daily_summaries(self, start: date, end: date) -> dict[str, Any]:
            return {
                "data": [
                    {"calendarDate": "2026-12-22", "heartRate": {"restingValue": 50}},
                    {"calendarDate": "2026-12-23", "heartRate": {"restingValue": 51}},
                ]
            }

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
                    "activityType": {"typeId": 217, "typeKey": "basketball"},
                }
            ]

    class FakeWithings:
        def get_body_measurements(self, start: date, end: date) -> dict[str, Any]:
            ts = int(datetime(2026, 12, 22, 7, 0, tzinfo=UTC).timestamp())
            return {
                "timezone": "UTC",
                "measuregrps": [
                    {
                        "category": 1,
                        "date": ts,
                        "measures": [
                            {"type": 1, "value": 80000, "unit": -3},
                            {"type": 6, "value": 1800, "unit": -2},
                            {"type": 8, "value": 14400, "unit": -3},
                            {"type": 76, "value": 62000, "unit": -3},
                            {"type": 88, "value": 3600, "unit": -3},
                        ],
                    }
                ],
            }

        def get_daily_activity(self, start: date, end: date) -> list[dict[str, Any]]:
            return [
                {"date": "2026-12-22", "steps": 8100, "is_tracker": True},
                {"date": "2026-12-23", "steps": 5400, "is_tracker": True},
            ]

    rows = fetch_daily_health_metrics(
        start_date=date(2026, 12, 22),
        end_date=date(2026, 12, 23),
        garmin_client=FakeGarmin(),
        withings_client=FakeWithings(),
    )
    assert len(rows) == 2
    assert rows[0] == DailyHealthMetrics(
        calendar_date=date(2026, 12, 22),
        sleep_seconds=27000,
        deep_sleep_seconds=6000,
        light_sleep_seconds=15000,
        rem_sleep_seconds=6000,
        awake_sleep_seconds=300,
        sleep_score=84,
        resting_hr=50,
        basketball_done=True,
        steps=8100,
        weight_kg=80.0,
        body_fat_pct=18.0,
        fat_mass_kg=14.4,
        muscle_mass_kg=62.0,
        bone_mass_kg=3.6,
    )
    assert rows[0].to_dict()["date"] == "2026-12-22"
    assert rows[0].to_dict()["basketball_done"] is True
    assert rows[1].resting_hr == 51
    assert rows[1].basketball_done is None
    assert rows[1].steps == 5400
    assert rows[1].weight_kg is None

    table = format_daily_metrics_table(rows)
    assert "Daily Health Metrics — 2026-12-22 to 2026-12-23" in table
    assert "Basketball" in table
    assert "Yes" in table
    assert "7h 30m" in table
    assert "50 bpm" in table
    assert "8,100" in table
    assert "80.00" in table
    assert "18.00%" in table
    assert "62.00" in table
    assert "3.60" in table


def test_fetch_daily_health_metrics_paginates_activities_and_handles_edge_pages() -> None:
    seen_starts: list[int] = []

    class PaginatedGarmin:
        def get_daily_sleep_summaries(self, start: date, end: date) -> list[dict[str, Any]]:
            return []

        def get_daily_summaries(self, start: date, end: date) -> list[dict[str, Any]]:
            return []

        def search_activities(
            self,
            *,
            start: int = 0,
            limit: int = 50,
            start_date: date | None = None,
            end_date: date | None = None,
        ) -> Any:
            seen_starts.append(start)
            if start == 0:
                # Full page of 50 items triggers a second page fetch.
                return [
                    {"activityName": "Run", "startTimeLocal": "2026-12-17 08:00:00"}
                    for _ in range(limit)
                ]
            return {
                "data": [
                    {
                        "activityName": "Basketball",
                        "startTimeLocal": "2026-12-18 20:48:49",
                        "activityType": {"typeKey": "basketball"},
                    }
                ]
            }

    rows = fetch_daily_health_metrics(
        start_date=date(2026, 12, 17),
        end_date=date(2026, 12, 18),
        garmin_client=PaginatedGarmin(),
    )
    assert seen_starts == [0, 50]
    assert rows[0].basketball_done is None
    assert rows[1].basketball_done is True

    class EmptyAndBadPageGarmin:
        def __init__(self, payload: Any) -> None:
            self._payload = payload

        def get_daily_sleep_summaries(self, start: date, end: date) -> list[dict[str, Any]]:
            return []

        def get_daily_summaries(self, start: date, end: date) -> list[dict[str, Any]]:
            return []

        def search_activities(self, **kwargs: Any) -> Any:
            return self._payload

    for payload in ([], None):
        empty_rows = fetch_daily_health_metrics(
            start_date=date(2026, 12, 18),
            end_date=date(2026, 12, 18),
            garmin_client=EmptyAndBadPageGarmin(payload),
        )
        assert empty_rows[0].basketball_done is None

    table = format_daily_metrics_table(
        [DailyHealthMetrics(calendar_date=date(2026, 12, 18), basketball_done=False)]
    )
    assert "No" in table


def test_fetch_daily_health_metrics_retries_transient_garmin_errors() -> None:
    attempts = {"sleep": 0, "summary": 0, "activities": 0}
    sleeps: list[float] = []

    class FlakyGarmin:
        def get_daily_sleep_summaries(self, start: date, end: date) -> list[dict[str, Any]]:
            attempts["sleep"] += 1
            if attempts["sleep"] == 1:
                raise HttpError(
                    status_code=504,
                    method="GET",
                    url="https://personal.connectapi.garmin.com/sleep",
                    response_text="<!DOCTYPE html><title>504</title>",
                )
            return [{"calendarDate": "2026-12-22", "sleepTimeSeconds": 25200}]

        def get_daily_summaries(self, start: date, end: date) -> dict[str, Any]:
            attempts["summary"] += 1
            if attempts["summary"] == 1:
                raise HttpError(
                    status_code=503,
                    method="GET",
                    url="https://personal.connectapi.garmin.com/summary",
                    response_text="Service Unavailable",
                )
            return {"data": [{"calendarDate": "2026-12-22", "heartRate": {"restingValue": 49}}]}

        def search_activities(self, **kwargs: Any) -> list[dict[str, Any]]:
            attempts["activities"] += 1
            if attempts["activities"] == 1:
                raise HttpError(
                    status_code=429,
                    method="GET",
                    url="https://personal.connectapi.garmin.com/activities",
                    response_text="Too Many Requests",
                )
            return []

    rows = fetch_daily_health_metrics(
        start_date=date(2026, 12, 22),
        end_date=date(2026, 12, 22),
        garmin_client=FlakyGarmin(),
        max_retry_attempts=3,
        retry_base_delay=1.0,
        sleep_fn=sleeps.append,
    )
    assert attempts == {"sleep": 2, "summary": 2, "activities": 2}
    assert sleeps == [1.0, 1.0, 1.0]
    assert rows[0].sleep_seconds == 25200
    assert rows[0].resting_hr == 49


def test_fetch_daily_health_metrics_validation_and_empty_table() -> None:
    with pytest.raises(ValueError, match="end_date"):
        fetch_daily_health_metrics(start_date=date(2026, 12, 23), end_date=date(2026, 12, 22))
    assert format_daily_metrics_table([]) == "No daily health metrics to display."
