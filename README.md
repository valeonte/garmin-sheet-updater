# garmin-sheet-updater

Pull daily health and fitness metrics from the official [Garmin Connect Personal API](https://developer.garmin.com/gc-developer-program/personal/personal-api) and the [Withings Health API](https://developer.withings.com/) and update a Google Sheet (`Daily Dashboard`).

## Metric Sources

- **Garmin Connect Personal API:** Sleep (total duration, stages, score), Resting Heart Rate, and logged basketball activities (`Basketball Done?`).
- **Withings API (OAuth 2.0):** Daily steps and body composition (weight, body fat %, fat mass, muscle mass, bone mass — using the **first** weigh-in of the day when multiple weigh-ins occur).

## Setup

### Option A: Pixi (recommended)

Requires [Pixi](https://pixi.sh/):

```bash
pixi install
```

### Option B: Standard `pip`

```bash
pip install -e .
# Or add the Google Sheets dependencies directly:
pip install google-api-python-client google-auth
```

### Garmin Connect Personal API

1. Generate a Personal API key in Garmin Connect:
   - Open https://connect.garmin.com/app/settings/personalApiToken
   - Click **Create Key**, accept the terms, choose an expiration (30 days to 1 year), and copy the key (shown once).
2. Configure your key using **either**:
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
   ```dotenv
   WITHINGS_CLIENT_ID=...
   WITHINGS_CLIENT_SECRET=...
   WITHINGS_CALLBACK_URI=https://your-registered-callback-url
   ```
3. Run the one-time OAuth authorization flow:
   ```bash
   pixi run withings-auth
   ```
   Open the printed URL in your browser, approve access (`user.metrics` and `user.activity`), and paste the full redirected URL (or just the `code` query value) back into the prompt. Tokens are saved atomically (`chmod 600`) to `~/.config/withings/oauth-tokens.json` (configurable via `WITHINGS_TOKEN_CACHE`), and rotating refresh tokens are updated automatically on every refresh.

### Google Sheets API (Service Account — Headless / Cron)

1. In [Google Cloud Console](https://console.cloud.google.com/), create/select a project and enable the **Google Sheets API**.
2. Go to **APIs & Services → Credentials → Create Credentials → Service Account**, create an account, and download a **JSON key**.
3. Store the key securely outside the repository:
   ```bash
   mkdir -p ~/.config/google
   mv ~/Downloads/<key>.json ~/.config/google/garmin-sheet-updater-sa.json
   chmod 600 ~/.config/google/garmin-sheet-updater-sa.json
   ```
4. Open your Google Sheet → **Share** → add the service account's `client_email` with **Editor** permission.
5. Add these variables to `.env` (use absolute paths so cron works regardless of working directory):
   ```dotenv
   GOOGLE_SERVICE_ACCOUNT_FILE=/home/fistix/.config/google/garmin-sheet-updater-sa.json
   GOOGLE_SHEET_ID=<your-spreadsheet-id>
   # Optional:
   # GOOGLE_SHEET_TAB=Daily Dashboard
   # SYNC_LOG_DIR=~/logs/garmin-sheet-updater
   ```

## Syncing to Google Sheets

Run a dry run first to verify planned updates without modifying the sheet (defaults to the last 7 days so late-syncing sleep or weigh-ins are always picked up):

```bash
pixi run sync -- --dry-run
```

Run a live sync for the last 7 days, a custom window, or a single date:

```bash
pixi run sync
pixi run sync -- --days 14
pixi run sync -- --date 2026-12-23
```

### Sync Safety & Behavior
- Looks up the header row containing `Date` and maps columns dynamically by header name (`Weight (kg)`, `Steps`, `Sleep (hrs)`, `Resting HR (bpm)`, `Sleep Score`, `Body Fat (%)`, plus optional `Basketball Done?`).
- Only writes non-null API values that have changed (sets `Basketball Done?` to `Yes` when a Garmin basketball activity is detected, leaving non-basketball days untouched); never overwrites formula columns or manual columns (`Lifting Done?`, `Notes`).
- If a date is newer than the last date in `Daily Dashboard`, appends dates one by one chronologically up to the target date, preserving any pre-populated formulas and copying formulas/formatting from the previous date row when extending into uninitialized rows.
- Batches writes with `spreadsheets.values.batchUpdate` (`USER_ENTERED`) and retries transient HTTP 429/5xx/network errors with exponential backoff across Garmin, Withings, and Google Sheets requests.
- Writes daily timestamped logs to `~/logs/garmin-sheet-updater/sync-YYYY-MM-DD.log` and automatically prunes log files older than 30 days.

### Example `crontab` Entry

Run every 6 hours (or once every morning at 09:17). Avoid scheduling on minute `:00` to steer clear of top-of-the-hour API traffic spikes:

```cron
# Sync Garmin + Withings metrics to Google Sheets every 6 hours (off minute :00)
17 */6 * * * /home/fistix/repos/garmin-sheet-updater/.pixi/envs/default/bin/garmin-explore sync --days 7 --env-file /home/fistix/repos/garmin-sheet-updater/.env
```

Daily log files are automatically written under `~/logs/garmin-sheet-updater/sync-YYYY-MM-DD.log` and rotated at 30 days (no extra cron redirection required).

## Fetching Merged Daily Metrics (Read-Only)

Fetch the last 7 days of merged Garmin + Withings metrics without touching Google Sheets:

```bash
pixi run fetch -- --days 7
pixi run fetch -- --date 2026-12-23
pixi run fetch -- --start-date 2026-12-17 --end-date 2026-12-23
pixi run fetch -- --source withings --days 14
pixi run fetch -- --days 7 --json --output data/daily_metrics.json
```

## Exploring Available Garmin Metrics

```bash
pixi run list-probes
pixi run list-methods
pixi run explore -- --date 2026-12-22 --output data/snapshot.json
pixi run explore -- --category daily --category sleep
pixi run explore -- --probe daily_summaries --probe daily_sleep --probe daily_hrv
```

## Development & Quality Checks

```bash
pixi run lint          # ruff check .
pixi run format-check  # ruff format --check .
pixi run typecheck     # ty check
pixi run test          # pytest with >=95% branch+line coverage
pixi run check         # run all checks together
```
