"""Garmin Connect authentication and API discovery helpers."""

from __future__ import annotations

import inspect
from collections.abc import Callable
from getpass import getpass
from typing import Any

from garminconnect import (
    Garmin,
    GarminConnectAuthenticationError,
    GarminConnectConnectionError,
    GarminConnectTooManyRequestsError,
)

from garmin_sheet_updater.config import GarminConfig


class GarminAuthError(RuntimeError):
    """Raised when Garmin Connect authentication cannot be completed."""


def _default_prompt_email() -> str:
    return input("Garmin email: ").strip()


def _default_prompt_password() -> str:
    return getpass("Garmin password: ")


def _default_prompt_mfa() -> str:
    return input("Garmin MFA code: ").strip()


def authenticate(
    config: GarminConfig,
    *,
    interactive: bool = True,
    client_cls: type[Any] = Garmin,
    prompt_email: Callable[[], str] = _default_prompt_email,
    prompt_password: Callable[[], str] = _default_prompt_password,
    prompt_mfa: Callable[[], str] = _default_prompt_mfa,
) -> Any:
    """Authenticate with Garmin Connect using cached tokens first, then credentials + MFA."""
    tokenstore = str(config.tokenstore)

    # 1. Try restoring cached OAuth tokens without prompting for credentials.
    try:
        cached_client = client_cls(is_cn=config.is_cn)
        cached_client.login(tokenstore)
        return cached_client
    except GarminConnectTooManyRequestsError as exc:
        raise GarminAuthError(f"Garmin Connect rate-limited token login: {exc}") from exc
    except (FileNotFoundError, GarminConnectAuthenticationError, GarminConnectConnectionError):
        pass

    # 2. Fall back to email/password login (plus optional MFA prompt).
    email = config.email
    password = config.password

    if interactive:
        if not email:
            email = prompt_email().strip() or None
        if not password:
            password = prompt_password() or None

    if not email or not password:
        raise GarminAuthError(
            "No valid cached Garmin tokens found and credentials are missing. "
            "Set GARMIN_EMAIL and GARMIN_PASSWORD in .env or run interactively."
        )

    mfa_callback: Callable[[], str] | None = prompt_mfa if interactive else None
    client = client_cls(
        email=email,
        password=password,
        is_cn=config.is_cn,
        prompt_mfa=mfa_callback,
    )
    try:
        client.login(tokenstore)
    except (
        GarminConnectAuthenticationError,
        GarminConnectConnectionError,
        GarminConnectTooManyRequestsError,
    ) as exc:
        raise GarminAuthError(f"Garmin Connect login failed: {exc}") from exc

    return client


def list_available_api_methods(
    client_cls: type[Any] = Garmin,
    *,
    name_filter: str | None = None,
) -> list[tuple[str, str]]:
    """Return sorted `(method_name, signature)` pairs for all `get_*` endpoints on `client_cls`."""
    needle = name_filter.lower() if name_filter else None
    methods: list[tuple[str, str]] = []
    for name, fn in inspect.getmembers(client_cls, predicate=inspect.isfunction):
        if not name.startswith("get_"):
            continue
        if needle is not None and needle not in name.lower():
            continue
        methods.append((name, str(inspect.signature(fn))))
    methods.sort(key=lambda item: item[0])
    return methods
