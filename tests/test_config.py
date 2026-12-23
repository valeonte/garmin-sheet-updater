"""Unit tests for Garmin Personal API and Withings OAuth configuration loading."""

from __future__ import annotations

from pathlib import Path

import pytest
from garmin_personal_api import DEFAULT_BEARER_TOKEN_CACHE_FILE
from garmin_personal_api.constants import DEFAULT_TIMEOUT_SECONDS

from garmin_sheet_updater.config import (
    DEFAULT_GOOGLE_SHEET_TAB,
    DEFAULT_SYNC_LOG_DIR,
    DEFAULT_WITHINGS_TOKEN_CACHE_FILE,
    GarminConfig,
    GoogleSheetsConfig,
    WithingsConfig,
    load_garmin_config,
    load_google_sheets_config,
    load_sync_log_dir,
    load_withings_config,
)


def test_load_garmin_config_defaults() -> None:
    config = load_garmin_config(environ={})
    assert config == GarminConfig(
        api_key=None,
        api_key_file=None,
        bearer_token_cache_file=DEFAULT_BEARER_TOKEN_CACHE_FILE,
        timeout=DEFAULT_TIMEOUT_SECONDS,
    )


def test_garmin_config_hides_api_key_in_repr() -> None:
    config = GarminConfig(api_key="super-secret-personal-key")
    assert "super-secret-personal-key" not in repr(config)


def test_load_garmin_config_populates_and_strips_values() -> None:
    config = load_garmin_config(
        environ={
            "GARMIN_PERSONAL_API_KEY": "  my-api-key  ",
            "GARMIN_PERSONAL_API_KEY_FILE": " /tmp/key-file ",
            "GARMIN_PERSONAL_API_TOKEN_CACHE": " /tmp/token-cache.json ",
            "GARMIN_PERSONAL_API_TIMEOUT": "45.5",
        }
    )
    assert config.api_key == "my-api-key"
    assert config.api_key_file == Path("/tmp/key-file")
    assert config.bearer_token_cache_file == Path("/tmp/token-cache.json")
    assert config.timeout == 45.5


def test_load_garmin_config_explicit_overrides_env() -> None:
    config = load_garmin_config(
        environ={
            "GARMIN_PERSONAL_API_KEY": "env-key",
            "GARMIN_PERSONAL_API_KEY_FILE": "/env/key-file",
        },
        api_key="  explicit-key  ",
        api_key_file=Path("/explicit/key-file"),
    )
    assert config.api_key == "explicit-key"
    assert config.api_key_file == Path("/explicit/key-file")


def test_load_garmin_config_treats_blank_strings_as_none() -> None:
    config = load_garmin_config(
        environ={
            "GARMIN_PERSONAL_API_KEY": "   ",
            "GARMIN_PERSONAL_API_KEY_FILE": "",
            "GARMIN_PERSONAL_API_TOKEN_CACHE": "  ",
            "GARMIN_PERSONAL_API_TIMEOUT": "  ",
        }
    )
    assert config.api_key is None
    assert config.api_key_file is None
    assert config.bearer_token_cache_file == DEFAULT_BEARER_TOKEN_CACHE_FILE
    assert config.timeout == DEFAULT_TIMEOUT_SECONDS


@pytest.mark.parametrize("raw_timeout", ["abc", "0", "-5"])
def test_load_garmin_config_rejects_invalid_timeout(raw_timeout: str) -> None:
    with pytest.raises(ValueError, match="GARMIN_PERSONAL_API_TIMEOUT"):
        load_garmin_config(environ={"GARMIN_PERSONAL_API_TIMEOUT": raw_timeout})


def test_load_garmin_config_reads_env_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text(
        "GARMIN_PERSONAL_API_KEY=key-from-env-file\n"
        "GARMIN_PERSONAL_API_TOKEN_CACHE=/custom/cache.json\n"
        "GARMIN_PERSONAL_API_TIMEOUT=15\n",
        encoding="utf-8",
    )
    monkeypatch.delenv("GARMIN_PERSONAL_API_KEY", raising=False)
    monkeypatch.delenv("GARMIN_PERSONAL_API_KEY_FILE", raising=False)
    monkeypatch.delenv("GARMIN_PERSONAL_API_TOKEN_CACHE", raising=False)
    monkeypatch.delenv("GARMIN_PERSONAL_API_TIMEOUT", raising=False)

    config = load_garmin_config(env_file=env_file)
    assert config.api_key == "key-from-env-file"
    assert config.bearer_token_cache_file == Path("/custom/cache.json")
    assert config.timeout == 15.0


