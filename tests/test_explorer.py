"""Unit tests for Garmin Personal API metric probing, reporting, and API contracts."""

from __future__ import annotations

import inspect
import json
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from garmin_personal_api import GarminPersonalApiClient

from garmin_sheet_updater.explorer import (
    AVAILABLE_CATEGORIES,
    METRIC_PROBES,
    MetricProbe,
    ProbeResult,
    explore_metrics,
    format_report,
    is_empty_payload,
    run_probe,
    save_raw_snapshot,
    select_probes,
    summarize_payload,
)


def test_all_builtin_probes_match_installed_personal_api_client_signatures() -> None:
    """Contract test: every probe method and arg shape must exist on `GarminPersonalApiClient`."""
    sample_date = date(2026, 12, 22)
    seen_names: set[str] = set()

    for probe in METRIC_PROBES:
        assert probe.name not in seen_names, f"Duplicate probe name: {probe.name}"
        seen_names.add(probe.name)

        fn = getattr(GarminPersonalApiClient, probe.method, None)
        assert callable(fn), f"GarminPersonalApiClient.{probe.method} does not exist"

        args, kwargs = probe.args_builder(sample_date)
        sig = inspect.signature(fn)
        sig.bind(object(), *args, **kwargs)


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        (None, True),
        ("", True),
        ("   ", True),
        ([], True),
        ({}, True),
        ({"a": None, "b": []}, True),
        ([{}, None], True),
        (0, False),
        (False, False),
        ("ok", False),
        ({"steps": 8500}, False),
        ([{"id": 1}], False),
    ],
)
def test_is_empty_payload(payload: Any, expected: bool) -> None:
    assert is_empty_payload(payload) is expected


def test_summarize_payload_variants() -> None:
    assert summarize_payload(None) == {"type": "null"}
    assert summarize_payload(42) == {"type": "int", "value": 42}

    dict_summary = summarize_payload(
        {
            "totalSteps": 10234,
            "restingHeartRate": 52,
            "emptyField": None,
            "nested": {"ignored": 1},
        }
    )
    assert dict_summary["type"] == "dict"
    assert dict_summary["key_count"] == 4
    assert dict_summary["non_null_key_count"] == 3
    assert dict_summary["sample"] == {"totalSteps": 10234, "restingHeartRate": 52}

    nested_only_summary = summarize_payload(
        {
            "dailySleepDTO": {"sleepTimeSeconds": 27000, "deepSleepSeconds": 5400},
            "other": {},
        }
    )
    assert nested_only_summary["sample"] == {
        "dailySleepDTO": {"sleepTimeSeconds": 27000, "deepSleepSeconds": 5400}
    }

    list_of_dicts = summarize_payload([{"activityName": "Morning Run", "distance": 5000.0}])
    assert list_of_dicts["type"] == "list"
    assert list_of_dicts["count"] == 1
    assert list_of_dicts["item_keys"] == ["activityName", "distance"]
    assert list_of_dicts["first_item_sample"] == {
        "activityName": "Morning Run",
        "distance": 5000.0,
    }

    list_of_scalars = summarize_payload(["badge_a", "badge_b"])
    assert list_of_scalars == {"type": "list", "count": 2, "first_item": "badge_a"}

    empty_list = summarize_payload([])
    assert empty_list == {"type": "list", "count": 0}


def test_summarize_payload_respects_max_fields() -> None:
    payload = {f"k{i}": i for i in range(10)}
    summary = summarize_payload(payload, max_fields=3)
    assert len(summary["sample"]) == 3


def test_select_probes_filtering_and_validation() -> None:
    assert len(select_probes()) == len(METRIC_PROBES)

    sleep_probes = select_probes(categories=["sleep"])
    assert sleep_probes
    assert all(p.category == "sleep" for p in sleep_probes)

    specific = select_probes(probe_names=["daily_summaries", "daily_hrv"])
    assert [p.name for p in specific] == ["daily_summaries", "daily_hrv"]

    with pytest.raises(ValueError, match="Unknown categories"):
        select_probes(categories=["nonexistent"])

    with pytest.raises(ValueError, match="Unknown probes"):
        select_probes(probe_names=["does_not_exist"])

    assert "daily" in AVAILABLE_CATEGORIES


