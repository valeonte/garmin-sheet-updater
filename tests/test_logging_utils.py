"""Unit tests for daily sync logging and 30-day log rotation."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from garmin_sheet_updater.logging_utils import (
    configure_sync_logger,
    daily_log_file_path,
    prune_old_sync_logs,
)


def test_daily_log_file_path_and_pruning(tmp_path: Path) -> None:
    today = date(2026, 12, 23)
    assert daily_log_file_path(tmp_path, today=today) == tmp_path / "sync-2026-12-23.log"

    # Non-existent dir returns empty list safely.
    assert prune_old_sync_logs(tmp_path / "does-not-exist", today=today) == []

    # Invalid retention_days raises ValueError.
    with pytest.raises(ValueError, match="positive integer"):
        prune_old_sync_logs(tmp_path, retention_days=0, today=today)

    # Create files: 31 days old (prune), 30 days old (keep), 1 day old (keep),
    # plus unrelated/invalid files to ignore.
    old_file = tmp_path / "sync-2026-11-22.log"  # 31 days old
    boundary_file = tmp_path / "sync-2026-11-23.log"  # 30 days old
    recent_file = tmp_path / "sync-2026-12-22.log"
    unrelated_file = tmp_path / "notes.txt"
    bad_date_file = tmp_path / "sync-2026-99-99.log"
    nested_dir = tmp_path / "sync-2020-01-01.log"
    nested_dir.mkdir()

    for file_path in (old_file, boundary_file, recent_file, unrelated_file, bad_date_file):
        file_path.write_text("log line\n", encoding="utf-8")

    removed = prune_old_sync_logs(tmp_path, retention_days=30, today=today)
    assert removed == [old_file]
    assert not old_file.exists()
    assert boundary_file.exists()
    assert recent_file.exists()
    assert unrelated_file.exists()
    assert bad_date_file.exists()
    assert nested_dir.is_dir()


def test_configure_sync_logger_writes_daily_file_and_splits_streams(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    today = date(2026, 12, 23)
    stale_log = tmp_path / "sync-2026-10-01.log"
    stale_log.write_text("stale\n", encoding="utf-8")

    with configure_sync_logger(
        log_dir=tmp_path,
        retention_days=30,
        today=today,
        logger_name="test.sync.logger",
    ) as (logger, log_file):
        assert log_file == tmp_path / "sync-2026-12-23.log"
        logger.info("hello info")
        logger.warning("hello warning")
        logger.error("hello error")

    captured = capsys.readouterr()
    assert "Pruned 1 sync log file(s)" in captured.out
    assert "hello info" in captured.out
    assert "hello warning" in captured.out
    assert "hello error" not in captured.out
    assert "hello error" in captured.err
    assert not stale_log.exists()

    assert log_file is not None
    file_text = log_file.read_text(encoding="utf-8")
    assert "hello info" in file_text
    assert "hello warning" in file_text
    assert "hello error" in file_text

    # Console-only mode (log_dir=None)
    with configure_sync_logger(log_dir=None, logger_name="test.sync.console") as (
        console_logger,
        no_file,
    ):
        assert no_file is None
        console_logger.info("console only")
    assert "console only" in capsys.readouterr().out
