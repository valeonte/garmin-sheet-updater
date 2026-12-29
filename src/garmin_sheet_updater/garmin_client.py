"""Garmin Connect Personal API authentication and endpoint discovery helpers."""

from __future__ import annotations

import inspect
import logging
import re
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import requests
from garmin_personal_api import (
    GarminPersonalApiClient,
    GarminPersonalApiError,
    HttpError,
    PersonalApiAuthenticator,
    resolve_api_key,
)

from garmin_sheet_updater.config import GarminConfig

PERSONAL_API_SETTINGS_URL = "https://connect.garmin.com/app/settings/personalApiToken"

RETRYABLE_HTTP_STATUS_CODES: frozenset[int] = frozenset({429, 500, 502, 503, 504})
DEFAULT_MAX_RETRY_ATTEMPTS = 4
DEFAULT_RETRY_BASE_DELAY_SECONDS = 2.0

_HTML_TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)
_MAX_ERROR_BODY_CHARS = 300


class GarminApiError(RuntimeError):
    """Raised when a Garmin Connect Personal API request fails."""


class GarminAuthError(GarminApiError):
    """Raised when Garmin Connect Personal API authentication cannot be completed."""


def format_http_error_body(response_text: str, *, max_chars: int = _MAX_ERROR_BODY_CHARS) -> str:
    """Summarize an HTTP error body cleanly, collapsing HTML pages (e.g. Cloudflare 504s)."""
    cleaned = response_text.strip()
    if not cleaned:
        return ""
    lower = cleaned.lower()
    if lower.startswith(("<!doctype html", "<html")):
        match = _HTML_TITLE_RE.search(cleaned)
        if match:
            title = " ".join(match.group(1).split())
            if title:
                return f"HTML error page: {title}"
        return "HTML error page"
    collapsed = " ".join(cleaned.split())
    if len(collapsed) > max_chars:
        return f"{collapsed[:max_chars]}..."
    return collapsed


def format_garmin_http_error(exc: HttpError) -> str:
    """Format a Garmin `HttpError` without dumping raw multi-line HTML pages into logs."""
    base = f"{exc.method} {exc.url} returned HTTP {exc.status_code}"
    summary = format_http_error_body(exc.response_text)
    return f"{base}: {summary}" if summary else base


def execute_garmin_with_retry[T](
    request_fn: Callable[[], T],
    *,
    operation: str,
    error_cls: type[GarminApiError] = GarminApiError,
    error_prefix: str | None = None,
    max_attempts: int = DEFAULT_MAX_RETRY_ATTEMPTS,
    base_delay: float = DEFAULT_RETRY_BASE_DELAY_SECONDS,
    sleep_fn: Callable[[float], None] = time.sleep,
    logger: logging.Logger | None = None,
) -> T:
    """Execute a Garmin Personal API call with exponential backoff on transient failures."""
    attempts = max(1, max_attempts)
    prefix = error_prefix if error_prefix is not None else f"Garmin Personal API {operation} failed"
    last_exc: Exception | None = None

    for attempt in range(attempts):
        try:
            return request_fn()
        except HttpError as exc:
            last_exc = exc
            if exc.status_code in RETRYABLE_HTTP_STATUS_CODES and attempt + 1 < attempts:
                delay = base_delay * (2**attempt)
                if logger is not None:
                    logger.warning(
                        "Transient Garmin API error (HTTP %s) during %s; "
                        "retrying in %.1fs (attempt %d/%d).",
                        exc.status_code,
                        operation,
                        delay,
                        attempt + 1,
                        attempts,
                    )
                sleep_fn(delay)
                continue
            raise error_cls(f"{prefix}: {format_garmin_http_error(exc)}") from exc
        except requests.RequestException as exc:
            last_exc = exc
            if attempt + 1 < attempts:
                delay = base_delay * (2**attempt)
                if logger is not None:
                    logger.warning(
                        "Network error during Garmin %s (%s); retrying in %.1fs (attempt %d/%d).",
                        operation,
                        exc,
                        delay,
                        attempt + 1,
                        attempts,
                    )
                sleep_fn(delay)
                continue
            raise error_cls(f"{prefix}: {exc}") from exc
        except GarminPersonalApiError as exc:
            raise error_cls(f"{prefix}: {exc}") from exc

    raise error_cls(f"{prefix}: {last_exc}")  # pragma: no cover


def authenticate(
    config: GarminConfig,
    *,
    force_refresh: bool = False,
    authenticator_cls: type[Any] = PersonalApiAuthenticator,
    client_cls: type[Any] = GarminPersonalApiClient,
    key_resolver: Callable[..., str] = resolve_api_key,
    max_retry_attempts: int = DEFAULT_MAX_RETRY_ATTEMPTS,
    retry_base_delay: float = DEFAULT_RETRY_BASE_DELAY_SECONDS,
    sleep_fn: Callable[[float], None] = time.sleep,
    logger: logging.Logger | None = None,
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

    with authenticator_cls(
        timeout=config.timeout,
        bearer_token_cache_file=config.bearer_token_cache_file,
    ) as authenticator:
        token = execute_garmin_with_retry(
            lambda: authenticator.obtain_token(resolved_key, force_refresh=force_refresh),
            operation="token exchange",
            error_cls=GarminAuthError,
            error_prefix="Garmin Personal API token exchange failed",
            max_attempts=max_retry_attempts,
            base_delay=retry_base_delay,
            sleep_fn=sleep_fn,
            logger=logger,
        )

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
