"""Allow invoking the CLI via `python -m garmin_sheet_updater`."""

from garmin_sheet_updater.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
