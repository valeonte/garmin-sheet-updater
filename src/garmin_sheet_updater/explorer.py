"""Exploratory probing of Garmin Connect Personal API endpoints and payload summarization."""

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
    """Definition of a single Garmin Personal API read-only metric probe."""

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
    return ((target_date,), {})


def _day_range_args(target_date: date) -> tuple[tuple[Any, ...], dict[str, Any]]:
    return ((target_date, target_date), {})


def _no_args(_target_date: date) -> tuple[tuple[Any, ...], dict[str, Any]]:
    return ((), {})


def _activities_for_day_args(target_date: date) -> tuple[tuple[Any, ...], dict[str, Any]]:
    return ((), {"start": 0, "limit": 20, "start_date": target_date, "end_date": target_date})


def _recent_activities_args(_target_date: date) -> tuple[tuple[Any, ...], dict[str, Any]]:
    return ((), {"start": 0, "limit": 10})


METRIC_PROBES: tuple[MetricProbe, ...] = (
    # Daily health & wellness
    MetricProbe(
        name="daily_summaries",
        category="daily",
        method="get_daily_summaries",
        description="Daily steps, calories, distance, floors, stress, HR, and body battery totals",
        args_builder=_day_range_args,
    ),
    MetricProbe(
        name="daily_steps",
        category="daily",
        method="get_daily_steps",
        description="Daily step counts and step goals",
        args_builder=_day_range_args,
    ),
    MetricProbe(
        name="daily_heart_rate",
        category="daily",
        method="get_daily_heart_rate",
        description="All-day heart rate curve, resting HR, and min/max HR",
        args_builder=_day_arg,
    ),
    MetricProbe(
        name="daily_stress",
        category="daily",
        method="get_daily_stress",
        description="Daily stress statistics and averages",
        args_builder=_day_range_args,
    ),
    MetricProbe(
        name="daily_body_battery",
        category="daily",
        method="get_daily_body_battery",
        description="Body Battery charged/drained values and daily report",
        args_builder=_day_range_args,
    ),
    MetricProbe(
        name="daily_spo2",
        category="daily",
        method="get_daily_spo2",
        description="Blood oxygen saturation (SpO2) and acclimation readings",
        args_builder=_day_arg,
    ),
    MetricProbe(
        name="daily_hydration",
        category="daily",
        method="get_daily_hydration",
        description="Daily fluid intake, hydration goal, and sweat loss",
        args_builder=_day_range_args,
    ),
    MetricProbe(
        name="daily_food_logs",
        category="daily",
        method="get_daily_food_logs",
        description="Nutrition food logs recorded for the date",
        args_builder=_day_arg,
    ),
    MetricProbe(
        name="wellness_activity_summaries",
        category="daily",
        method="get_wellness_activity_summaries",
        description="Wellness activity summaries for the date",
        args_builder=_day_range_args,
    ),
    # Sleep & recovery
    MetricProbe(
        name="daily_sleep",
        category="sleep",
        method="get_daily_sleep",
        description="Sleep score, duration, stages (deep/light/REM/awake), and respiration",
        args_builder=_day_arg,
    ),
    MetricProbe(
        name="daily_sleep_summaries",
        category="sleep",
        method="get_daily_sleep_summaries",
        description="Daily sleep summary rollup",
        args_builder=_day_range_args,
    ),
    MetricProbe(
        name="daily_hrv",
        category="sleep",
        method="get_daily_hrv",
        description="Overnight heart rate variability (HRV) summary and readings",
        args_builder=_day_arg,
    ),
    MetricProbe(
        name="daily_hrv_summaries",
        category="sleep",
        method="get_daily_hrv_summaries",
        description="Daily HRV summary statistics",
        args_builder=_day_range_args,
    ),
    # Fitness & performance
    MetricProbe(
        name="daily_vo2_max",
        category="fitness",
        method="get_daily_vo2_max",
        description="Daily VO2 Max metrics across sports",
        args_builder=_day_range_args,
    ),
    MetricProbe(
        name="fitness_age",
        category="fitness",
        method="get_fitness_age",
        description="Garmin Fitness Age and contributing metrics",
        args_builder=_day_arg,
    ),
    MetricProbe(
        name="heart_rate_zones",
        category="fitness",
        method="get_heart_rate_zones",
        description="Configured heart rate training zones",
        args_builder=_no_args,
    ),
    # Body & health
    MetricProbe(
        name="weight_measurements",
        category="body",
        method="get_weight_measurements",
        description="Weight and body composition measurements",
        args_builder=_day_range_args,
    ),
    MetricProbe(
        name="effective_weight_goals",
        category="body",
        method="get_effective_weight_goals",
        description="Active weight goals for the date",
        args_builder=_day_range_args,
    ),
    MetricProbe(
        name="menstrual_cycle_summary",
        category="body",
        method="get_menstrual_cycle_summary",
        description="Menstrual cycle summary for the date",
        args_builder=_day_arg,
    ),
    MetricProbe(
        name="menstrual_cycle_day_view",
        category="body",
        method="get_menstrual_cycle_day_view",
        description="Menstrual cycle day view for the date",
        args_builder=_day_range_args,
    ),
    # Activities
    MetricProbe(
        name="activities_by_date",
        category="activities",
        method="search_activities",
        description="Activities recorded on the target date",
        args_builder=_activities_for_day_args,
    ),
    MetricProbe(
        name="recent_activities",
        category="activities",
        method="search_activities",
        description="10 most recent activities with summary telemetry",
        args_builder=_recent_activities_args,
    ),
    MetricProbe(
        name="activity_types",
        category="activities",
        method="get_activity_types",
        description="Reference catalog of Garmin activity types and subtypes",
        args_builder=_no_args,
    ),
    # Profile
    MetricProbe(
        name="user_profile_settings",
        category="profile",
        method="get_user_profile_settings",
        description="User profile settings, measurement units, and preferences",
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
        f"Garmin Personal API Metric Exploration — {target_date.isoformat()}",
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
