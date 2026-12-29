"""Withings OAuth 2.0 authentication and REST API client for body composition and steps."""

from __future__ import annotations

import json
import logging
import os
import secrets
import tempfile
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from enum import IntEnum
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlencode, urlparse

import requests

from garmin_sheet_updater.config import WithingsConfig
from garmin_sheet_updater.garmin_client import format_http_error_body

WITHINGS_DEVELOPER_URL = "https://developer.withings.com/"
WITHINGS_AUTHORIZE_URL = "https://account.withings.com/oauth2_user/authorize2"
WITHINGS_OAUTH_TOKEN_URL = "https://wbsapi.withings.net/v2/oauth2"
WITHINGS_MEASURE_URL = "https://wbsapi.withings.net/measure"
WITHINGS_ACTIVITY_URL = "https://wbsapi.withings.net/v2/measure"

DEFAULT_WITHINGS_SCOPES: tuple[str, ...] = ("user.metrics", "user.activity")
TOKEN_EXPIRY_LEEWAY_SECONDS = 60.0
WITHINGS_INVALID_TOKEN_STATUS = 401
RETRYABLE_HTTP_STATUS_CODES: frozenset[int] = frozenset({429, 500, 502, 503, 504})
DEFAULT_MAX_RETRY_ATTEMPTS = 4
DEFAULT_RETRY_BASE_DELAY_SECONDS = 2.0


class WithingsMeasureType(IntEnum):
    """Withings `getmeas` measurement type IDs for weight and body composition."""

    WEIGHT = 1
    FAT_RATIO = 6
    FAT_MASS_WEIGHT = 8
    MUSCLE_MASS = 76
    BONE_MASS = 88


BODY_COMP_MEASURE_TYPES: tuple[WithingsMeasureType, ...] = (
    WithingsMeasureType.WEIGHT,
    WithingsMeasureType.FAT_RATIO,
    WithingsMeasureType.FAT_MASS_WEIGHT,
    WithingsMeasureType.MUSCLE_MASS,
    WithingsMeasureType.BONE_MASS,
)


class WithingsApiError(RuntimeError):
    """Raised when a Withings API call fails."""


class WithingsAuthError(WithingsApiError):
    """Raised when Withings OAuth authentication or token refresh fails."""


@dataclass(frozen=True, slots=True)
class WithingsToken:
    """Cached Withings OAuth 2.0 access and rotating refresh tokens."""

    access_token: str = field(repr=False)
    refresh_token: str = field(repr=False)
    expires_at: float
    token_type: str = "Bearer"
    scope: str = ""
    userid: str | None = None

    def is_expired(
        self,
        *,
        now: float | None = None,
        leeway_seconds: float = TOKEN_EXPIRY_LEEWAY_SECONDS,
    ) -> bool:
        """Return True if the access token is expired or within `leeway_seconds` of expiry."""
        current_time = time.time() if now is None else now
        return current_time >= (self.expires_at - leeway_seconds)

    def to_dict(self) -> dict[str, Any]:
        """Serialize token fields for disk persistence."""
        return {
            "access_token": self.access_token,
            "refresh_token": self.refresh_token,
            "expires_at": self.expires_at,
            "token_type": self.token_type,
            "scope": self.scope,
            "userid": self.userid,
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> WithingsToken:
        """Parse a `WithingsToken` from a deserialized JSON mapping."""
        access_token = str(payload.get("access_token") or "").strip()
        refresh_token = str(payload.get("refresh_token") or "").strip()
        expires_at_raw = payload.get("expires_at")
        if not access_token or not refresh_token or expires_at_raw is None:
            raise WithingsAuthError(
                "Cached Withings token file is missing required fields "
                "(access_token, refresh_token, expires_at)."
            )
        try:
            expires_at = float(expires_at_raw)
        except (TypeError, ValueError) as exc:
            raise WithingsAuthError("Cached Withings token has invalid expires_at value.") from exc

        userid_raw = payload.get("userid")
        userid = str(userid_raw) if userid_raw is not None and str(userid_raw).strip() else None
        return cls(
            access_token=access_token,
            refresh_token=refresh_token,
            expires_at=expires_at,
            token_type=str(payload.get("token_type") or "Bearer"),
            scope=str(payload.get("scope") or ""),
            userid=userid,
        )


def scale_withings_measure(value: int | float, unit: int) -> float:
    """Convert a Withings `(value, unit)` pair into a scaled float (`value * 10**unit`)."""
    scaled = Decimal(str(value)) * (Decimal(10) ** int(unit))
    return float(scaled)


def load_token_cache(path: Path) -> WithingsToken | None:
    """Load a cached Withings OAuth token from disk, or return None if absent."""
    if not path.exists():
        return None
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise WithingsAuthError(f"Failed to read Withings token cache at {path}: {exc}") from exc
    if not isinstance(raw, dict):
        raise WithingsAuthError(f"Invalid Withings token cache format at {path}.")
    return WithingsToken.from_dict(raw)


def save_token_cache(path: Path, token: WithingsToken) -> None:
    """Atomically write the Withings OAuth token cache with restrictive (0600) permissions."""
    path.parent.mkdir(parents=True, exist_ok=True)
    serialized = json.dumps(token.to_dict(), indent=2) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix=".withings-token-", suffix=".tmp", dir=path.parent)
    tmp_path = Path(tmp_name)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(serialized)
        os.replace(tmp_path, path)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise


