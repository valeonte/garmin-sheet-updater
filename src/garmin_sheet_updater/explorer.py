"""Exploratory probing of Garmin Connect endpoints and payload summarization."""

from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any, Literal

ProbeStatus = Literal["ok", "empty", "error"]
ArgsBuilder = Callable[[date], tuple[tuple[Any, ...], dict[str, Any]]]


@dataclass(frozen=True, slots=True)
class MetricProbe:
    """Definition of a single Garmin Connect read-only metric probe."""

    name: str
    category: str
    method: str
    description: str
    args_builder: ArgsBuilder


@dataclass(frozen=True, slots=True)
class ProbeResult:
    """Result returned from running a single metric probe."""

    name: str
    category: str
    method: str
    status: ProbeStatus
    summary: dict[str, Any]
    data: Any = None
    error: str | None = None

    def to_summary_dict(self) -> dict[str, Any]:
        """Serialize probe metadata and summary without the bulky raw payload."""
        result: dict[str, Any] = {
            "name": self.name,
            "category": self.category,
            "method": self.method,
            "status": self.status,
            "summary": self.summary,
        }
        if self.error is not None:
            result["error"] = self.error
        return result


def _day_arg(target_date: date) -> tuple[tuple[Any, ...], dict[str, Any]]:
    return ((target_date.isoformat(),), {})


def _day_range_args(target_date: date) -> tuple[tuple[Any, ...], dict[str, Any]]:
    iso = target_date.isoformat()
    return ((iso, iso), {})


def _no_args(_target_date: date) -> tuple[tuple[Any, ...], dict[str, Any]]:
    return ((), {})


def _recent_activities_args(_target_date: date) -> tuple[tuple[Any, ...], dict[str, Any]]:
    return ((), {"start": 0, "limit": 10})


def _latest_lactate_args(_target_date: date) -> tuple[tuple[Any, ...], dict[str, Any]]:
    return ((), {"latest": True})


