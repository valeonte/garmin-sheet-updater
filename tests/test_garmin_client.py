"""Unit tests for Garmin Connect Personal API authentication and endpoint discovery."""

from __future__ import annotations

from pathlib import Path
from typing import Any, ClassVar

import pytest
from garmin_personal_api import BearerToken, GarminPersonalApiError, HttpError

from garmin_sheet_updater.config import GarminConfig
from garmin_sheet_updater.garmin_client import (
    PERSONAL_API_SETTINGS_URL,
    GarminAuthError,
    authenticate,
    list_available_api_methods,
)


class FakeAuthenticator:
    """Fake PersonalApiAuthenticator for unit testing token exchange."""

    instances: ClassVar[list[FakeAuthenticator]] = []
    obtain_error: ClassVar[Exception | None] = None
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
        FakeAuthenticator.instances.append(self)

    def __enter__(self) -> FakeAuthenticator:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.closed = True

    def obtain_token(self, api_key: str, *, force_refresh: bool = False) -> BearerToken:
        self.seen_api_key = api_key
        self.seen_force_refresh = force_refresh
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