def _require_client_credentials(config: WithingsConfig) -> tuple[str, str]:
    if not config.client_id or not config.client_secret:
        raise WithingsAuthError(
            "Withings credentials are incomplete. Set WITHINGS_CLIENT_ID and "
            f"WITHINGS_CLIENT_SECRET (create an app at {WITHINGS_DEVELOPER_URL})."
        )
    return config.client_id, config.client_secret


def _require_callback_uri(config: WithingsConfig) -> str:
    if not config.callback_uri:
        raise WithingsAuthError(
            "WITHINGS_CALLBACK_URI is required for Withings OAuth authorization."
        )
    return config.callback_uri


def build_authorize_url(
    config: WithingsConfig,
    *,
    state: str | None = None,
    scopes: Sequence[str] = DEFAULT_WITHINGS_SCOPES,
) -> tuple[str, str]:
    """Build the Withings OAuth 2.0 user authorization URL and CSRF `state` token."""
    client_id, _ = _require_client_credentials(config)
    callback_uri = _require_callback_uri(config)
    resolved_state = state or secrets.token_urlsafe(24)
    query = urlencode(
        {
            "response_type": "code",
            "client_id": client_id,
            "redirect_uri": callback_uri,
            "scope": ",".join(scopes),
            "state": resolved_state,
        }
    )
    return f"{WITHINGS_AUTHORIZE_URL}?{query}", resolved_state


def extract_authorization_code(
    code_or_url: str,
    *,
    expected_state: str | None = None,
) -> str:
    """Extract an OAuth authorization code from either a bare code or a pasted redirect URL."""
    cleaned = code_or_url.strip()
    if not cleaned:
        raise WithingsAuthError("Authorization code or redirect URL cannot be empty.")

    if "://" in cleaned or "?" in cleaned:
        parsed = urlparse(cleaned)
        params = parse_qs(parsed.query)
        if "error" in params:
            error_msg = params["error"][0]
            raise WithingsAuthError(f"Withings authorization failed: {error_msg}")
        codes = params.get("code")
        if not codes or not codes[0].strip():
            raise WithingsAuthError("Redirect URL does not contain a 'code' query parameter.")
        if expected_state is not None and "state" in params:
            returned_state = params["state"][0]
            if returned_state != expected_state:
                raise WithingsAuthError(
                    "OAuth state mismatch between authorize URL and redirect URL."
                )
        return codes[0].strip()

    return cleaned


