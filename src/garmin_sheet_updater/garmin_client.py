"""Garmin Connect Personal API authentication and endpoint discovery helpers."""

from __future__ import annotations

import inspect
from collections.abc import Callable
from pathlib import Path
from typing import Any

from garmin_personal_api import (
    GarminPersonalApiClient,
    GarminPersonalApiError,
    PersonalApiAuthenticator,
    resolve_api_key,
)

from garmin_sheet_updater.config import GarminConfig

PERSONAL_API_SETTINGS_URL = "https://connect.garmin.com/app/settings/personalApiToken"


class GarminAuthError(RuntimeError):
    """Raised when Garmin Connect Personal API authentication cannot be completed."""


def authenticate(
    config: GarminConfig,
    *,
    force_refresh: bool = False,
    authenticator_cls: type[Any] = PersonalApiAuthenticator,
    client_cls: type[Any] = GarminPersonalApiClient,
    key_resolver: Callable[..., str] = resolve_api_key,
) -> Any:
    """Resolve the Personal API key, obtain/cache a bearer token, and return an API client."""
    key_file: Path | None = config.api_key_file
    try:
        resolved_key = key_resolver(
            api_key=config.api_key,
            key_file=key_file,
        )
    except GarminPersonalApiError as exc:
        raise GarminAuthError(
            f"{exc} Create a Personal API key at {PERSONAL_API_SETTINGS_URL}."
        ) from exc

    try:
        with authenticator_cls(
            timeout=config.timeout,
            bearer_token_cache_file=config.bearer_token_cache_file,
        ) as authenticator:
            token = authenticator.obtain_token(resolved_key, force_refresh=force_refresh)
    except GarminPersonalApiError as exc:
        raise GarminAuthError(f"Garmin Personal API token exchange failed: {exc}") from exc

    return client_cls(token.access_token, timeout=config.timeout)


def list_available_api_methods(
    client_cls: type[Any] = GarminPersonalApiClient,
    *,
    name_filter: str | None = None,
) -> list[tuple[str, str]]:
    """Return sorted `(method_name, signature)` pairs for all `get_*`/`search_*` endpoints."""
    needle = name_filter.lower() if name_filter else None
    methods: list[tuple[str, str]] = []
    for name, fn in inspect.getmembers(client_cls, predicate=inspect.isfunction):
        if not name.startswith(("get_", "search_")):
            continue
        if needle is not None and needle not in name.lower():
            continue
        methods.append((name, str(inspect.signature(fn))))
    methods.sort(key=lambda item: item[0])
    return methods
