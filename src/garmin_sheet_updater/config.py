"""Configuration loading for Garmin Connect credentials and token storage."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

DEFAULT_TOKENSTORE = Path("~/.garminconnect")
_TRUTHY_VALUES = frozenset({"1", "true", "yes", "on"})


@dataclass(frozen=True, slots=True)
class GarminConfig:
    """Configuration required to authenticate against Garmin Connect."""

    email: str | None = None
    password: str | None = None
    tokenstore: Path = DEFAULT_TOKENSTORE
    is_cn: bool = False


def _clean_optional(value: str | None) -> str | None:
    if value is None:
        return None
    stripped = value.strip()
    return stripped or None


def load_garmin_config(
    *,
    env_file: Path | None = None,
    environ: Mapping[str, str] | None = None,
) -> GarminConfig:
    """Load Garmin Connect configuration from environment variables and optional `.env` file."""
    if environ is None:
        load_dotenv(dotenv_path=env_file, override=False)
        env: Mapping[str, str] = os.environ
    else:
        env = environ

    tokenstore_raw = _clean_optional(env.get("GARMINTOKENS"))
    tokenstore = Path(tokenstore_raw) if tokenstore_raw is not None else DEFAULT_TOKENSTORE

    is_cn_raw = (env.get("GARMIN_IS_CN") or "").strip().lower()

    return GarminConfig(
        email=_clean_optional(env.get("GARMIN_EMAIL")),
        password=_clean_optional(env.get("GARMIN_PASSWORD")),
        tokenstore=tokenstore,
        is_cn=is_cn_raw in _TRUTHY_VALUES,
    )
