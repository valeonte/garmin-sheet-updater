"""Unit tests for the Withings OAuth 2.0 and REST API client."""

from __future__ import annotations

import json
import logging
import stat
from datetime import date
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import pytest
import requests

from garmin_sheet_updater.config import WithingsConfig
from garmin_sheet_updater.withings_client import (
    WITHINGS_ACTIVITY_URL,
    WITHINGS_MEASURE_URL,
    WITHINGS_OAUTH_TOKEN_URL,
    WithingsApiError,
    WithingsAuthError,
    WithingsClient,
    WithingsToken,
    build_authorize_url,
    extract_authorization_code,
    load_token_cache,
    save_token_cache,
    scale_withings_measure,
)


class FakeResponse:
    """Minimal fake requests.Response."""

    def __init__(
        self,
        payload: Any,
        *,
        status_code: int = 200,
        json_error: bool = False,
        text: str = "",
    ) -> None:
        self._payload = payload
        self.status_code = status_code
        self._json_error = json_error
        self.text = text or (json.dumps(payload) if not json_error else "not-json")

    def json(self) -> Any:
        if self._json_error:
            raise ValueError("Invalid JSON")
        return self._payload


class FakeSession:
    """Queued fake requests.Session recording POST calls."""

    def __init__(self, responses: list[FakeResponse | Exception]) -> None:
        self._responses = list(responses)
        self.calls: list[dict[str, Any]] = []
        self.closed = False

    def post(
        self,
        url: str,
        *,
        data: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        timeout: float | None = None,
    ) -> FakeResponse:
        self.calls.append({"url": url, "data": data, "headers": headers, "timeout": timeout})
        next_item = self._responses.pop(0)
        if isinstance(next_item, Exception):
            raise next_item
        return next_item

    def close(self) -> None:
        self.closed = True


def _make_config(tmp_path: Path) -> WithingsConfig:
    return WithingsConfig(
        client_id="client-123",
        client_secret="secret-456",
        callback_uri="https://example.com/withings/callback",
        token_cache_file=tmp_path / "withings" / "tokens.json",
        timeout=15.0,
    )


def test_scale_withings_measure_avoids_float_precision_noise() -> None:
    assert scale_withings_measure(72500, -3) == 72.5
    assert scale_withings_measure(1845, -2) == 18.45
    assert scale_withings_measure(340, -2) == 3.4
    assert scale_withings_measure(5, 0) == 5.0


def test_token_serialization_expiry_and_repr() -> None:
    token = WithingsToken(
        access_token="access-secret",
        refresh_token="refresh-secret",
        expires_at=1000.0,
        scope="user.metrics,user.activity",
        userid="99",
    )
    assert "access-secret" not in repr(token)
    assert "refresh-secret" not in repr(token)
    assert token.is_expired(now=900.0) is False
    assert token.is_expired(now=950.0) is True
    assert WithingsToken.from_dict(token.to_dict()) == token


def test_token_from_dict_validation_errors() -> None:
    with pytest.raises(WithingsAuthError, match="missing required fields"):
        WithingsToken.from_dict({"access_token": "a"})
    with pytest.raises(WithingsAuthError, match="invalid expires_at"):
        WithingsToken.from_dict({"access_token": "a", "refresh_token": "r", "expires_at": "nope"})


def test_token_cache_save_load_and_permissions(tmp_path: Path) -> None:
    cache_file = tmp_path / "nested" / "tokens.json"
    assert load_token_cache(cache_file) is None

    token = WithingsToken(
        access_token="acc-1",
        refresh_token="ref-1",
        expires_at=5000.0,
        scope="user.metrics",
        userid="1234",
    )
    save_token_cache(cache_file, token)
    mode = stat.S_IMODE(cache_file.stat().st_mode)
    assert mode == 0o600
    assert load_token_cache(cache_file) == token


def test_load_token_cache_rejects_corrupt_or_non_dict_file(tmp_path: Path) -> None:
    bad_json = tmp_path / "bad.json"
    bad_json.write_text("{broken", encoding="utf-8")
    with pytest.raises(WithingsAuthError, match="Failed to read"):
        load_token_cache(bad_json)

    list_json = tmp_path / "list.json"
    list_json.write_text("[]", encoding="utf-8")
    with pytest.raises(WithingsAuthError, match="Invalid Withings token cache format"):
        load_token_cache(list_json)