def test_load_withings_config_defaults() -> None:
    config = load_withings_config(environ={})
    assert config == WithingsConfig(
        client_id=None,
        client_secret=None,
        callback_uri=None,
        token_cache_file=DEFAULT_WITHINGS_TOKEN_CACHE_FILE,
        timeout=DEFAULT_TIMEOUT_SECONDS,
    )


def test_withings_config_hides_client_secret_in_repr() -> None:
    config = WithingsConfig(client_id="cid", client_secret="super-secret-withings")
    assert "super-secret-withings" not in repr(config)


def test_load_withings_config_populates_strips_and_overrides() -> None:
    config = load_withings_config(
        environ={
            "WITHINGS_CLIENT_ID": "  env-id  ",
            "WITHINGS_CLIENT_SECRET": "  env-secret  ",
            "WITHINGS_CALLBACK_URI": " https://example.com/cb ",
            "WITHINGS_TOKEN_CACHE": " /tmp/withings.json ",
            "WITHINGS_TIMEOUT": "25",
        }
    )
    assert config.client_id == "env-id"
    assert config.client_secret == "env-secret"
    assert config.callback_uri == "https://example.com/cb"
    assert config.token_cache_file == Path("/tmp/withings.json")
    assert config.timeout == 25.0

    overridden = load_withings_config(
        environ={"WITHINGS_CLIENT_ID": "env-id"},
        client_id="  explicit-id ",
        client_secret=" explicit-secret ",
        callback_uri=" https://override.example/cb ",
        token_cache_file=Path("/override/tokens.json"),
    )
    assert overridden.client_id == "explicit-id"
    assert overridden.client_secret == "explicit-secret"
    assert overridden.callback_uri == "https://override.example/cb"
    assert overridden.token_cache_file == Path("/override/tokens.json")


@pytest.mark.parametrize("raw_timeout", ["bad", "0", "-1"])
def test_load_withings_config_rejects_invalid_timeout(raw_timeout: str) -> None:
    with pytest.raises(ValueError, match="WITHINGS_TIMEOUT"):
        load_withings_config(environ={"WITHINGS_TIMEOUT": raw_timeout})


def test_load_google_sheets_config_defaults_and_overrides() -> None:
    default_cfg = load_google_sheets_config(environ={})
    assert default_cfg == GoogleSheetsConfig(
        service_account_file=None,
        spreadsheet_id=None,
        sheet_tab=DEFAULT_GOOGLE_SHEET_TAB,
        timeout=DEFAULT_TIMEOUT_SECONDS,
    )

    from_env = load_google_sheets_config(
        environ={
            "GOOGLE_SERVICE_ACCOUNT_FILE": " /tmp/sa.json ",
            "GOOGLE_SHEET_ID": " sheet-abc ",
            "GOOGLE_SHEET_TAB": " Custom Tab ",
            "GOOGLE_SHEETS_TIMEOUT": "40",
        }
    )
    assert from_env.service_account_file == Path("/tmp/sa.json")
    assert from_env.spreadsheet_id == "sheet-abc"
    assert from_env.sheet_tab == "Custom Tab"
    assert from_env.timeout == 40.0

    overridden = load_google_sheets_config(
        environ={"GOOGLE_SHEET_ID": "env-sheet"},
        service_account_file=Path("/override/sa.json"),
        spreadsheet_id=" override-sheet ",
        sheet_tab=" Override Tab ",
    )
    assert overridden.service_account_file == Path("/override/sa.json")
    assert overridden.spreadsheet_id == "override-sheet"
    assert overridden.sheet_tab == "Override Tab"


@pytest.mark.parametrize("raw_timeout", ["bad", "0", "-2"])
def test_load_google_sheets_config_rejects_invalid_timeout(raw_timeout: str) -> None:
    with pytest.raises(ValueError, match="GOOGLE_SHEETS_TIMEOUT"):
        load_google_sheets_config(environ={"GOOGLE_SHEETS_TIMEOUT": raw_timeout})


def test_load_sync_log_dir() -> None:
    assert load_sync_log_dir(environ={}) == DEFAULT_SYNC_LOG_DIR
    assert load_sync_log_dir(environ={"SYNC_LOG_DIR": " /tmp/my-logs "}) == Path("/tmp/my-logs")
    assert load_sync_log_dir(environ={"SYNC_LOG_DIR": "/env"}, log_dir=Path("/cli")) == Path("/cli")
