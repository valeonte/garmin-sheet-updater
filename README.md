# garmin-sheet-updater

Pull health, fitness, and training metrics from the official [Garmin Connect Personal API](https://developer.garmin.com/gc-developer-program/personal/personal-api) periodically and update a Google Sheet.

## Current Stage: Phase 1 — Garmin Metrics Exploration

Before designing the Google Sheets schema and sync schedule, this repository provides a CLI and Python toolkit powered by Garmin's official [`garmin-connect-personal-api-python`](https://github.com/garmin/connect-personal-api-python) client to discover available Personal API endpoints, probe your account for a given date, and save a raw JSON snapshot of returned payloads.

## Setup

Requires [Pixi](https://pixi.sh/).

1. Install the environment:
   ```bash
   pixi install
   ```
2. Generate a Personal API key in Garmin Connect:
   - Open https://connect.garmin.com/app/settings/personalApiToken
   - Click **Create Key**, accept the terms, choose an expiration (30 days to 1 year), and copy the key (shown once).
3. Configure your key using **either**:
   - **Key file (recommended):**
     ```bash
     mkdir -p ~/.config/garmin
     printf '%s\n' 'YOUR_API_KEY' > ~/.config/garmin/connect-personal-api-key
     chmod 600 ~/.config/garmin/connect-personal-api-key
     ```
   - **Or `.env` file** (gitignored):
     ```bash
     cp .env.example .env
     # set GARMIN_PERSONAL_API_KEY=...
     ```

Short-lived bearer tokens exchanged from your Personal API key are cached automatically at `~/.config/garmin/connect-personal-api-bearer-token.json` (configurable via `GARMIN_PERSONAL_API_TOKEN_CACHE`).

## Exploring Available Garmin Metrics

List the built-in metric probes (no API key required):

```bash
pixi run list-probes
```

Inspect all `get_*` / `search_*` methods exposed by `GarminPersonalApiClient` (no API key required):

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
pixi run explore -- --probe daily_summaries --probe daily_sleep --probe daily_hrv
```

You can also pass `--api-key-file` or `--force-refresh-token` to `explore`, or use Garmin's bundled `pixi run gc-personal` CLI directly.

## Development & Quality Checks

```bash
pixi run lint          # ruff check .
pixi run format-check  # ruff format --check .
pixi run typecheck     # ty check
pixi run test          # pytest with >=95% branch+line coverage
pixi run check         # run all checks together
```
