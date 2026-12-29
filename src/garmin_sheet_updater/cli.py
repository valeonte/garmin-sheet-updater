"""Command-line interface for exploring, fetching, and syncing Garmin + Withings health metrics."""

from __future__ import annotations

import argparse
import json
import logging
import sys
from collections.abc import Callable, Sequence
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from garmin_sheet_updater.config import (
    load_garmin_config,
    load_google_sheets_config,
    load_sync_log_dir,
    load_withings_config,
)
from garmin_sheet_updater.explorer import (
    AVAILABLE_CATEGORIES,
    explore_metrics,
    format_report,
    save_raw_snapshot,
    select_probes,
)
from garmin_sheet_updater.garmin_client import (
    GarminApiError,
    authenticate,
    list_available_api_methods,
)
from garmin_sheet_updater.logging_utils import (
    DEFAULT_LOG_RETENTION_DAYS,
    configure_sync_logger,
)
from garmin_sheet_updater.metrics import (
    DailyHealthMetrics,
    fetch_daily_health_metrics,
    format_daily_metrics_table,
)
from garmin_sheet_updater.sheets_sync import (
    SheetsSyncError,
    sync_metrics_to_sheets,
)
from garmin_sheet_updater.withings_client import (
    WithingsApiError,
    WithingsClient,
    build_authorize_url,
)


def _parse_iso_date(value: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"Invalid date '{value}'. Expected YYYY-MM-DD.") from exc


def _parse_positive_int(value: str) -> int:
    try:
        parsed = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(
            f"Invalid integer '{value}'. Expected a positive integer."
        ) from exc
    if parsed <= 0:
        raise argparse.ArgumentTypeError(f"Invalid integer '{value}'. Expected a positive integer.")
    return parsed


