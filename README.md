# garmin-sheet-updater

Pull health, fitness, and training metrics from Garmin Connect periodically and update a Google Sheet.

## Current Stage: Phase 1 — Garmin Metrics Exploration

Before designing the Google Sheets schema and sync schedule, this repository provides a CLI and Python toolkit to authenticate with Garmin Connect, discover available `garminconnect` endpoints, probe your account for a given date, and save a raw JSON snapshot of returned payloads.

## Setup

Requires [Pixi](https://pixi.sh/).

```bash
pixi install
cp .env.example .env
```

Fill in `GARMIN_EMAIL` and `GARMIN_PASSWORD` in `.env` (or leave them blank to be prompted interactively). OAuth tokens are cached in `GARMINTOKENS` (default `~/.garminconnect`) so subsequent runs skip password and MFA prompts.

## Exploring Available Garmin Metrics

List the built-in metric probes (no login required):

```bash
pixi run list-probes
```

Inspect all `get_*` methods exposed by the installed `garminconnect` library (no login required):

```bash
pixi run list-methods
```

Query your Garmin Connect account for a date (defaults to today) and save a raw JSON snapshot under `data/` (gitignored):

```bash
pixi run explore -- --date 2026-12-22 --output data/snapshot.json
```

Filter to specific categories or individual probes:

```bash
pixi run explore -- --category daily --category sleep
pixi run explore -- --probe user_summary --probe sleep_data --probe hrv_data
```

## Development & Quality Checks

```bash
pixi run lint          # ruff check .
pixi run format-check  # ruff format --check .
pixi run typecheck     # ty check
pixi run test          # pytest with >=95% branch+line coverage
pixi run check         # run all checks together
```