METRIC_PROBES: tuple[MetricProbe, ...] = (
    # Daily health & wellness
    MetricProbe(
        name="user_summary",
        category="daily",
        method="get_user_summary",
        description="Daily steps, calories, distance, floors, stress, HR, and body battery totals",
        args_builder=_day_arg,
    ),
    MetricProbe(
        name="stats_and_body",
        category="daily",
        method="get_stats_and_body",
        description="Combined daily activity summary and body composition snapshot",
        args_builder=_day_arg,
    ),
    MetricProbe(
        name="heart_rates",
        category="daily",
        method="get_heart_rates",
        description="All-day heart rate curve, resting HR, min/max HR",
        args_builder=_day_arg,
    ),
    MetricProbe(
        name="rhr_day",
        category="daily",
        method="get_rhr_day",
        description="Resting heart rate summary for the day",
        args_builder=_day_arg,
    ),
    MetricProbe(
        name="steps_data",
        category="daily",
        method="get_steps_data",
        description="Intraday step intervals and activity levels",
        args_builder=_day_arg,
    ),
    MetricProbe(
        name="floors",
        category="daily",
        method="get_floors",
        description="Floors climbed and descended",
        args_builder=_day_arg,
    ),
    MetricProbe(
        name="stress_data",
        category="daily",
        method="get_stress_data",
        description="All-day stress levels and averages",
        args_builder=_day_arg,
    ),
    MetricProbe(
        name="body_battery",
        category="daily",
        method="get_body_battery",
        description="Body Battery charged/drained values and timeline",
        args_builder=_day_arg,
    ),
    MetricProbe(
        name="body_battery_events",
        category="daily",
        method="get_body_battery_events",
        description="Events impacting Body Battery (sleep, naps, activities, stress)",
        args_builder=_day_arg,
    ),
    MetricProbe(
        name="respiration_data",
        category="daily",
        method="get_respiration_data",
        description="Waking and sleeping respiration rates",
        args_builder=_day_arg,
    ),
    MetricProbe(
        name="spo2_data",
        category="daily",
        method="get_spo2_data",
        description="Blood oxygen saturation (SpO2) readings",
        args_builder=_day_arg,
    ),
    MetricProbe(
        name="intensity_minutes",
        category="daily",
        method="get_intensity_minutes_data",
        description="Moderate and vigorous intensity minutes",
        args_builder=_day_arg,
    ),
    MetricProbe(
        name="hydration",
        category="daily",
        method="get_hydration_data",
        description="Daily fluid intake, goal, and sweat loss",
        args_builder=_day_arg,
    ),
    # Sleep & recovery
    MetricProbe(
        name="sleep_data",
        category="sleep",
        method="get_sleep_data",
        description="Sleep score, duration, stages (deep/light/REM/awake), and SpO2/respiration",
        args_builder=_day_arg,
    ),
    MetricProbe(
        name="naps",
        category="sleep",
        method="get_naps",
        description="Recorded naps for the day",
        args_builder=_day_arg,
    ),
    MetricProbe(
        name="hrv_data",
        category="sleep",
        method="get_hrv_data",
        description="Overnight heart rate variability (HRV), baseline, and status",
        args_builder=_day_arg,
    ),
    # Training & performance
    MetricProbe(
        name="training_readiness",
        category="training",
        method="get_training_readiness",
        description="Training readiness score and contributing factors",
        args_builder=_day_arg,
    ),
    MetricProbe(
        name="morning_training_readiness",
        category="training",
        method="get_morning_training_readiness",
        description="Morning training readiness snapshot",
        args_builder=_day_arg,
    ),
    MetricProbe(
        name="training_status",
        category="training",
        method="get_training_status",
        description="Training status, acute/chronic load, VO2 max trends",
        args_builder=_day_arg,
    ),
    MetricProbe(
        name="max_metrics",
        category="training",
        method="get_max_metrics",
        description="VO2 max and fitness age metrics",
        args_builder=_day_arg,
    ),
    MetricProbe(
        name="race_predictions",
        category="training",
        method="get_race_predictions",
        description="Predicted 5K, 10K, half marathon, and marathon times",
        args_builder=_no_args,
    ),
    MetricProbe(
        name="endurance_score",
        category="training",
        method="get_endurance_score",
        description="Endurance score and classification",
        args_builder=_day_arg,
    ),
    MetricProbe(
        name="hill_score",
        category="training",
        method="get_hill_score",
        description="Hill climbing endurance and strength score",
        args_builder=_day_arg,
    ),
    MetricProbe(
        name="fitness_age",
        category="training",
        method="get_fitnessage_data",
        description="Garmin Fitness Age and contributing metrics",
        args_builder=_day_arg,
    ),
    MetricProbe(
        name="lactate_threshold",
        category="training",
        method="get_lactate_threshold",
        description="Latest lactate threshold pace, HR, and power",
        args_builder=_latest_lactate_args,
    ),
    # Body composition & vitals
    MetricProbe(
        name="body_composition",
        category="body",
        method="get_body_composition",
        description="Weight, BMI, body fat, muscle mass, bone mass, and hydration %",
        args_builder=_day_arg,
    ),
    MetricProbe(
        name="daily_weigh_ins",
        category="body",
        method="get_daily_weigh_ins",
        description="Individual weigh-in entries for the date",
        args_builder=_day_arg,
    ),
    MetricProbe(
        name="latest_weight",
        category="body",
        method="get_latest_weight",
        description="Most recent weight entry up to the date",
        args_builder=_day_arg,
    ),
    MetricProbe(
        name="blood_pressure",
        category="body",
        method="get_blood_pressure_day",
        description="Blood pressure measurements for the date",
        args_builder=_day_arg,
    ),
    # Activities & records
    MetricProbe(
        name="activities_by_date",
        category="activities",
        method="get_activities_by_date",
        description="Activities recorded on the target date",
        args_builder=_day_range_args,
    ),
    MetricProbe(
        name="recent_activities",
        category="activities",
        method="get_activities",
        description="10 most recent activities with summary telemetry",
        args_builder=_recent_activities_args,
    ),
    MetricProbe(
        name="personal_records",
        category="activities",
        method="get_personal_record",
        description="Personal records across running, cycling, and steps",
        args_builder=_no_args,
    ),
    # Devices & profile
    MetricProbe(
        name="devices",
        category="device",
        method="get_devices",
        description="Registered Garmin devices and metadata",
        args_builder=_no_args,
    ),
    MetricProbe(
        name="user_profile",
        category="device",
        method="get_user_profile",
        description="User profile settings, measurement units, and zones",
        args_builder=_no_args,
    ),
)

