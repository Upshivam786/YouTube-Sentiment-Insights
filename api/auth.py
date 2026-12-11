"""Google ID token authentication with an email allowlist.

Configuration (environment / ConfigMap)
---------------------------------------
``AUTH_MODE``
    ``google`` (default) requires a valid Google ID token on protected
    endpoints. ``disabled`` turns authentication off; use it only for local
    development on ``localhost``.
``AUTH_AUDIENCES``
    Comma-separated accepted token audiences: the OAuth client ID used by the
    Chrome extension, plus any service audience (for example the one CI uses
    for post-deployment tests).
``AUTH_ALLOWED_EMAILS``
    Comma-separated Google account emails allowed to call the API. Compared
    case-insensitively. Keep real addresses out of source control.

With ``AUTH_MODE=google`` the API refuses to start unless both lists are set,
so a missing ConfigMap entry fails closed instead of exposing the API.

Security notes
--------------
* Tokens are verified with the official ``google-auth`` library: signature,
  expiry, issuer and audience. ``email_verified`` must be true.
* Raw tokens and emails are never logged or returned in error messages.
* Successful verifications are cached by token hash until shortly before the
  token expires, so Google's signing certificates are not fetched on every
  request.
"""

from __future__ import annotations

import hashlib
import logging
import os
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable, Literal, Mapping

from fastapi import HTTPException, Request

logger = logging.getLogger(__name__)

AUTH_MODES = ("google", "disabled")
TOKEN_CLOCK_SKEW_SECONDS = 10
VERIFIED_TOKEN_CACHE_MAX_SECONDS = 300
VERIFIED_TOKEN_CACHE_MAX_ENTRIES = 1024
LOCAL_USER_EMAIL = "local-development"

UNAUTHENTICATED = {
    "error": "unauthenticated",
    "message": "Sign in with an allowed Google account to use this API.",
}
FORBIDDEN = {
    "error": "forbidden",
    "message": "This Google account is not allowed to use this API.",
}
NOT_CONFIGURED = "Authentication is not configured."


@dataclass(frozen=True)
class AuthSettings:
    mode: Literal["google", "disabled"]
    audiences: tuple[str, ...] = ()
    allowed_emails: frozenset[str] = frozenset()


@dataclass(frozen=True)
class AuthenticatedUser:
    email: str


def _split(value: str | None) -> list[str]:
    return [item.strip() for item in (value or "").split(",") if item.strip()]


def load_auth_settings(env: Mapping[str, str] | None = None) -> AuthSettings:
    """Read auth settings from the environment; raise if they are unsafe."""
    env = os.environ if env is None else env
    mode = (env.get("AUTH_MODE") or "google").strip().lower()
    if mode not in AUTH_MODES:
        raise ValueError(f"AUTH_MODE must be one of {AUTH_MODES}.")
    if mode == "disabled":
        return AuthSettings(mode="disabled")

    audiences = tuple(dict.fromkeys(_split(env.get("AUTH_AUDIENCES"))))
    emails = frozenset(email.lower() for email in _split(env.get("AUTH_ALLOWED_EMAILS")))
    if not audiences:
        raise ValueError("AUTH_AUDIENCES must list at least one token audience.")
    if not emails:
        raise ValueError("AUTH_ALLOWED_EMAILS must list at least one email.")
    if any("*" in email or "@" not in email for email in emails):
        raise ValueError("AUTH_ALLOWED_EMAILS must list complete email addresses.")
    return AuthSettings(mode="google", audiences=audiences, allowed_emails=emails)


def google_verify(token: str, audiences: tuple[str, ...]) -> dict[str, Any]:
    """Verify a Google-signed ID token and return its claims."""
    from google.auth.transport import requests as google_requests
    from google.oauth2 import id_token

    return id_token.verify_oauth2_token(
        token,
        google_requests.Request(),
        audience=list(audiences),
        clock_skew_in_seconds=TOKEN_CLOCK_SKEW_SECONDS,
    )


class TokenVerifier:
    """Verifies bearer tokens and applies the email allowlist."""

    def __init__(
        self,
        settings: AuthSettings,
        verify: Callable[[str, tuple[str, ...]], dict[str, Any]] = google_verify,
        clock: Callable[[], float] = time.time,
    ):
        self.settings = settings
        self._verify = verify
        self._clock = clock
        self._cache: dict[str, tuple[float, str]] = {}
        self._lock = threading.Lock()

    def authenticate(self, authorization: str | None) -> AuthenticatedUser:
        if self.settings.mode == "disabled":
            return AuthenticatedUser(email=LOCAL_USER_EMAIL)

        token = _bearer_token(authorization)
        if token is None:
            raise _unauthenticated()

        key = hashlib.sha256(token.encode()).hexdigest()
        email = self._cached_email(key)
        if email is None:
            email, expiry = self._verify_claims(token)
            self._remember(key, email, token_expiry=expiry)

        if email not in self.settings.allowed_emails:
            logger.warning("Rejected a verified Google account that is not on the allowlist")
            raise HTTPException(status_code=403, detail=FORBIDDEN)
        return AuthenticatedUser(email=email)

    def _verify_claims(self, token: str) -> tuple[str, float]:
        try:
            claims = self._verify(token, self.settings.audiences)
        except Exception as exc:  # invalid signature, expired, wrong audience, ...
            logger.info("Rejected an invalid ID token: %s", type(exc).__name__)
            raise _unauthenticated() from None

        email = claims.get("email")
        if not isinstance(email, str) or claims.get("email_verified") is not True:
            raise _unauthenticated()
        return email.strip().lower(), float(claims.get("exp") or 0)

    def _cached_email(self, key: str) -> str | None:
        with self._lock:
            entry = self._cache.get(key)
            if entry is None:
                return None
            expires_at, email = entry
            if self._clock() >= expires_at:
                del self._cache[key]
                return None
            return email

    def _remember(self, key: str, email: str, token_expiry: float) -> None:
        now = self._clock()
        expires_at = min(token_expiry - TOKEN_CLOCK_SKEW_SECONDS,
                         now + VERIFIED_TOKEN_CACHE_MAX_SECONDS)
        if expires_at <= now:
            return
        with self._lock:
            if len(self._cache) >= VERIFIED_TOKEN_CACHE_MAX_ENTRIES:
                self._cache = {k: v for k, v in self._cache.items() if v[0] > now}
                if len(self._cache) >= VERIFIED_TOKEN_CACHE_MAX_ENTRIES:
                    self._cache.clear()
            self._cache[key] = (expires_at, email)


def _bearer_token(authorization: str | None) -> str | None:
    if not authorization:
        return None
    scheme, _, token = authorization.partition(" ")
    token = token.strip()
    if scheme.lower() != "bearer" or not token or " " in token:
        return None
    return token


def _unauthenticated() -> HTTPException:
    return HTTPException(
        status_code=401,
        detail=UNAUTHENTICATED,
        headers={"WWW-Authenticate": "Bearer"},
    )


# Set by the application lifespan. ``None`` means startup did not configure
# authentication, and protected endpoints then fail closed with 503.
verifier: TokenVerifier | None = None


def require_user(request: Request) -> AuthenticatedUser:
    """FastAPI dependency for endpoints that need an authenticated user.

    A plain ``def``, so FastAPI runs it in a worker thread: the first
    verification of a token may fetch Google's signing certificates.
    """
    if verifier is None:
        raise HTTPException(status_code=503, detail=NOT_CONFIGURED)
    return verifier.authenticate(request.headers.get("Authorization"))
