"""Command-line interface for exploring Garmin Connect Personal API metrics."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from datetime import date
from pathlib import Path

from garmin_sheet_updater.config import load_garmin_config
from garmin_sheet_updater.explorer import (
    AVAILABLE_CATEGORIES,
    explore_metrics,
    format_report,
    save_raw_snapshot,
    select_probes,
)
from garmin_sheet_updater.garmin_client import (
    GarminAuthError,
    authenticate,
    list_available_api_methods,
)


def _parse_iso_date(value: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"Invalid date '{value}'. Expected YYYY-MM-DD.") from exc


def build_parser() -> argparse.ArgumentParser:
    """Build the top-level CLI argument parser."""
    parser = argparse.ArgumentParser(
        prog="garmin-explore",
        description="Explore available Garmin Connect Personal API metrics before sheet sync.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    list_probes_parser = subparsers.add_parser(
        "list-probes",
        help="List built-in metric probes without calling the Garmin Personal API.",
    )
    list_probes_parser.add_argument(
        "--category",
        action="append",
        choices=AVAILABLE_CATEGORIES,
        help="Filter probes by category (can be passed multiple times).",
    )

    list_methods_parser = subparsers.add_parser(
        "list-methods",
        help="List all get_*/search_* methods exposed by GarminPersonalApiClient.",
    )
    list_methods_parser.add_argument(
        "--filter",
        dest="name_filter",
        default=None,
        help="Case-insensitive substring filter on method names (e.g. 'sleep', 'hrv').",
    )

    explore_parser = subparsers.add_parser(
        "explore",
        help="Authenticate with a Personal API key and probe metrics for a given date.",
    )
    explore_parser.add_argument(
        "--date",
        dest="target_date",
        type=_parse_iso_date,
        default=None,
        help="Target date in YYYY-MM-DD format (defaults to today).",
    )
    explore_parser.add_argument(
        "--category",
        action="append",
        choices=AVAILABLE_CATEGORIES,
        help="Metric category to probe (repeatable; defaults to all categories).",
    )
    explore_parser.add_argument(
        "--probe",
        dest="probes",
        action="append",
        help="Specific probe name to run (repeatable).",
    )
    explore_parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Optional path to save full raw JSON payloads (e.g. data/snapshot.json).",
    )
    explore_parser.add_argument(
        "--json",
        dest="as_json",
        action="store_true",
        help="Print structured JSON summary instead of human-readable text.",
    )
    explore_parser.add_argument(
        "--env-file",
        type=Path,
        default=None,
        help="Path to a .env file with Personal API settings.",
    )
    explore_parser.add_argument(
        "--api-key-file",
        type=Path,
        default=None,
        help="Explicit path to a file containing your Garmin Personal API key.",
    )
    explore_parser.add_argument(
        "--force-refresh-token",
        action="store_true",
        help="Ignore any cached bearer token and exchange the API key for a fresh token.",
    )

    return parser


def _cmd_list_probes(categories: Sequence[str] | None) -> int:
    probes = select_probes(categories=categories)
    for probe in probes:
        print(f"[{probe.category}] {probe.name} -> {probe.method}: {probe.description}")
    return 0


def _cmd_list_methods(name_filter: str | None) -> int:
    methods = list_available_api_methods(name_filter=name_filter)
    for name, signature in methods:
        print(f"{name}{signature}")
    print(f"\nTotal matching methods: {len(methods)}")
    return 0


def _cmd_explore(args: argparse.Namespace) -> int:
    target_date: date = args.target_date or date.today()
    # Validate probe selection before authenticating so typos fail immediately.
    select_probes(categories=args.category, probe_names=args.probes)

    config = load_garmin_config(
        env_file=args.env_file,
        api_key_file=args.api_key_file,
    )
    client = authenticate(config, force_refresh=args.force_refresh_token)
    try:
        results = explore_metrics(
            client,
            target_date,
            categories=args.category,
            probe_names=args.probes,
        )
    finally:
        close_fn = getattr(client, "close", None)
        if callable(close_fn):
            close_fn()

    if args.output is not None:
        save_raw_snapshot(results, args.output, target_date=target_date)

    if args.as_json:
        payload = {
            "target_date": target_date.isoformat(),
            "results": [result.to_summary_dict() for result in results],
        }
        print(json.dumps(payload, indent=2, default=str))
    else:
        print(format_report(results, target_date=target_date))
        if args.output is not None:
            print(f"\nSaved raw snapshot to {args.output}")

    return 0


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entry point."""
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)

    try:
        if args.command == "list-probes":
            return _cmd_list_probes(args.category)
        if args.command == "list-methods":
            return _cmd_list_methods(args.name_filter)
        return _cmd_explore(args)
    except (GarminAuthError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