AVAILABLE_CATEGORIES: tuple[str, ...] = tuple(
    dict.fromkeys(probe.category for probe in METRIC_PROBES)
)


def is_empty_payload(data: Any) -> bool:
    """Return True if a Garmin API payload contains no meaningful data."""
    if data is None:
        return True
    if isinstance(data, str):
        return data.strip() == ""
    if isinstance(data, (list, tuple, set)):
        return len(data) == 0 or all(is_empty_payload(item) for item in data)
    if isinstance(data, dict):
        return len(data) == 0 or all(is_empty_payload(value) for value in data.values())
    return False


def _is_scalar(value: Any) -> bool:
    return isinstance(value, (int, float, str, bool))


def _extract_scalar_samples(
    mapping: dict[str, Any],
    *,
    max_fields: int,
) -> dict[str, Any]:
    samples: dict[str, Any] = {}
    for key, value in mapping.items():
        if len(samples) >= max_fields:
            break
        if value is not None and _is_scalar(value):
            samples[key] = value
    if not samples:
        for key, value in mapping.items():
            if isinstance(value, dict):
                nested = _extract_scalar_samples(value, max_fields=max_fields)
                if nested:
                    samples[key] = nested
                    break
    return samples


def summarize_payload(data: Any, *, max_fields: int = 8) -> dict[str, Any]:
    """Produce a compact structural summary of a Garmin API response payload."""
    if data is None:
        return {"type": "null"}
    if isinstance(data, dict):
        non_null_keys = [k for k, v in data.items() if not is_empty_payload(v)]
        return {
            "type": "dict",
            "key_count": len(data),
            "non_null_key_count": len(non_null_keys),
            "non_null_keys": non_null_keys[:20],
            "sample": _extract_scalar_samples(data, max_fields=max_fields),
        }
    if isinstance(data, list):
        summary: dict[str, Any] = {"type": "list", "count": len(data)}
        if data and isinstance(data[0], dict):
            summary["item_keys"] = list(data[0].keys())[:20]
            summary["first_item_sample"] = _extract_scalar_samples(data[0], max_fields=max_fields)
        elif data:
            summary["first_item"] = data[0]
        return summary
    return {"type": type(data).__name__, "value": data}


def select_probes(
    *,
    categories: Sequence[str] | None = None,
    probe_names: Sequence[str] | None = None,
) -> list[MetricProbe]:
    """Filter `METRIC_PROBES` by category and/or explicit probe name."""
    valid_categories = set(AVAILABLE_CATEGORIES)
    valid_names = {probe.name for probe in METRIC_PROBES}

    selected = list(METRIC_PROBES)

    if categories:
        unknown_cats = sorted(set(categories) - valid_categories)
        if unknown_cats:
            raise ValueError(
                f"Unknown categories: {', '.join(unknown_cats)}. "
                f"Valid categories: {', '.join(AVAILABLE_CATEGORIES)}"
            )
        cat_set = set(categories)
        selected = [probe for probe in selected if probe.category in cat_set]

    if probe_names:
        unknown_names = sorted(set(probe_names) - valid_names)
        if unknown_names:
            raise ValueError(f"Unknown probes: {', '.join(unknown_names)}")
        name_set = set(probe_names)
        selected = [probe for probe in selected if probe.name in name_set]

    return selected


