"""Unit tests for Garmin Connect authentication and API discovery."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any, ClassVar

import pytest
from garminconnect import (
    GarminConnectAuthenticationError,
    GarminConnectConnectionError,
    GarminConnectTooManyRequestsError,
)

from garmin_sheet_updater.config import GarminConfig
from garmin_sheet_updater.garmin_client import (
    GarminAuthError,
    _default_prompt_email,
    _default_prompt_mfa,
    _default_prompt_password,
    authenticate,
    list_available_api_methods,
)


class FakeGarminClient:
    """Configurable fake Garmin client for testing authentication paths."""

    instances: ClassVar[list[FakeGarminClient]] = []
    token_error: ClassVar[Exception | None] = None
    credential_error: ClassVar[Exception | None] = None

    def __init__(
        self,
        email: str | None = None,
        password: str | None = None,
        *,
        is_cn: bool = False,
        prompt_mfa: Callable[[], str] | None = None,
    ) -> None:
        self.email = email
        self.password = password
        self.is_cn = is_cn
        self.prompt_mfa = prompt_mfa
        self.login_tokenstore: str | None = None
        FakeGarminClient.instances.append(self)

    def login(self, tokenstore: str | None = None) -> tuple[None, None]:
        self.login_tokenstore = tokenstore
        if self.email is None and self.password is None:
            if FakeGarminClient.token_error is not None:
                raise FakeGarminClient.token_error
            return (None, None)
        if FakeGarminClient.credential_error is not None:
            raise FakeGarminClient.credential_error
        return (None, None)


@pytest.fixture(autouse=True)
def _reset_fake_client() -> None:
    FakeGarminClient.instances = []
    FakeGarminClient.token_error = None
    FakeGarminClient.credential_error = None


def test_authenticate_reuses_cached_tokens() -> None:
    config = GarminConfig(tokenstore=Path("/tmp/garmin-tokens"), is_cn=True)
    client = authenticate(config, client_cls=FakeGarminClient)

    assert len(FakeGarminClient.instances) == 1
    assert client.email is None
    assert client.is_cn is True
    assert client.login_tokenstore == "/tmp/garmin-tokens"


def test_authenticate_rate_limit_on_token_login_fails_immediately() -> None:
    FakeGarminClient.token_error = GarminConnectTooManyRequestsError("429")
    config = GarminConfig(email="a@b.com", password="pw")

    with pytest.raises(GarminAuthError, match="rate-limited"):
        authenticate(config, client_cls=FakeGarminClient)

    assert len(FakeGarminClient.instances) == 1


def test_authenticate_falls_back_to_config_credentials() -> None:
    FakeGarminClient.token_error = FileNotFoundError("no tokens")
    config = GarminConfig(
        email="runner@example.com",
        password="secret",
        tokenstore=Path("/tmp/tokens"),
    )

    mfa_cb = lambda: "123456"  # noqa: E731
    client = authenticate(config, client_cls=FakeGarminClient, prompt_mfa=mfa_cb)

    assert len(FakeGarminClient.instances) == 2
    assert client.email == "runner@example.com"
    assert client.password == "secret"
    assert client.prompt_mfa is mfa_cb
    assert client.login_tokenstore == "/tmp/tokens"


def test_authenticate_prompts_interactively_when_credentials_missing() -> None:
    FakeGarminClient.token_error = GarminConnectAuthenticationError("expired")
    config = GarminConfig(tokenstore=Path("/tmp/tokens"))

    client = authenticate(
        config,
        interactive=True,
        client_cls=FakeGarminClient,
        prompt_email=lambda: "  prompted@example.com  ",
        prompt_password=lambda: "prompted-pw",
        prompt_mfa=lambda: "999999",
    )

    assert client.email == "prompted@example.com"
    assert client.password == "prompted-pw"
    assert client.prompt_mfa is not None


def test_authenticate_raises_when_non_interactive_and_missing_credentials() -> None:
    FakeGarminClient.token_error = GarminConnectConnectionError("no session")
    config = GarminConfig()

    with pytest.raises(GarminAuthError, match="credentials are missing"):
        authenticate(config, interactive=False, client_cls=FakeGarminClient)


def test_authenticate_non_interactive_disables_mfa_callback() -> None:
    FakeGarminClient.token_error = FileNotFoundError("missing")
    config = GarminConfig(email="u@example.com", password="pw")

    client = authenticate(config, interactive=False, client_cls=FakeGarminClient)
    assert client.prompt_mfa is None


def test_authenticate_wraps_credential_login_errors() -> None:
    FakeGarminClient.token_error = FileNotFoundError("missing")
    FakeGarminClient.credential_error = GarminConnectAuthenticationError("bad password")
    config = GarminConfig(email="u@example.com", password="wrong")

    with pytest.raises(GarminAuthError, match="login failed"):
        authenticate(config, interactive=False, client_cls=FakeGarminClient)


def test_default_prompt_helpers(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("builtins.input", lambda _prompt: "  value@example.com  ")
    monkeypatch.setattr(
        "garmin_sheet_updater.garmin_client.getpass",
        lambda _prompt: "hidden-pass",
    )
    assert _default_prompt_email() == "value@example.com"
    assert _default_prompt_mfa() == "value@example.com"
    assert _default_prompt_password() == "hidden-pass"


def test_list_available_api_methods_discovers_and_filters() -> None:
    class SampleClient:
        def get_sleep_data(self, cdate: str) -> dict[str, Any]:
            return {}

        def get_hrv_data(self, cdate: str) -> dict[str, Any]:
            return {}

        def upload_activity(self, path: str) -> None:
            return None

    all_methods = list_available_api_methods(SampleClient)
    assert [name for name, _sig in all_methods] == ["get_hrv_data", "get_sleep_data"]

    filtered = list_available_api_methods(SampleClient, name_filter="SLEEP")
    assert len(filtered) == 1
    assert filtered[0][0] == "get_sleep_data"
    assert "cdate" in filtered[0][1]