def build_parser() -> argparse.ArgumentParser:
    """Build the top-level CLI argument parser."""
    parser = argparse.ArgumentParser(
        prog="garmin-explore",
        description="Explore, fetch, and sync Garmin Connect and Withings health metrics.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    list_probes_parser = subparsers.add_parser(
        "list-probes",
        help="List built-in Garmin metric probes without calling the API.",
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
        help="Authenticate with a Garmin Personal API key and probe metrics for a given date.",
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
        help="Path to a .env file with API settings.",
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

    withings_auth_parser = subparsers.add_parser(
        "withings-auth",
        help="Authorize Withings OAuth 2.0 and cache access + rotating refresh tokens.",
    )
    withings_auth_parser.add_argument(
        "--env-file",
        type=Path,
        default=None,
        help="Path to a .env file with Withings OAuth settings.",
    )
    withings_auth_parser.add_argument(
        "--code",
        default=None,
        help="Authorization code or full redirected callback URL (skips interactive prompt).",
    )
    withings_auth_parser.add_argument(
        "--print-url-only",
        action="store_true",
        help="Print the Withings authorization URL and exit without prompting.",
    )

    fetch_parser = subparsers.add_parser(
        "fetch",
        help=(
            "Fetch merged daily metrics (Garmin sleep/resting HR/activities + "
            "Withings steps/body comp)."
        ),
    )
    fetch_parser.add_argument(
        "--days",
        type=_parse_positive_int,
        default=7,
        help="Number of days ending on --end-date when --start-date is omitted (default: 7).",
    )
    fetch_parser.add_argument(
        "--date",
        dest="target_date",
        type=_parse_iso_date,
        default=None,
        help="Single target date in YYYY-MM-DD format (mutually exclusive with start/end date).",
    )
    fetch_parser.add_argument(
        "--start-date",
        type=_parse_iso_date,
        default=None,
        help="Start date in YYYY-MM-DD format (inclusive).",
    )
    fetch_parser.add_argument(
        "--end-date",
        type=_parse_iso_date,
        default=None,
        help="End date in YYYY-MM-DD format (inclusive; defaults to today).",
    )
    fetch_parser.add_argument(
        "--source",
        choices=("all", "garmin", "withings"),
        default="all",
        help="Which data source(s) to query (default: all).",
    )
    fetch_parser.add_argument(
        "--json",
        dest="as_json",
        action="store_true",
        help="Print merged daily metrics as JSON.",
    )
    fetch_parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Optional path to save merged daily metrics JSON.",
    )
    fetch_parser.add_argument(
        "--env-file",
        type=Path,
        default=None,
        help="Path to a .env file with Garmin/Withings API settings.",
    )
    fetch_parser.add_argument(
        "--api-key-file",
        type=Path,
        default=None,
        help="Explicit path to a file containing your Garmin Personal API key.",
    )
    fetch_parser.add_argument(
        "--force-refresh-token",
        action="store_true",
        help="Force-refresh cached Garmin/Withings tokens before fetching.",
    )

    sync_parser = subparsers.add_parser(
        "sync",
        help="Pull Garmin + Withings daily metrics and update the Google Sheet Daily Dashboard.",
    )
    sync_parser.add_argument(
        "--days",
        type=_parse_positive_int,
        default=7,
        help="Number of days ending on --end-date when --date/--start-date omitted (default: 7).",
    )
    sync_parser.add_argument(
        "--date",
        dest="target_date",
        type=_parse_iso_date,
        default=None,
        help="Single target date in YYYY-MM-DD format (mutually exclusive with start/end date).",
    )
    sync_parser.add_argument(
        "--start-date",
        type=_parse_iso_date,
        default=None,
        help="Start date in YYYY-MM-DD format (inclusive).",
    )
    sync_parser.add_argument(
        "--end-date",
        type=_parse_iso_date,
        default=None,
        help="End date in YYYY-MM-DD format (inclusive; defaults to today).",
    )
    sync_parser.add_argument(
        "--source",
        choices=("all", "garmin", "withings"),
        default="all",
        help="Which data source(s) to query before updating Google Sheets (default: all).",
    )
    sync_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Log planned Google Sheets updates without writing anything.",
    )
    sync_parser.add_argument(
        "--env-file",
        type=Path,
        default=None,
        help="Path to a .env file with Garmin, Withings, and Google Sheets settings.",
    )
    sync_parser.add_argument(
        "--api-key-file",
        type=Path,
        default=None,
        help="Explicit path to a file containing your Garmin Personal API key.",
    )
    sync_parser.add_argument(
        "--force-refresh-token",
        action="store_true",
        help="Force-refresh cached Garmin/Withings tokens before fetching.",
    )
    sync_parser.add_argument(
        "--sheet-id",
        default=None,
        help="Google Spreadsheet ID (overrides GOOGLE_SHEET_ID).",
    )
    sync_parser.add_argument(
        "--service-account-file",
        type=Path,
        default=None,
        help="Path to Google Service Account JSON key (overrides GOOGLE_SERVICE_ACCOUNT_FILE).",
    )
    sync_parser.add_argument(
        "--tab",
        default=None,
        help="Worksheet tab name (overrides GOOGLE_SHEET_TAB; default: Daily Dashboard).",
    )
    sync_parser.add_argument(
        "--log-dir",
        type=Path,
        default=None,
        help="Directory for daily sync log files (default: ~/logs/garmin-sheet-updater).",
    )
    sync_parser.add_argument(
        "--log-retention-days",
        type=_parse_positive_int,
        default=DEFAULT_LOG_RETENTION_DAYS,
        help="Number of days of daily sync logs to retain before pruning (default: 30).",
    )
    sync_parser.add_argument(
        "--no-log-file",
        action="store_true",
        help="Disable writing to the daily sync log file (console logging only).",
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


def _cmd_withings_auth(
    args: argparse.Namespace,
    *,
    input_fn: Callable[[str], str] | None = None,
) -> int:
    config = load_withings_config(env_file=args.env_file)
    auth_url, state = build_authorize_url(config)

    if args.print_url_only:
        print(auth_url)
        return 0

    expected_state: str | None = None
    code_or_url = args.code
    if code_or_url is None:
        print("Open this URL in your browser to authorize Withings access:\n")
        print(f"  {auth_url}\n")
        print("After approving, copy the full redirected URL (or just the 'code' value).")
        reader = input_fn if input_fn is not None else input
        code_or_url = reader("Redirected URL or authorization code: ")
        expected_state = state

    with WithingsClient(config) as client:
        token = client.exchange_authorization_code(code_or_url, expected_state=expected_state)

    print(f"Authorized Withings account (userid={token.userid or 'unknown'}).")
    print(f"Scopes: {token.scope or 'default'}")
    print(f"Saved OAuth tokens to {config.token_cache_file}")
    return 0


def _resolve_date_range(args: argparse.Namespace) -> tuple[date, date]:
    target_date: date | None = getattr(args, "target_date", None)
    if target_date is not None:
        if args.start_date is not None or args.end_date is not None:
            raise ValueError("--date cannot be combined with --start-date or --end-date.")
        return target_date, target_date

    end_date: date = args.end_date or date.today()
    start_date: date = args.start_date or (end_date - timedelta(days=args.days - 1))
    if end_date < start_date:
        raise ValueError(
            f"end-date ({end_date.isoformat()}) must be on or after "
            f"start-date ({start_date.isoformat()})."
        )
    return start_date, end_date


def _pull_metrics(
    args: argparse.Namespace,
    *,
    start_date: date,
    end_date: date,
    logger: logging.Logger | None = None,
) -> list[DailyHealthMetrics]:
    garmin_client: Any | None = None
    withings_client: Any | None = None

    try:
        if args.source in ("all", "garmin"):
            garmin_config = load_garmin_config(
                env_file=args.env_file,
                api_key_file=args.api_key_file,
            )
            auth_kwargs: dict[str, Any] = {"force_refresh": args.force_refresh_token}
            if logger is not None:
                auth_kwargs["logger"] = logger
            garmin_client = authenticate(garmin_config, **auth_kwargs)

        if args.source in ("all", "withings"):
            withings_config = load_withings_config(env_file=args.env_file)
            withings_client = (
                WithingsClient(withings_config, logger=logger)
                if logger is not None
                else WithingsClient(withings_config)
            )
            if args.force_refresh_token:
                withings_client.ensure_access_token(force_refresh=True)

        return fetch_daily_health_metrics(
            start_date=start_date,
            end_date=end_date,
            garmin_client=garmin_client,
            withings_client=withings_client,
            logger=logger,
        )
    finally:
        for client in (garmin_client, withings_client):
            if client is not None:
                close_fn = getattr(client, "close", None)
                if callable(close_fn):
                    close_fn()


def _cmd_fetch(args: argparse.Namespace) -> int:
    start_date, end_date = _resolve_date_range(args)
    rows = _pull_metrics(args, start_date=start_date, end_date=end_date)

    payload = {
        "start_date": start_date.isoformat(),
        "end_date": end_date.isoformat(),
        "source": args.source,
        "rows": [row.to_dict() for row in rows],
    }

    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")

    if args.as_json:
        print(json.dumps(payload, indent=2))
    else:
        print(format_daily_metrics_table(rows))
        if args.output is not None:
            print(f"\nSaved daily metrics to {args.output}")

    return 0


def _cmd_sync(args: argparse.Namespace) -> int:
    resolved_log_dir: Path | None = None
    if not args.no_log_file:
        resolved_log_dir = load_sync_log_dir(env_file=args.env_file, log_dir=args.log_dir)

    with configure_sync_logger(
        log_dir=resolved_log_dir,
        retention_days=args.log_retention_days,
    ) as (logger, log_file):
        try:
            start_date, end_date = _resolve_date_range(args)
            sheets_config = load_google_sheets_config(
                env_file=args.env_file,
                service_account_file=args.service_account_file,
                spreadsheet_id=args.sheet_id,
                sheet_tab=args.tab,
            )
            logger.info(
                "Starting sync for %s to %s (source=%s, tab=%r, dry_run=%s%s).",
                start_date.isoformat(),
                end_date.isoformat(),
                args.source,
                sheets_config.sheet_tab,
                args.dry_run,
                f", log_file={log_file}" if log_file is not None else "",
            )

            rows = _pull_metrics(args, start_date=start_date, end_date=end_date, logger=logger)
            logger.info("Fetched %d daily metric row(s) from source=%s.", len(rows), args.source)

            sync_metrics_to_sheets(
                rows,
                sheets_config,
                dry_run=args.dry_run,
                logger=logger,
            )
            return 0
        except (GarminApiError, WithingsApiError, SheetsSyncError, ValueError) as exc:
            logger.error("Sync failed: %s", exc)
            return 1


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entry point."""
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)

    try:
        if args.command == "list-probes":
            return _cmd_list_probes(args.category)
        if args.command == "list-methods":
            return _cmd_list_methods(args.name_filter)
        if args.command == "withings-auth":
            return _cmd_withings_auth(args)
        if args.command == "fetch":
            return _cmd_fetch(args)
        if args.command == "sync":
            return _cmd_sync(args)
        return _cmd_explore(args)
    except (GarminApiError, WithingsApiError, SheetsSyncError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