def run_probe(client: Any, probe: MetricProbe, target_date: date) -> ProbeResult:
    """Execute a single metric probe against `client`, capturing errors gracefully."""
    method_fn = getattr(client, probe.method, None)
    if not callable(method_fn):
        return ProbeResult(
            name=probe.name,
            category=probe.category,
            method=probe.method,
            status="error",
            summary={},
            error=f"Client has no callable method '{probe.method}'",
        )

    args, kwargs = probe.args_builder(target_date)
    try:
        payload = method_fn(*args, **kwargs)
    except Exception as exc:
        return ProbeResult(
            name=probe.name,
            category=probe.category,
            method=probe.method,
            status="error",
            summary={},
            error=f"{type(exc).__name__}: {exc}",
        )

    status: ProbeStatus = "empty" if is_empty_payload(payload) else "ok"
    return ProbeResult(
        name=probe.name,
        category=probe.category,
        method=probe.method,
        status=status,
        summary=summarize_payload(payload),
        data=payload,
    )


def explore_metrics(
    client: Any,
    target_date: date,
    *,
    categories: Sequence[str] | None = None,
    probe_names: Sequence[str] | None = None,
) -> list[ProbeResult]:
    """Run selected metric probes for `target_date` and return their results."""
    probes = select_probes(categories=categories, probe_names=probe_names)
    return [run_probe(client, probe, target_date) for probe in probes]


def format_report(results: Sequence[ProbeResult], *, target_date: date) -> str:
    """Render a human-readable exploration report grouped by category."""
    ok_count = sum(1 for r in results if r.status == "ok")
    empty_count = sum(1 for r in results if r.status == "empty")
    error_count = sum(1 for r in results if r.status == "error")

    lines = [
        f"Garmin Connect Metric Exploration — {target_date.isoformat()}",
        f"Probes: {len(results)} total | {ok_count} ok | {empty_count} empty | {error_count} error",
        "",
    ]

    grouped: dict[str, list[ProbeResult]] = {}
    for result in results:
        grouped.setdefault(result.category, []).append(result)

    for category, cat_results in grouped.items():
        lines.append(f"[{category.upper()}]")
        for result in cat_results:
            tag = result.status.upper().ljust(5)
            lines.append(f"  {tag} {result.name} ({result.method})")
            if result.status == "error" and result.error:
                lines.append(f"        error: {result.error}")
            elif result.status == "ok":
                lines.append(f"        summary: {_format_inline_summary(result.summary)}")
        lines.append("")

    return "\n".join(lines).rstrip()


def _format_inline_summary(summary: dict[str, Any]) -> str:
    payload_type = summary.get("type")
    if payload_type == "dict":
        non_null = summary.get("non_null_key_count", 0)
        total = summary.get("key_count", 0)
        sample = summary.get("sample", {})
        sample_str = json.dumps(sample, default=str) if sample else "{}"
        return f"dict ({non_null}/{total} populated keys) sample={sample_str}"
    if payload_type == "list":
        count = summary.get("count", 0)
        sample = summary.get("first_item_sample")
        if sample:
            return f"list ({count} items) first={json.dumps(sample, default=str)}"
        return f"list ({count} items)"
    return json.dumps(summary, default=str)


def save_raw_snapshot(
    results: Sequence[ProbeResult],
    output_path: Path,
    *,
    target_date: date,
) -> None:
    """Persist full raw payloads and summaries to a JSON file for offline inspection."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    document = {
        "target_date": target_date.isoformat(),
        "results": [
            {
                **result.to_summary_dict(),
                "data": result.data,
            }
            for result in results
        ],
    }
    output_path.write_text(json.dumps(document, indent=2, default=str) + "\n", encoding="utf-8")