def test_save_token_cache_cleans_up_temp_file_on_replace_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cache_file = tmp_path / "tokens.json"
    token = WithingsToken(access_token="a", refresh_token="r", expires_at=100.0)

    def _boom(_src: Path, _dst: Path) -> None:
        raise OSError("disk full")

    monkeypatch.setattr("garmin_sheet_updater.withings_client.os.replace", _boom)
    with pytest.raises(OSError, match="disk full"):
        save_token_cache(cache_file, token)
    assert list(tmp_path.glob(".withings-token-*")) == []


def test_build_authorize_url_and_missing_config_validation(tmp_path: Path) -> None:
    config = _make_config(tmp_path)
    url, state = build_authorize_url(config, state="fixed-state")
    assert state == "fixed-state"
    parsed = urlparse(url)
    params = parse_qs(parsed.query)
    assert params["client_id"] == ["client-123"]
    assert params["redirect_uri"] == ["https://example.com/withings/callback"]
    assert params["scope"] == ["user.metrics,user.activity"]
    assert params["state"] == ["fixed-state"]

    with pytest.raises(WithingsAuthError, match="WITHINGS_CLIENT_ID"):
        build_authorize_url(WithingsConfig())
    with pytest.raises(WithingsAuthError, match="WITHINGS_CALLBACK_URI"):
        build_authorize_url(WithingsConfig(client_id="id", client_secret="sec"))


def test_extract_authorization_code_handles_bare_url_state_and_errors() -> None:
    assert extract_authorization_code("  raw-code-123  ") == "raw-code-123"
    assert (
        extract_authorization_code(
            "https://example.com/cb?code=abc123&state=xyz",
            expected_state="xyz",
        )
        == "abc123"
    )
    with pytest.raises(WithingsAuthError, match="cannot be empty"):
        extract_authorization_code("   ")
    with pytest.raises(WithingsAuthError, match="access_denied"):
        extract_authorization_code("https://example.com/cb?error=access_denied")
    with pytest.raises(WithingsAuthError, match="does not contain a 'code'"):
        extract_authorization_code("https://example.com/cb?state=xyz")
    with pytest.raises(WithingsAuthError, match="state mismatch"):
        extract_authorization_code(
            "https://example.com/cb?code=abc123&state=wrong",
            expected_state="expected",
        )


def test_exchange_authorization_code_persists_token(tmp_path: Path) -> None:
    config = _make_config(tmp_path)
    session = FakeSession(
        [
            FakeResponse(
                {
                    "status": 0,
                    "body": {
                        "access_token": "acc-new",
                        "refresh_token": "ref-new",
                        "expires_in": 10800,
                        "token_type": "Bearer",
                        "scope": "user.metrics,user.activity",
                        "userid": 42,
                    },
                }
            )
        ]
    )

    with WithingsClient(config, session=session, clock=lambda: 1000.0) as client:
        token = client.exchange_authorization_code(
            "https://example.com/withings/callback?code=auth-code&state=s1",
            expected_state="s1",
        )

    assert token.access_token == "acc-new"
    assert token.refresh_token == "ref-new"
    assert token.expires_at == 11800.0
    assert token.userid == "42"
    assert load_token_cache(config.token_cache_file) == token
    assert session.calls[0]["url"] == WITHINGS_OAUTH_TOKEN_URL
    assert session.calls[0]["data"]["grant_type"] == "authorization_code"
    assert session.calls[0]["data"]["code"] == "auth-code"
    assert session.closed is False  # caller-supplied session is not closed


def test_refresh_access_token_persists_rotated_refresh_token(tmp_path: Path) -> None:
    config = _make_config(tmp_path)
    initial = WithingsToken(
        access_token="expired-acc",
        refresh_token="ref-v1",
        expires_at=500.0,
    )
    save_token_cache(config.token_cache_file, initial)

    session = FakeSession(
        [
            FakeResponse(
                {
                    "status": 0,
                    "body": {
                        "access_token": "fresh-acc",
                        "refresh_token": "ref-v2-rotated",
                        "expires_in": 10800,
                        "token_type": "Bearer",
                        "scope": "user.metrics,user.activity",
                        "userid": "42",
                    },
                }
            )
        ]
    )
    client = WithingsClient(config, session=session, clock=lambda: 1000.0)
    access = client.ensure_access_token()

    assert access == "fresh-acc"
    assert session.calls[0]["data"]["grant_type"] == "refresh_token"
    assert session.calls[0]["data"]["refresh_token"] == "ref-v1"
    persisted = load_token_cache(config.token_cache_file)
    assert persisted is not None
    assert persisted.refresh_token == "ref-v2-rotated"
    assert persisted.access_token == "fresh-acc"


