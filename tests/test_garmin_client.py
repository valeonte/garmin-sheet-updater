"""Unit tests for Garmin Connect Personal API authentication and endpoint discovery."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, ClassVar

import pytest
import requests
from garmin_personal_api import BearerToken, GarminPersonalApiError, HttpError

from garmin_sheet_updater.config import GarminConfig
from garmin_sheet_updater.garmin_client import (
    PERSONAL_API_SETTINGS_URL,
    GarminApiError,
    GarminAuthError,
    authenticate,
    execute_garmin_with_retry,
    format_garmin_http_error,
    format_http_error_body,
    list_available_api_methods,
)


class FakeAuthenticator:
    """Fake PersonalApiAuthenticator for unit testing token exchange."""

    instances: ClassVar[list[FakeAuthenticator]] = []
    obtain_error: ClassVar[Exception | None] = None
    obtain_sequence: ClassVar[list[BearerToken | Exception]] = []
    returned_token: ClassVar[BearerToken] = BearerToken(
        access_token="bearer-jwt-token",
        expires_at=9_999_999_999.0,
    )

    def __init__(
        self,
        *,
        timeout: float,
        bearer_token_cache_file: Path,
    ) -> None:
        self.timeout = timeout
        self.bearer_token_cache_file = bearer_token_cache_file
        self.closed = False
        self.seen_api_key: str | None = None
        self.seen_force_refresh: bool | None = None
        self.obtain_calls = 0
        FakeAuthenticator.instances.append(self)

    def __enter__(self) -> FakeAuthenticator:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.closed = True

    def obtain_token(self, api_key: str, *, force_refresh: bool = False) -> BearerToken:
        self.seen_api_key = api_key
        self.seen_force_refresh = force_refresh
        self.obtain_calls += 1
        if FakeAuthenticator.obtain_sequence:
            next_item = FakeAuthenticator.obtain_sequence.pop(0)
            if isinstance(next_item, Exception):
                raise next_item
            return next_item
        if FakeAuthenticator.obtain_error is not None:
            raise FakeAuthenticator.obtain_error
        return FakeAuthenticator.returned_token


class FakePersonalApiClient:
    """Fake GarminPersonalApiClient capturing constructor arguments."""

    def __init__(self, bearer_token: str, *, timeout: float) -> None:
        self.bearer_token = bearer_token
        self.timeout = timeout


@pytest.fixture(autouse=True)
def _reset_fakes() -> None:
    FakeAuthenticator.instances = []
    FakeAuthenticator.obtain_error = None
    FakeAuthenticator.obtain_sequence = []


def test_authenticate_resolves_key_exchanges_token_and_builds_client() -> None:
    config = GarminConfig(
        api_key="personal-key-123",
        api_key_file=None,
        bearer_token_cache_file=Path("/tmp/token-cache.json"),
        timeout=20.0,
    )
    resolved_calls: list[tuple[str | None, Path | None]] = []

    def _fake_resolver(*, api_key: str | None, key_file: Path | None) -> str:
        resolved_calls.append((api_key, key_file))
        return "resolved-key"

    client = authenticate(
        config,
        force_refresh=True,
        authenticator_cls=FakeAuthenticator,
        client_cls=FakePersonalApiClient,
        key_resolver=_fake_resolver,
    )

    assert resolved_calls == [("personal-key-123", None)]
    assert len(FakeAuthenticator.instances) == 1
    auth = FakeAuthenticator.instances[0]
    assert auth.closed is True
    assert auth.timeout == 20.0
    assert auth.bearer_token_cache_file == Path("/tmp/token-cache.json")
    assert auth.seen_api_key == "resolved-key"
    assert auth.seen_force_refresh is True
    assert client.bearer_token == "bearer-jwt-token"
    assert client.timeout == 20.0


def test_authenticate_wraps_missing_key_error_with_settings_url() -> None:
    config = GarminConfig()

    def _missing_key(*, api_key: str | None, key_file: Path | None) -> str:
        raise GarminPersonalApiError("No personal API key was provided.")

    with pytest.raises(GarminAuthError, match=PERSONAL_API_SETTINGS_URL):
        authenticate(
            config,
            authenticator_cls=FakeAuthenticator,
            client_cls=FakePersonalApiClient,
            key_resolver=_missing_key,
        )


def test_authenticate_wraps_http_token_exchange_error() -> None:
    FakeAuthenticator.obtain_error = HttpError(
        status_code=401,
        method="POST",
        url="https://personal.connectapi.garmin.com/token",
        response_text="Invalid key",
    )
    config = GarminConfig(api_key="bad-key")

    with pytest.raises(GarminAuthError, match="token exchange failed"):
        authenticate(
            config,
            authenticator_cls=FakeAuthenticator,
            client_cls=FakePersonalApiClient,
            key_resolver=lambda *, api_key, key_file: "bad-key",
        )

    assert FakeAuthenticator.instances[0].closed is True


def test_list_available_api_methods_discovers_get_and_search_and_filters() -> None:
    class SampleClient:
        def get_daily_sleep(self, calendar_date: str) -> dict[str, Any]:
            return {}

        def search_activities(self, *, limit: int = 20) -> list[dict[str, Any]]:
            return []

        def download_activity(self, activity_id: int) -> bytes:
            return b""

    all_methods = list_available_api_methods(SampleClient)
    assert [name for name, _sig in all_methods] == ["get_daily_sleep", "search_activities"]

    filtered = list_available_api_methods(SampleClient, name_filter="ACTIVITY")
    assert filtered == []

    filtered_act = list_available_api_methods(SampleClient, name_filter="ACTIVITIES")
    assert len(filtered_act) == 1
    assert filtered_act[0][0] == "search_activities"
    assert "limit" in filtered_act[0][1]


def test_format_http_error_body_and_garmin_http_error() -> None:
    cloudflare_html = (
        "<!DOCTYPE html><html><head><title>personal.connectapi.garmin.com | "
        "504: Gateway time-out</title></head><body>huge body</body></html>"
    )
    assert (
        format_http_error_body(cloudflare_html)
        == "HTML error page: personal.connectapi.garmin.com | 504: Gateway time-out"
    )
    assert format_http_error_body("<html><body>No title</body></html>") == "HTML error page"
    assert format_http_error_body("<html><title>   </title></html>") == "HTML error page"
    assert format_http_error_body("   ") == ""
    long_text = "x" * 350
    formatted_long = format_http_error_body(long_text, max_chars=20)
    assert formatted_long == f"{'x' * 20}..."

    err_with_html = HttpError(
        status_code=504,
        method="POST",
        url="https://personal.connectapi.garmin.com/token",
        response_text=cloudflare_html,
    )
    assert format_garmin_http_error(err_with_html) == (
        "POST https://personal.connectapi.garmin.com/token returned HTTP 504: "
        "HTML error page: personal.connectapi.garmin.com | 504: Gateway time-out"
    )
    err_empty = HttpError(
        status_code=502,
        method="GET",
        url="https://personal.connectapi.garmin.com/sleep",
        response_text="",
    )
    assert (
        format_garmin_http_error(err_empty)
        == "GET https://personal.connectapi.garmin.com/sleep returned HTTP 502"
    )


def test_authenticate_retries_transient_504_and_network_errors(
    caplog: pytest.LogCaptureFixture,
) -> None:
    FakeAuthenticator.obtain_sequence = [
        HttpError(
            status_code=504,
            method="POST",
            url="https://personal.connectapi.garmin.com/token",
            response_text="<!DOCTYPE html><title>504: Gateway time-out</title>",
        ),
        requests.ReadTimeout("timed out"),
        FakeAuthenticator.returned_token,
    ]
    sleeps: list[float] = []
    logger = logging.getLogger("test.garmin.retry")

    with caplog.at_level(logging.WARNING, logger="test.garmin.retry"):
        client = authenticate(
            GarminConfig(api_key="ok-key"),
            authenticator_cls=FakeAuthenticator,
            client_cls=FakePersonalApiClient,
            key_resolver=lambda *, api_key, key_file: "ok-key",
            max_retry_attempts=4,
            retry_base_delay=1.5,
            sleep_fn=sleeps.append,
            logger=logger,
        )

    assert client.bearer_token == "bearer-jwt-token"
    assert FakeAuthenticator.instances[0].obtain_calls == 3
    assert sleeps == [1.5, 3.0]
    assert "HTTP 504" in caplog.text
    assert "Network error" in caplog.text


def test_execute_garmin_with_retry_exhaustion_and_non_retryable_errors() -> None:
    sleeps: list[float] = []

    def _always_504() -> Any:
        raise HttpError(
            status_code=504,
            method="POST",
            url="https://personal.connectapi.garmin.com/token",
            response_text="<!DOCTYPE html><title>504</title>",
        )

    with pytest.raises(GarminApiError, match="HTML error page: 504"):
        execute_garmin_with_retry(
            _always_504,
            operation="token exchange",
            max_attempts=3,
            base_delay=1.0,
            sleep_fn=sleeps.append,
        )
    assert sleeps == [1.0, 2.0]

    net_sleeps: list[float] = []

    def _always_timeout() -> Any:
        raise requests.ConnectionError("dns failure")

    with pytest.raises(GarminApiError, match="dns failure"):
        execute_garmin_with_retry(
            _always_timeout,
            operation="daily summaries",
            max_attempts=2,
            base_delay=0.5,
            sleep_fn=net_sleeps.append,
        )
    assert net_sleeps == [0.5]

    non_http_calls = 0

    def _other_garmin_error() -> Any:
        nonlocal non_http_calls
        non_http_calls += 1
        raise GarminPersonalApiError("bad jwt")

    with pytest.raises(GarminApiError, match="bad jwt"):
        execute_garmin_with_retry(
            _other_garmin_error,
            operation="token exchange",
            max_attempts=3,
            sleep_fn=lambda _d: None,
        )
    assert non_http_calls == 1