class WithingsClient:
    """Synchronous Withings API client with automatic rotating refresh-token persistence."""

    def __init__(
        self,
        config: WithingsConfig,
        *,
        token: WithingsToken | None = None,
        session: Any | None = None,
        clock: Callable[[], float] = time.time,
        max_retry_attempts: int = DEFAULT_MAX_RETRY_ATTEMPTS,
        retry_base_delay: float = DEFAULT_RETRY_BASE_DELAY_SECONDS,
        sleep_fn: Callable[[float], None] = time.sleep,
        logger: logging.Logger | None = None,
    ) -> None:
        self.config = config
        self._token = token
        self._session = session if session is not None else requests.Session()
        self._owns_session = session is None
        self._clock = clock
        self._max_retry_attempts = max(1, max_retry_attempts)
        self._retry_base_delay = retry_base_delay
        self._sleep_fn = sleep_fn
        self._logger = logger

    def __enter__(self) -> WithingsClient:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    def close(self) -> None:
        """Close the underlying HTTP session if owned by this client."""
        if self._owns_session:
            close_fn = getattr(self._session, "close", None)
            if callable(close_fn):
                close_fn()

    def _post_json(
        self,
        url: str,
        *,
        data: Mapping[str, Any],
        headers: Mapping[str, str] | None = None,
        error_cls: type[WithingsApiError] = WithingsApiError,
    ) -> dict[str, Any]:
        attempts = self._max_retry_attempts
        response: Any | None = None
        for attempt in range(attempts):
            try:
                response = self._session.post(
                    url,
                    data=dict(data),
                    headers=dict(headers) if headers else None,
                    timeout=self.config.timeout,
                )
            except requests.RequestException as exc:
                if attempt + 1 < attempts:
                    delay = self._retry_base_delay * (2**attempt)
                    if self._logger is not None:
                        self._logger.warning(
                            "Network error during Withings POST %s (%s); "
                            "retrying in %.1fs (attempt %d/%d).",
                            url,
                            exc,
                            delay,
                            attempt + 1,
                            attempts,
                        )
                    self._sleep_fn(delay)
                    continue
                raise error_cls(f"Withings HTTP request to {url} failed: {exc}") from exc

            if response.status_code in RETRYABLE_HTTP_STATUS_CODES and attempt + 1 < attempts:
                delay = self._retry_base_delay * (2**attempt)
                if self._logger is not None:
                    self._logger.warning(
                        "Transient Withings API error (HTTP %s) from %s; "
                        "retrying in %.1fs (attempt %d/%d).",
                        response.status_code,
                        url,
                        delay,
                        attempt + 1,
                        attempts,
                    )
                self._sleep_fn(delay)
                continue

            if response.status_code >= 400:
                body_summary = format_http_error_body(response.text)
                raise error_cls(f"Withings HTTP {response.status_code} from {url}: {body_summary}")
            break

        assert response is not None
        try:
            payload = response.json()
        except ValueError as exc:
            raise error_cls(f"Withings returned non-JSON response from {url}.") from exc

        if not isinstance(payload, dict):
            raise error_cls(f"Withings returned unexpected payload type from {url}.")
        return payload

    def _parse_token_response(self, payload: Mapping[str, Any]) -> WithingsToken:
        status = payload.get("status")
        if status != 0:
            error_detail = payload.get("error") or f"status={status}"
            raise WithingsAuthError(f"Withings OAuth token request failed: {error_detail}")

        body = payload.get("body")
        if not isinstance(body, Mapping):
            raise WithingsAuthError("Withings OAuth response is missing 'body'.")

        access_token = str(body.get("access_token") or "").strip()
        refresh_token = str(body.get("refresh_token") or "").strip()
        expires_in_raw = body.get("expires_in")
        if not access_token or not refresh_token or expires_in_raw is None:
            raise WithingsAuthError("Withings OAuth response is missing required token fields.")

        try:
            expires_in = float(expires_in_raw)
        except (TypeError, ValueError) as exc:
            raise WithingsAuthError("Withings OAuth response has invalid expires_in.") from exc

        userid_raw = body.get("userid")
        userid = str(userid_raw) if userid_raw is not None else None
        return WithingsToken(
            access_token=access_token,
            refresh_token=refresh_token,
            expires_at=self._clock() + expires_in,
            token_type=str(body.get("token_type") or "Bearer"),
            scope=str(body.get("scope") or ""),
            userid=userid,
        )

    def exchange_authorization_code(
        self,
        code_or_url: str,
        *,
        expected_state: str | None = None,
    ) -> WithingsToken:
        """Exchange an OAuth authorization code for tokens and persist them to disk."""
        client_id, client_secret = _require_client_credentials(self.config)
        callback_uri = _require_callback_uri(self.config)
        code = extract_authorization_code(code_or_url, expected_state=expected_state)

        payload = self._post_json(
            WITHINGS_OAUTH_TOKEN_URL,
            data={
                "action": "requesttoken",
                "grant_type": "authorization_code",
                "client_id": client_id,
                "client_secret": client_secret,
                "code": code,
                "redirect_uri": callback_uri,
            },
            error_cls=WithingsAuthError,
        )
        token = self._parse_token_response(payload)
        save_token_cache(self.config.token_cache_file, token)
        self._token = token
        return token

    def refresh_access_token(self, refresh_token: str | None = None) -> WithingsToken:
        """Refresh the Withings access token and atomically persist the rotated refresh token."""
        client_id, client_secret = _require_client_credentials(self.config)
        resolved_refresh = refresh_token
        if resolved_refresh is None:
            cached = self._token or load_token_cache(self.config.token_cache_file)
            if cached is None:
                raise WithingsAuthError(
                    f"No cached Withings token found at {self.config.token_cache_file}. "
                    "Run `garmin-explore withings-auth` to authorize."
                )
            resolved_refresh = cached.refresh_token

        payload = self._post_json(
            WITHINGS_OAUTH_TOKEN_URL,
            data={
                "action": "requesttoken",
                "grant_type": "refresh_token",
                "client_id": client_id,
                "client_secret": client_secret,
                "refresh_token": resolved_refresh,
            },
            error_cls=WithingsAuthError,
        )
        token = self._parse_token_response(payload)
        save_token_cache(self.config.token_cache_file, token)
        self._token = token
        return token

    def ensure_access_token(self, *, force_refresh: bool = False) -> str:
        """Return a valid bearer access token, loading from cache and refreshing if needed."""
        if self._token is None:
            self._token = load_token_cache(self.config.token_cache_file)
        if self._token is None:
            raise WithingsAuthError(
                f"No cached Withings token found at {self.config.token_cache_file}. "
                "Run `garmin-explore withings-auth` to authorize."
            )
        if force_refresh or self._token.is_expired(now=self._clock()):
            self.refresh_access_token(self._token.refresh_token)
        return self._token.access_token

    def _call_api(
        self,
        url: str,
        *,
        data: Mapping[str, Any],
        retry_on_invalid_token: bool = True,
    ) -> dict[str, Any]:
        access_token = self.ensure_access_token()
        payload = self._post_json(
            url,
            data=data,
            headers={"Authorization": f"Bearer {access_token}"},
        )
        status = payload.get("status")
        if status == WITHINGS_INVALID_TOKEN_STATUS and retry_on_invalid_token:
            self.ensure_access_token(force_refresh=True)
            return self._call_api(url, data=data, retry_on_invalid_token=False)
        if status != 0:
            error_detail = payload.get("error") or f"status={status}"
            raise WithingsApiError(f"Withings API error from {url}: {error_detail}")

        body = payload.get("body")
        if not isinstance(body, dict):
            raise WithingsApiError(f"Withings API response from {url} is missing 'body'.")
        return body

    def get_body_measurements(
        self,
        start_date: date,
        end_date: date,
        *,
        meastypes: Sequence[int] = BODY_COMP_MEASURE_TYPES,
        category: int = 1,
    ) -> dict[str, Any]:
        """Fetch weight and body composition measure groups across `[start_date, end_date]`."""
        if end_date < start_date:
            raise ValueError("end_date must be greater than or equal to start_date.")

        # Pad by 1 day on each end in UTC so local-timezone weigh-ins near midnight aren't clipped.
        start_epoch = int(
            datetime.combine(
                start_date - timedelta(days=1),
                datetime.min.time(),
                tzinfo=UTC,
            ).timestamp()
        )
        end_epoch = int(
            datetime.combine(
                end_date + timedelta(days=2),
                datetime.min.time(),
                tzinfo=UTC,
            ).timestamp()
        )

        meastypes_csv = ",".join(str(int(m)) for m in meastypes)
        all_groups: list[dict[str, Any]] = []
        tz_name: str | None = None
        offset: int | None = None

        while True:
            params: dict[str, Any] = {
                "action": "getmeas",
                "meastypes": meastypes_csv,
                "category": category,
                "startdate": start_epoch,
                "enddate": end_epoch,
            }
            if offset is not None:
                params["offset"] = offset

            body = self._call_api(WITHINGS_MEASURE_URL, data=params)
            if tz_name is None and isinstance(body.get("timezone"), str):
                tz_name = body["timezone"]

            groups = body.get("measuregrps") or []
            if isinstance(groups, list):
                all_groups.extend(item for item in groups if isinstance(item, dict))

            more = bool(body.get("more"))
            next_offset = body.get("offset")
            if not more or next_offset is None or next_offset == offset:
                break
            offset = int(next_offset)

        return {
            "timezone": tz_name or "UTC",
            "measuregrps": all_groups,
        }

    def get_daily_activity(
        self,
        start_date: date,
        end_date: date,
    ) -> list[dict[str, Any]]:
        """Fetch daily activity records (including steps) across `[start_date, end_date]`."""
        if end_date < start_date:
            raise ValueError("end_date must be greater than or equal to start_date.")

        all_activities: list[dict[str, Any]] = []
        offset: int | None = None

        while True:
            params: dict[str, Any] = {
                "action": "getactivity",
                "startdateymd": start_date.isoformat(),
                "enddateymd": end_date.isoformat(),
            }
            if offset is not None:
                params["offset"] = offset

            body = self._call_api(WITHINGS_ACTIVITY_URL, data=params)
            activities = body.get("activities") or []
            if isinstance(activities, list):
                all_activities.extend(item for item in activities if isinstance(item, dict))

            more = bool(body.get("more"))
            next_offset = body.get("offset")
            if not more or next_offset is None or next_offset == offset:
                break
            offset = int(next_offset)

        return all_activities