def test_missing_cached_token_raises_helpful_auth_error(tmp_path: Path) -> None:
    config = _make_config(tmp_path)
    client = WithingsClient(config, session=FakeSession([]))
    with pytest.raises(WithingsAuthError, match="withings-auth"):
        client.ensure_access_token()
    with pytest.raises(WithingsAuthError, match="withings-auth"):
        client.refresh_access_token()


def test_call_api_retries_once_on_withings_401_status(tmp_path: Path) -> None:
    config = _make_config(tmp_path)
    initial = WithingsToken(
        access_token="stale-acc",
        refresh_token="ref-1",
        expires_at=9999.0,
    )
    session = FakeSession(
        [
            FakeResponse({"status": 401, "error": "invalid_token"}),
            FakeResponse(
                {
                    "status": 0,
                    "body": {
                        "access_token": "refreshed-acc",
                        "refresh_token": "ref-2",
                        "expires_in": 10800,
                    },
                }
            ),
            FakeResponse(
                {
                    "status": 0,
                    "body": {"activities": [{"date": "2026-12-22", "steps": 6543}], "more": False},
                }
            ),
        ]
    )
    client = WithingsClient(config, token=initial, session=session, clock=lambda: 1000.0)
    activities = client.get_daily_activity(date(2026, 12, 22), date(2026, 12, 22))
    assert activities == [{"date": "2026-12-22", "steps": 6543}]
    assert len(session.calls) == 3
    assert session.calls[2]["headers"] == {"Authorization": "Bearer refreshed-acc"}


def test_get_body_measurements_and_activity_pagination(tmp_path: Path) -> None:
    config = _make_config(tmp_path)
    token = WithingsToken(access_token="ok-acc", refresh_token="ok-ref", expires_at=9999.0)
    session = FakeSession(
        [
            FakeResponse(
                {
                    "status": 0,
                    "body": {
                        "timezone": "Europe/London",
                        "measuregrps": [{"grpid": 1}],
                        "more": 1,
                        "offset": 50,
                    },
                }
            ),
            FakeResponse(
                {
                    "status": 0,
                    "body": {
                        "timezone": "Europe/London",
                        "measuregrps": [{"grpid": 2}],
                        "more": 0,
                        "offset": 50,
                    },
                }
            ),
            FakeResponse(
                {
                    "status": 0,
                    "body": {
                        "activities": [{"date": "2026-12-21", "steps": 1000}],
                        "more": True,
                        "offset": 10,
                    },
                }
            ),
            FakeResponse(
                {
                    "status": 0,
                    "body": {
                        "activities": [{"date": "2026-12-22", "steps": 2000}],
                        "more": False,
                        "offset": 10,
                    },
                }
            ),
        ]
    )
    client = WithingsClient(config, token=token, session=session, clock=lambda: 1000.0)

    meas = client.get_body_measurements(date(2026, 12, 21), date(2026, 12, 22))
    assert meas == {"timezone": "Europe/London", "measuregrps": [{"grpid": 1}, {"grpid": 2}]}
    assert session.calls[0]["url"] == WITHINGS_MEASURE_URL
    assert session.calls[0]["data"]["meastypes"] == "1,6,8,76,88"
    assert session.calls[1]["data"]["offset"] == 50

    acts = client.get_daily_activity(date(2026, 12, 21), date(2026, 12, 22))
    assert len(acts) == 2
    assert session.calls[2]["url"] == WITHINGS_ACTIVITY_URL
    assert session.calls[3]["data"]["offset"] == 10