def test_run_probe_handles_ok_empty_missing_and_exception() -> None:
    target = date(2026, 12, 22)

    class FakeClient:
        def get_daily_summaries(self, start_date: date, end_date: date) -> dict[str, Any]:
            return {"data": [{"calendarDate": start_date.isoformat(), "totalSteps": 9100}]}

        def get_daily_food_logs(self, calendar_date: date) -> list[dict[str, Any]]:
            return []

        def get_daily_vo2_max(self, start_date: date, end_date: date) -> dict[str, Any]:
            raise RuntimeError("unsupported device")

    client = FakeClient()

    ok_probe = select_probes(probe_names=["daily_summaries"])[0]
    ok_res = run_probe(client, ok_probe, target)
    assert ok_res.status == "ok"
    assert ok_res.data["data"][0]["totalSteps"] == 9100
    assert ok_res.to_summary_dict()["status"] == "ok"
    assert "error" not in ok_res.to_summary_dict()

    empty_probe = select_probes(probe_names=["daily_food_logs"])[0]
    empty_res = run_probe(client, empty_probe, target)
    assert empty_res.status == "empty"

    error_probe = select_probes(probe_names=["daily_vo2_max"])[0]
    err_res = run_probe(client, error_probe, target)
    assert err_res.status == "error"
    assert err_res.error == "RuntimeError: unsupported device"
    assert err_res.to_summary_dict()["error"] == "RuntimeError: unsupported device"

    missing_probe = MetricProbe(
        name="missing",
        category="daily",
        method="get_does_not_exist",
        description="missing method",
        args_builder=lambda d: ((d,), {}),
    )
    missing_res = run_probe(client, missing_probe, target)
    assert missing_res.status == "error"
    assert "no callable method" in (missing_res.error or "")


def test_explore_metrics_report_and_snapshot(tmp_path: Path) -> None:
    target = date(2026, 12, 22)

    class FakeClient:
        def get_daily_sleep(self, calendar_date: date) -> dict[str, Any]:
            return {"dailySleepDTO": {"sleepTimeSeconds": 28800}}

        def get_daily_sleep_summaries(self, start_date: date, end_date: date) -> list[Any]:
            return []

        def get_daily_hrv(self, calendar_date: date) -> dict[str, Any]:
            raise ValueError("unavailable")

        def get_daily_hrv_summaries(self, start_date: date, end_date: date) -> list[Any]:
            return []

    results = explore_metrics(FakeClient(), target, categories=["sleep"])
    assert len(results) == 4

    report = format_report(results, target_date=target)
    assert "2026-12-22" in report
    assert "1 ok | 2 empty | 1 error" in report
    assert "[SLEEP]" in report
    assert "ValueError: unavailable" in report

    extra_results = [
        ProbeResult(
            name="activities",
            category="activities",
            method="search_activities",
            status="ok",
            summary={"type": "list", "count": 2, "first_item_sample": {"name": "Run"}},
        ),
        ProbeResult(
            name="raw_list",
            category="activities",
            method="get_raw",
            status="ok",
            summary={"type": "list", "count": 1, "first_item": "abc"},
        ),
        ProbeResult(
            name="scalar",
            category="profile",
            method="get_scalar",
            status="ok",
            summary={"type": "str", "value": "UTC"},
        ),
    ]
    extra_report = format_report(extra_results, target_date=target)
    assert "list (2 items) first=" in extra_report
    assert "list (1 items)" in extra_report
    assert '"UTC"' in extra_report

    snapshot_path = tmp_path / "nested" / "snapshot.json"
    save_raw_snapshot(results, snapshot_path, target_date=target)
    saved = json.loads(snapshot_path.read_text(encoding="utf-8"))
    assert saved["target_date"] == "2026-12-22"
    assert len(saved["results"]) == 4
    assert saved["results"][0]["data"] == {"dailySleepDTO": {"sleepTimeSeconds": 28800}}
