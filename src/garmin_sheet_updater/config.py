"""Configuration loading for the Garmin Connect Personal API."""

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


@dataclass(frozen=True, slots=True)
class GarminConfig:
    """Configuration required to authenticate with the Garmin Connect Personal API."""

    api_key: str | None = field(default=None, repr=False)
    api_key_file: Path | None = None
    bearer_token_cache_file: Path = DEFAULT_BEARER_TOKEN_CACHE_FILE
    timeout: float = DEFAULT_TIMEOUT_SECONDS


def _clean_optional(value: str | None) -> str | None:
    if value is None:
        return None
    stripped = value.strip()
    return stripped or None


def _parse_timeout(raw_value: str | None) -> float:
    cleaned = _clean_optional(raw_value)
    if cleaned is None:
        return DEFAULT_TIMEOUT_SECONDS
    try:
        parsed = float(cleaned)
    except ValueError as exc:
        raise ValueError(
            f"Invalid {TIMEOUT_ENV_VAR} value '{cleaned}': expected a positive number."
        ) from exc
    if parsed <= 0:
        raise ValueError(
            f"Invalid {TIMEOUT_ENV_VAR} value '{cleaned}': expected a positive number."
        )
    return parsed


def load_garmin_config(
    *,
    env_file: Path | None = None,
    environ: Mapping[str, str] | None = None,
    api_key: str | None = None,
    api_key_file: Path | None = None,
) -> GarminConfig:
    """Load Garmin Personal API config from environment variables and an optional `.env` file."""
    if environ is None:
        load_dotenv(dotenv_path=env_file, override=False)
        env: Mapping[str, str] = os.environ
    else:
        env = environ

    resolved_api_key = (
        _clean_optional(api_key)
        if api_key is not None
        else _clean_optional(env.get(DEFAULT_API_KEY_ENV_VAR))
    )

    if api_key_file is not None:
        resolved_key_file: Path | None = api_key_file
    else:
        key_file_raw = _clean_optional(env.get(API_KEY_FILE_ENV_VAR))
        resolved_key_file = Path(key_file_raw) if key_file_raw is not None else None

    cache_raw = _clean_optional(env.get(TOKEN_CACHE_ENV_VAR))
    token_cache = Path(cache_raw) if cache_raw is not None else DEFAULT_BEARER_TOKEN_CACHE_FILE

    return GarminConfig(
        api_key=resolved_api_key,
        api_key_file=resolved_key_file,
        bearer_token_cache_file=token_cache,
        timeout=_parse_timeout(env.get(TIMEOUT_ENV_VAR)),
    )