def test_date_validation_and_error_paths(tmp_path: Path) -> None:
    config = _make_config(tmp_path)
    token = WithingsToken(access_token="ok-acc", refresh_token="ok-ref", expires_at=9999.0)

    client_bad_dates = WithingsClient(config, token=token, session=FakeSession([]))
    with pytest.raises(ValueError, match="end_date"):
        client_bad_dates.get_body_measurements(date(2026, 12, 23), date(2026, 12, 22))
    with pytest.raises(ValueError, match="end_date"):
        client_bad_dates.get_daily_activity(date(2026, 12, 23), date(2026, 12, 22))

    # Network error
    net_client = WithingsClient(
        config,
        token=token,
        session=FakeSession([requests.ConnectionError("offline")]),
        clock=lambda: 1000.0,
        max_retry_attempts=1,
    )
    with pytest.raises(WithingsApiError, match="HTTP request"):
        net_client.get_daily_activity(date(2026, 12, 22), date(2026, 12, 22))

    # HTTP 500
    http_err_client = WithingsClient(
        config,
        token=token,
        session=FakeSession([FakeResponse({}, status_code=500, text="Server Error")]),
        clock=lambda: 1000.0,
        max_retry_attempts=1,
    )
    with pytest.raises(WithingsApiError, match="HTTP 500"):
        http_err_client.get_daily_activity(date(2026, 12, 22), date(2026, 12, 22))

    # Non-JSON
    non_json_client = WithingsClient(
        config,
        token=token,
        session=FakeSession([FakeResponse(None, json_error=True)]),
        clock=lambda: 1000.0,
    )
    with pytest.raises(WithingsApiError, match="non-JSON"):
        non_json_client.get_daily_activity(date(2026, 12, 22), date(2026, 12, 22))

    # Non-dict JSON
    list_client = WithingsClient(
        config,
        token=token,
        session=FakeSession([FakeResponse([1, 2, 3])]),
        clock=lambda: 1000.0,
    )
    with pytest.raises(WithingsApiError, match="unexpected payload type"):
        list_client.get_daily_activity(date(2026, 12, 22), date(2026, 12, 22))

    # Non-zero Withings status
    status_err_client = WithingsClient(
        config,
        token=token,
        session=FakeSession([FakeResponse({"status": 2555, "error": "unknown"})]),
        clock=lambda: 1000.0,
    )
    with pytest.raises(WithingsApiError, match="unknown"):
        status_err_client.get_daily_activity(date(2026, 12, 22), date(2026, 12, 22))

    # Missing body
    missing_body_client = WithingsClient(
        config,
        token=token,
        session=FakeSession([FakeResponse({"status": 0})]),
        clock=lambda: 1000.0,
    )
    with pytest.raises(WithingsApiError, match="missing 'body'"):
        missing_body_client.get_daily_activity(date(2026, 12, 22), date(2026, 12, 22))


def test_parse_token_response_error_paths(tmp_path: Path) -> None:
    config = _make_config(tmp_path)

    for payload, match in [
        ({"status": 503, "error": "invalid_code"}, "invalid_code"),
        ({"status": 0, "body": "not-a-dict"}, "missing 'body'"),
        ({"status": 0, "body": {"access_token": "a"}}, "missing required token fields"),
        (
            {
                "status": 0,
                "body": {"access_token": "a", "refresh_token": "r", "expires_in": "bad"},
            },
            "invalid expires_in",
        ),
    ]:
        client = WithingsClient(config, session=FakeSession([FakeResponse(payload)]))
        with pytest.raises(WithingsAuthError, match=match):
            client.exchange_authorization_code("code-123")


def test_post_json_retries_transient_http_and_network_errors(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    config = _make_config(tmp_path)
    token = WithingsToken(access_token="ok-acc", refresh_token="ok-ref", expires_at=9999.0)
    sleeps: list[float] = []
    session = FakeSession(
        [
            requests.ReadTimeout("timeout"),
            FakeResponse({}, status_code=504, text="<!DOCTYPE html><title>504</title>"),
            FakeResponse(
                {
                    "status": 0,
                    "body": {"activities": [{"date": "2026-12-22", "steps": 7777}], "more": False},
                }
            ),
        ]
    )
    logger = logging.getLogger("test.withings.retry")
    client = WithingsClient(
        config,
        token=token,
        session=session,
        clock=lambda: 1000.0,
        max_retry_attempts=4,
        retry_base_delay=1.0,
        sleep_fn=sleeps.append,
        logger=logger,
    )

    with caplog.at_level(logging.WARNING, logger="test.withings.retry"):
        activities = client.get_daily_activity(date(2026, 12, 22), date(2026, 12, 22))

    assert activities == [{"date": "2026-12-22", "steps": 7777}]
    assert sleeps == [1.0, 2.0]
    assert "Network error" in caplog.text
    assert "HTTP 504" in caplog.text

    # Non-retryable 400 fails immediately without sleeping.
    bad_req_sleeps: list[float] = []
    bad_req_client = WithingsClient(
        config,
        token=token,
        session=FakeSession([FakeResponse({}, status_code=400, text="Bad Request")]),
        clock=lambda: 1000.0,
        max_retry_attempts=3,
        sleep_fn=bad_req_sleeps.append,
    )
    with pytest.raises(WithingsApiError, match="HTTP 400"):
        bad_req_client.get_daily_activity(date(2026, 12, 22), date(2026, 12, 22))
    assert bad_req_sleeps == []


def test_client_closes_owned_session(tmp_path: Path) -> None:
    config = _make_config(tmp_path)
    with WithingsClient(config) as client:
        assert client._owns_session is True
