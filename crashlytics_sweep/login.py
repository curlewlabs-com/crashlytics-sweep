"""Refresh the user credential created by firebase login."""

from __future__ import annotations

import json
import os
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import override

import google.auth.exceptions
import google.auth.transport
from google.oauth2.credentials import Credentials

from .response import SweepError, as_object, decode, is_object
from .transport import Transport, request, retry_request

TOKEN_ENDPOINT = "https://oauth2.googleapis.com/token"
# google-auth 2.63.7 exports the HTTP statuses in google.auth.transport,
# but defines the OAuth codes inside google.oauth2._client._can_retry.
_TRANSIENT_OAUTH_ERRORS = {
    "internal_failure",
    "server_error",
    "temporarily_unavailable",
}

# The refresh grant is bound to the Firebase CLI's published installed-app
# client. Its public client identifier and client secret are in
# https://github.com/firebase/firebase-tools/blob/master/src/api.ts.
FIREBASE_CLI_CLIENT_ID = (
    "563584335869-fgrhgmd47bqnekij5i8b5pr03ho849e6.apps.googleusercontent.com"
)
FIREBASE_CLI_CLIENT_SECRET = "j9iVZfS8kkCEFUPaAeJV0sAi"


def read_refresh_token(path: Path) -> str:
    try:
        raw = path.read_bytes()
    except OSError:
        raise SweepError(
            "Cannot read the Firebase CLI login. Run firebase login."
        ) from None
    store = as_object(decode(raw, "Firebase CLI login"), "Firebase CLI login")
    tokens = store.get("tokens")
    token = tokens.get("refresh_token") if is_object(tokens) else None
    if not isinstance(token, str) or not token.strip():
        raise SweepError(
            "Missing Firebase CLI refresh token. Run firebase login --reauth."
        )
    return token


class _Response(google.auth.transport.Response):
    def __init__(self, status: int, body: bytes) -> None:
        self._status = status
        self._body = body

    @property
    @override
    def status(self) -> int:
        return self._status

    @property
    @override
    def headers(self) -> Mapping[str, str]:
        return {}

    @property
    @override
    def data(self) -> bytes:
        return self._body


def _oauth_error_fields(body: bytes) -> tuple[str, str]:
    try:
        payload: object = json.loads(body)
    except ValueError, RecursionError:
        return "", ""
    if not is_object(payload):
        return "", ""
    code = payload.get("error")
    description = payload.get("error_description")
    return (
        code if isinstance(code, str) else "",
        description if isinstance(description, str) else "",
    )


def _retry_oauth_response(status: int, body: bytes) -> bool:
    return status in google.auth.transport.DEFAULT_RETRYABLE_STATUS_CODES or (
        status != 200
        and any(field in _TRANSIENT_OAUTH_ERRORS for field in _oauth_error_fields(body))
    )


class _Request(google.auth.transport.Request):
    """Reuse the fixed-host HTTP transport for the Google Auth exchange."""

    def __init__(self, transport: Transport, sleep: Callable[[float], None]) -> None:
        self._transport = transport
        self._sleep = sleep

    @override
    def __call__(
        self,
        url: str,
        method: str = "GET",
        body: bytes | None = None,
        headers: Mapping[str, str] | None = None,
        timeout: float | None = None,
        **kwargs: object,
    ) -> _Response:
        # Expose only a successful exchange to Google Auth, which would
        # otherwise retry an OAuth error and restart the transport budget.
        status, payload = retry_request(
            lambda: self._transport(method, url, body, dict(headers or {})),
            "Firebase login exchange",
            self._sleep,
            retry_response=_retry_oauth_response,
        )
        if status != 200:
            code, _ = _oauth_error_fields(payload)
            if code == "invalid_grant":
                raise SweepError(
                    "Firebase login rejected. Run firebase login --reauth."
                )
            # OAuth failure messages may echo the refresh grant.
            raise SweepError(f"Firebase login exchange: HTTP {status}")
        return _Response(status, payload)


class FirebaseLogin:
    def __init__(
        self,
        refresh_token: str,
        transport: Transport = request,
        *,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._request = _Request(transport, sleep)
        # google-auth's py.typed distribution leaves these calls unannotated.
        self._credentials = Credentials(  # type: ignore[no-untyped-call]  # pyright: ignore[reportUnknownMemberType]
            refresh_token=refresh_token,
            token=None,
            token_uri=TOKEN_ENDPOINT,
            client_id=FIREBASE_CLI_CLIENT_ID,
            client_secret=FIREBASE_CLI_CLIENT_SECRET,
        )

    @classmethod
    def from_cli(cls) -> FirebaseLogin:
        config = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
        return cls(read_refresh_token(config / "configstore" / "firebase-tools.json"))

    def token(self) -> str:
        if not self._credentials.valid:
            self._refresh()
        token = self._credentials.token  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
        if not isinstance(token, str) or not token:
            raise SweepError("Firebase login exchange returned no access token")
        return token

    def _refresh(self) -> None:
        try:
            self._credentials.refresh(self._request)  # type: ignore[no-untyped-call]  # pyright: ignore[reportUnknownMemberType]
        except (
            google.auth.exceptions.GoogleAuthError,
            TypeError,
            ValueError,
            OverflowError,
        ) as exc:
            # The library can also raise on malformed upstream responses.
            raise SweepError(
                f"Firebase login exchange failed ({type(exc).__name__})"
            ) from None
