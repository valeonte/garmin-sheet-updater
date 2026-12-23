"""Configuration loading for Garmin Connect, Withings, and Google Sheets APIs."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv
from garmin_personal_api import DEFAULT_BEARER_TOKEN_CACHE_FILE
from garmin_personal_api.constants import (
    DEFAULT_API_KEY_ENV_VAR,
    DEFAULT_TIMEOUT_SECONDS,
)

API_KEY_FILE_ENV_VAR = "GARMIN_PERSONAL_API_KEY_FILE"
TOKEN_CACHE_ENV_VAR = "GARMIN_PERSONAL_API_TOKEN_CACHE"
TIMEOUT_ENV_VAR = "GARMIN_PERSONAL_API_TIMEOUT"

WITHINGS_CLIENT_ID_ENV_VAR = "WITHINGS_CLIENT_ID"
WITHINGS_CLIENT_SECRET_ENV_VAR = "WITHINGS_CLIENT_SECRET"
WITHINGS_CALLBACK_URI_ENV_VAR = "WITHINGS_CALLBACK_URI"
WITHINGS_TOKEN_CACHE_ENV_VAR = "WITHINGS_TOKEN_CACHE"
WITHINGS_TIMEOUT_ENV_VAR = "WITHINGS_TIMEOUT"
DEFAULT_WITHINGS_TOKEN_CACHE_FILE = Path.home() / ".config" / "withings" / "oauth-tokens.json"

GOOGLE_SERVICE_ACCOUNT_FILE_ENV_VAR = "GOOGLE_SERVICE_ACCOUNT_FILE"
GOOGLE_SHEET_ID_ENV_VAR = "GOOGLE_SHEET_ID"
GOOGLE_SHEET_TAB_ENV_VAR = "GOOGLE_SHEET_TAB"
GOOGLE_SHEETS_TIMEOUT_ENV_VAR = "GOOGLE_SHEETS_TIMEOUT"
DEFAULT_GOOGLE_SHEET_TAB = "Daily Dashboard"

SYNC_LOG_DIR_ENV_VAR = "SYNC_LOG_DIR"
DEFAULT_SYNC_LOG_DIR = Path.home() / "logs" / "garmin-sheet-updater"

_REPO_ROOT_ENV_FILE = Path(__file__).resolve().parents[2] / ".env"


@dataclass(frozen=True, slots=True)
class GarminConfig:
    """Configuration required to authenticate with the Garmin Connect Personal API."""

    api_key: str | None = field(default=None, repr=False)
    api_key_file: Path | None = None
    bearer_token_cache_file: Path = DEFAULT_BEARER_TOKEN_CACHE_FILE
    timeout: float = DEFAULT_TIMEOUT_SECONDS


@dataclass(frozen=True, slots=True)
class WithingsConfig:
    """Configuration required to authenticate with the Withings OAuth 2.0 API."""

    client_id: str | None = None
    client_secret: str | None = field(default=None, repr=False)
    callback_uri: str | None = None
    token_cache_file: Path = DEFAULT_WITHINGS_TOKEN_CACHE_FILE
    timeout: float = DEFAULT_TIMEOUT_SECONDS


@dataclass(frozen=True, slots=True)
class GoogleSheetsConfig:
    """Configuration required to update a Google Sheet via a Service Account."""

    service_account_file: Path | None = None
    spreadsheet_id: str | None = None
    sheet_tab: str = DEFAULT_GOOGLE_SHEET_TAB
    timeout: float = DEFAULT_TIMEOUT_SECONDS


def _clean_optional(value: str | None) -> str | None:
    if value is None:
        return None
    stripped = value.strip()
    return stripped or None


def _parse_timeout(raw_value: str | None, *, env_var: str = TIMEOUT_ENV_VAR) -> float:
    cleaned = _clean_optional(raw_value)
    if cleaned is None:
        return DEFAULT_TIMEOUT_SECONDS
    try:
        parsed = float(cleaned)
    except ValueError as exc:
        raise ValueError(
            f"Invalid {env_var} value '{cleaned}': expected a positive number."
        ) from exc
    if parsed <= 0:
        raise ValueError(f"Invalid {env_var} value '{cleaned}': expected a positive number.")
    return parsed


def _resolve_default_env_file() -> Path | None:
    cwd_env = Path.cwd() / ".env"
    if cwd_env.is_file():
        return cwd_env
    if _REPO_ROOT_ENV_FILE.is_file():
        return _REPO_ROOT_ENV_FILE
    return None


def _resolve_environ(
    *,
    env_file: Path | None,
    environ: Mapping[str, str] | None,
) -> Mapping[str, str]:
    if environ is None:
        resolved_env_file = env_file if env_file is not None else _resolve_default_env_file()
        load_dotenv(dotenv_path=resolved_env_file, override=False)
        return os.environ
    return environ


def load_garmin_config(
    *,
    env_file: Path | None = None,
    environ: Mapping[str, str] | None = None,
    api_key: str | None = None,
    api_key_file: Path | None = None,
) -> GarminConfig:
    """Load Garmin Personal API config from environment variables and an optional `.env` file."""
    env = _resolve_environ(env_file=env_file, environ=environ)

    resolved_api_key = (
        _clean_optional(api_key)
        if api_key is not None
        else _clean_optional(env.get(DEFAULT_API_KEY_ENV_VAR))
    )

    if api_key_file is not None:
        resolved_key_file: Path | None = api_key_file
    else:
        key_file_raw = _clean_optional(env.get(API_KEY_FILE_ENV_VAR))
        resolved_key_file = Path(key_file_raw).expanduser() if key_file_raw is not None else None

    cache_raw = _clean_optional(env.get(TOKEN_CACHE_ENV_VAR))
    token_cache = (
        Path(cache_raw).expanduser() if cache_raw is not None else DEFAULT_BEARER_TOKEN_CACHE_FILE
    )

    return GarminConfig(
        api_key=resolved_api_key,
        api_key_file=resolved_key_file,
        bearer_token_cache_file=token_cache,
        timeout=_parse_timeout(env.get(TIMEOUT_ENV_VAR), env_var=TIMEOUT_ENV_VAR),
    )


def load_withings_config(
    *,
    env_file: Path | None = None,
    environ: Mapping[str, str] | None = None,
    client_id: str | None = None,
    client_secret: str | None = None,
    callback_uri: str | None = None,
    token_cache_file: Path | None = None,
) -> WithingsConfig:
    """Load Withings OAuth 2.0 config from environment variables and an optional `.env` file."""
    env = _resolve_environ(env_file=env_file, environ=environ)

    resolved_client_id = (
        _clean_optional(client_id)
        if client_id is not None
        else _clean_optional(env.get(WITHINGS_CLIENT_ID_ENV_VAR))
    )
    resolved_client_secret = (
        _clean_optional(client_secret)
        if client_secret is not None
        else _clean_optional(env.get(WITHINGS_CLIENT_SECRET_ENV_VAR))
    )
    resolved_callback_uri = (
        _clean_optional(callback_uri)
        if callback_uri is not None
        else _clean_optional(env.get(WITHINGS_CALLBACK_URI_ENV_VAR))
    )

    if token_cache_file is not None:
        resolved_token_cache = token_cache_file
    else:
        cache_raw = _clean_optional(env.get(WITHINGS_TOKEN_CACHE_ENV_VAR))
        resolved_token_cache = (
            Path(cache_raw).expanduser()
            if cache_raw is not None
            else DEFAULT_WITHINGS_TOKEN_CACHE_FILE
        )

    return WithingsConfig(
        client_id=resolved_client_id,
        client_secret=resolved_client_secret,
        callback_uri=resolved_callback_uri,
        token_cache_file=resolved_token_cache,
        timeout=_parse_timeout(env.get(WITHINGS_TIMEOUT_ENV_VAR), env_var=WITHINGS_TIMEOUT_ENV_VAR),
    )


def load_google_sheets_config(
    *,
    env_file: Path | None = None,
    environ: Mapping[str, str] | None = None,
    service_account_file: Path | None = None,
    spreadsheet_id: str | None = None,
    sheet_tab: str | None = None,
) -> GoogleSheetsConfig:
    """Load Google Sheets Service Account config from env vars and an optional `.env` file."""
    env = _resolve_environ(env_file=env_file, environ=environ)

    if service_account_file is not None:
        resolved_sa_file: Path | None = service_account_file.expanduser()
    else:
        sa_raw = _clean_optional(env.get(GOOGLE_SERVICE_ACCOUNT_FILE_ENV_VAR))
        resolved_sa_file = Path(sa_raw).expanduser() if sa_raw is not None else None

    resolved_sheet_id = (
        _clean_optional(spreadsheet_id)
        if spreadsheet_id is not None
        else _clean_optional(env.get(GOOGLE_SHEET_ID_ENV_VAR))
    )

    resolved_tab = (
        _clean_optional(sheet_tab)
        if sheet_tab is not None
        else _clean_optional(env.get(GOOGLE_SHEET_TAB_ENV_VAR))
    ) or DEFAULT_GOOGLE_SHEET_TAB

    return GoogleSheetsConfig(
        service_account_file=resolved_sa_file,
        spreadsheet_id=resolved_sheet_id,
        sheet_tab=resolved_tab,
        timeout=_parse_timeout(
            env.get(GOOGLE_SHEETS_TIMEOUT_ENV_VAR),
            env_var=GOOGLE_SHEETS_TIMEOUT_ENV_VAR,
        ),
    )


def load_sync_log_dir(
    *,
    env_file: Path | None = None,
    environ: Mapping[str, str] | None = None,
    log_dir: Path | None = None,
) -> Path:
    """Resolve the directory for daily sync log files."""
    if log_dir is not None:
        return log_dir.expanduser()
    env = _resolve_environ(env_file=env_file, environ=environ)
    raw_dir = _clean_optional(env.get(SYNC_LOG_DIR_ENV_VAR))
    return Path(raw_dir).expanduser() if raw_dir is not None else DEFAULT_SYNC_LOG_DIR
