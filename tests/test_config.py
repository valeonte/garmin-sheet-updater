"""Unit tests for configuration loading."""

from __future__ import annotations

from pathlib import Path

import pytest

from garmin_sheet_updater.config import DEFAULT_TOKENSTORE, GarminConfig, load_garmin_config


def test_load_garmin_config_defaults() -> None:
    config = load_garmin_config(environ={})
    assert config == GarminConfig(
        email=None,
        password=None,
        tokenstore=DEFAULT_TOKENSTORE,
        is_cn=False,
    )


def test_load_garmin_config_populates_and_strips_values() -> None:
    config = load_garmin_config(
        environ={
            "GARMIN_EMAIL": "  user@example.com  ",
            "GARMIN_PASSWORD": "  secret  ",
            "GARMINTOKENS": " /tmp/tokens ",
            "GARMIN_IS_CN": "TRUE",
        }
    )
    assert config.email == "user@example.com"
    assert config.password == "secret"
    assert config.tokenstore == Path("/tmp/tokens")
    assert config.is_cn is True


def test_load_garmin_config_treats_blank_strings_as_none() -> None:
    config = load_garmin_config(
        environ={
            "GARMIN_EMAIL": "   ",
            "GARMIN_PASSWORD": "",
            "GARMINTOKENS": "  ",
            "GARMIN_IS_CN": "no",
        }
    )
    assert config.email is None
    assert config.password is None
    assert config.tokenstore == DEFAULT_TOKENSTORE
    assert config.is_cn is False


def test_load_garmin_config_reads_env_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text(
        "GARMIN_EMAIL=fromfile@example.com\n"
        "GARMIN_PASSWORD=filepass\n"
        "GARMINTOKENS=/custom/tokenstore\n"
        "GARMIN_IS_CN=1\n",
        encoding="utf-8",
    )
    monkeypatch.delenv("GARMIN_EMAIL", raising=False)
    monkeypatch.delenv("GARMIN_PASSWORD", raising=False)
    monkeypatch.delenv("GARMINTOKENS", raising=False)
    monkeypatch.delenv("GARMIN_IS_CN", raising=False)

    config = load_garmin_config(env_file=env_file)
    assert config.email == "fromfile@example.com"
    assert config.password == "filepass"
    assert config.tokenstore == Path("/custom/tokenstore")
    assert config.is_cn is True
