"""Cron-friendly daily file logging with automatic age-based rotation."""

from __future__ import annotations

import logging
import re
import sys
from collections.abc import Generator
from contextlib import contextmanager
from datetime import date, timedelta
from pathlib import Path

DEFAULT_LOG_RETENTION_DAYS = 30
LOG_FILE_PREFIX = "sync-"
LOG_FILE_SUFFIX = ".log"
_LOG_FILE_RE = re.compile(r"^sync-(\d{4}-\d{2}-\d{2})\.log$")
_LOG_FORMAT = "%(asctime)s [%(levelname)s] %(message)s"
_LOG_DATE_FORMAT = "%Y-%m-%d %H:%M:%S"


class _MaxLevelFilter(logging.Filter):
    def __init__(self, max_level: int) -> None:
        super().__init__()
        self._max_level = max_level

    def filter(self, record: logging.LogRecord) -> bool:
        return record.levelno <= self._max_level


def daily_log_file_path(log_dir: Path, *, today: date | None = None) -> Path:
    """Return the daily sync log file path (`sync-YYYY-MM-DD.log`) inside `log_dir`."""
    current_day = today or date.today()
    return log_dir / f"{LOG_FILE_PREFIX}{current_day.isoformat()}{LOG_FILE_SUFFIX}"


def prune_old_sync_logs(
    log_dir: Path,
    *,
    retention_days: int = DEFAULT_LOG_RETENTION_DAYS,
    today: date | None = None,
) -> list[Path]:
    """Delete daily sync log files strictly older than `retention_days` days."""
    if retention_days <= 0:
        raise ValueError("retention_days must be a positive integer.")
    if not log_dir.exists():
        return []

    current_day = today or date.today()
    cutoff = current_day - timedelta(days=retention_days)
    removed: list[Path] = []

    for entry in sorted(log_dir.iterdir()):
        if not entry.is_file():
            continue
        match = _LOG_FILE_RE.match(entry.name)
        if not match:
            continue
        try:
            file_date = date.fromisoformat(match.group(1))
        except ValueError:
            continue
        if file_date < cutoff:
            entry.unlink(missing_ok=True)
            removed.append(entry)
    return removed


@contextmanager
def configure_sync_logger(
    *,
    log_dir: Path | None = None,
    retention_days: int = DEFAULT_LOG_RETENTION_DAYS,
    today: date | None = None,
    logger_name: str = "garmin_sheet_updater.sync",
) -> Generator[tuple[logging.Logger, Path | None]]:
    """Configure a timestamped logger writing to console and an optional daily rotated log file."""
    logger = logging.getLogger(logger_name)
    logger.setLevel(logging.INFO)
    logger.propagate = False

    formatter = logging.Formatter(_LOG_FORMAT, datefmt=_LOG_DATE_FORMAT)
    handlers: list[logging.Handler] = []

    stdout_handler = logging.StreamHandler(sys.stdout)
    stdout_handler.setLevel(logging.INFO)
    stdout_handler.addFilter(_MaxLevelFilter(logging.WARNING))
    stdout_handler.setFormatter(formatter)
    handlers.append(stdout_handler)

    stderr_handler = logging.StreamHandler(sys.stderr)
    stderr_handler.setLevel(logging.ERROR)
    stderr_handler.setFormatter(formatter)
    handlers.append(stderr_handler)

    log_file: Path | None = None
    pruned: list[Path] = []
    if log_dir is not None:
        resolved_dir = log_dir.expanduser()
        resolved_dir.mkdir(parents=True, exist_ok=True)
        pruned = prune_old_sync_logs(
            resolved_dir,
            retention_days=retention_days,
            today=today,
        )
        log_file = daily_log_file_path(resolved_dir, today=today)
        file_handler = logging.FileHandler(log_file, encoding="utf-8")
        file_handler.setLevel(logging.INFO)
        file_handler.setFormatter(formatter)
        handlers.append(file_handler)

    for handler in handlers:
        logger.addHandler(handler)

    if pruned:
        logger.info("Pruned %d sync log file(s) older than %d days.", len(pruned), retention_days)

    try:
        yield logger, log_file
    finally:
        for handler in handlers:
            logger.removeHandler(handler)
            handler.close()
