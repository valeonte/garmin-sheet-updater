# garmin-sheet-updater

Pull daily health and fitness metrics from the official [Garmin Connect Personal API](https://developer.garmin.com/gc-developer-program/personal/personal-api) and the [Withings Health API](https://developer.withings.com/) and update a Google Sheet.

## Metric Sources

- **Garmin Connect Personal API:** Sleep (total duration, stages, score) and Resting Heart Rate.
- **Withings API (OAuth 2.0):** Daily steps and body composition (weight, body fat %, fat mass, muscle mass, bone mass — using the **first** weigh-in of the day when multiple weigh-ins occur).

## Setup

Requires [Pixi](https://pixi.sh/).

1. Install the environment:
   ```bash
   pixi install
   ```

### Garmin Connect Personal API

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

### Withings API (OAuth 2.0)

1. Create an application at https://developer.withings.com/ and note your **Client ID**, **Client Secret**, and registered **Callback URI**.
2. Add them to `.env` (or export them in your shell):
   ```bash
   WITHINGS_CLIENT_ID=...
   WITHINGS_CLIENT_SECRET=...
   WITHINGS_CALLBACK_URI=https://your-registered-callback-url
   ```
3. Run the one-time OAuth authorization flow:
   ```bash
   pixi run withings-auth
   ```
   Open the printed URL in your browser, approve access (`user.metrics` and `user.activity`), and paste the full redirected URL (or just the `code` query value) back into the prompt. Tokens are saved atomically (`chmod 600`) to `~/.config/withings/oauth-tokens.json` (configurable via `WITHINGS_TOKEN_CACHE`), and rotating refresh tokens are updated automatically on every refresh.

## Fetching Merged Daily Metrics

Fetch the last 7 days of merged Garmin + Withings metrics:

```bash
pixi run fetch -- --days 7
```

Query a specific date range, a single source, or export JSON:

```bash
pixi run fetch -- --start-date 2026-12-17 --end-date 2026-12-23
pixi run fetch -- --source withings --days 14
pixi run fetch -- --days 7 --json --output data/daily_metrics.json
```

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
