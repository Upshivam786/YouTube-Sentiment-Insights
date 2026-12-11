"""Tests for Google ID token authentication and the email allowlist.

Token verification is replaced by a fake, so no network access is needed.
"""

import numpy as np
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

import api.auth as auth
import api.main as api_main
from api.auth import AuthSettings, TokenVerifier, load_auth_settings

AUDIENCE = "test-client.apps.googleusercontent.com"
ALLOWED = "allowed@example.com"


class FakeVerify:
    """Maps tokens to claims; unknown tokens raise like google-auth does."""

    def __init__(self, tokens):
        self.tokens = tokens
        self.calls = []

    def __call__(self, token, audiences):
        self.calls.append((token, audiences))
        if token not in self.tokens:
            raise ValueError("Token used too late")
        return self.tokens[token]


def claims(email=ALLOWED, verified=True, exp=10_000):
    return {"email": email, "email_verified": verified, "exp": exp}


def google_settings(emails=(ALLOWED,)):
    return AuthSettings(mode="google", audiences=(AUDIENCE,),
                        allowed_emails=frozenset(emails))


# --- settings ---------------------------------------------------------------

def test_settings_default_to_google_mode_and_fail_closed():
    with pytest.raises(ValueError, match="AUTH_AUDIENCES"):
        load_auth_settings({})


def test_settings_require_allowed_emails():
    with pytest.raises(ValueError, match="AUTH_ALLOWED_EMAILS"):
        load_auth_settings({"AUTH_AUDIENCES": AUDIENCE})


@pytest.mark.parametrize("emails", ["*", "*@example.com", "not-an-email"])
def test_settings_reject_wildcards_and_partial_emails(emails):
    with pytest.raises(ValueError):
        load_auth_settings({"AUTH_AUDIENCES": AUDIENCE, "AUTH_ALLOWED_EMAILS": emails})


def test_settings_reject_unknown_mode():
    with pytest.raises(ValueError, match="AUTH_MODE"):
        load_auth_settings({"AUTH_MODE": "off"})


def test_settings_parse_and_normalise_lists():
    settings = load_auth_settings({
        "AUTH_AUDIENCES": f" {AUDIENCE} , ci-audience ,{AUDIENCE}",
        "AUTH_ALLOWED_EMAILS": " Allowed@Example.com , second@example.com ,",
    })
    assert settings.mode == "google"
    assert settings.audiences == (AUDIENCE, "ci-audience")
    assert settings.allowed_emails == {"allowed@example.com", "second@example.com"}


def test_settings_disabled_mode_needs_nothing_else():
    assert load_auth_settings({"AUTH_MODE": "Disabled"}).mode == "disabled"


# --- TokenVerifier ------------------------------------------------------------

def verifier_with(tokens, emails=(ALLOWED,), clock=lambda: 1_000.0):
    fake = FakeVerify(tokens)
    return TokenVerifier(google_settings(emails), verify=fake, clock=clock), fake


@pytest.mark.parametrize("header", [
    None, "", "Bearer", "Bearer ", "Basic abc", "bearer a b", "Token abc",
])
def test_missing_or_malformed_header_is_401(header):
    verifier, fake = verifier_with({})
    with pytest.raises(HTTPException) as exc:
        verifier.authenticate(header)
    assert exc.value.status_code == 401
    assert exc.value.headers == {"WWW-Authenticate": "Bearer"}
    assert fake.calls == []


def test_invalid_token_is_401_and_message_is_generic():
    verifier, fake = verifier_with({})
    with pytest.raises(HTTPException) as exc:
        verifier.authenticate("Bearer forged-token")
    assert exc.value.status_code == 401
    assert "forged-token" not in str(exc.value.detail)
    assert fake.calls == [("forged-token", (AUDIENCE,))]


def test_unverified_email_is_401():
    verifier, _ = verifier_with({"t": claims(verified=False)})
    with pytest.raises(HTTPException) as exc:
        verifier.authenticate("Bearer t")
    assert exc.value.status_code == 401


def test_token_without_email_is_401():
    verifier, _ = verifier_with({"t": {"email_verified": True, "exp": 10_000}})
    with pytest.raises(HTTPException) as exc:
        verifier.authenticate("Bearer t")
    assert exc.value.status_code == 401


def test_email_not_on_allowlist_is_403():
    verifier, _ = verifier_with({"t": claims(email="stranger@example.com")})
    with pytest.raises(HTTPException) as exc:
        verifier.authenticate("Bearer t")
    assert exc.value.status_code == 403
    assert "stranger" not in str(exc.value.detail)


def test_allowed_email_is_accepted_case_insensitively():
    verifier, _ = verifier_with({"t": claims(email="Allowed@Example.COM")})
    assert verifier.authenticate("bearer t").email == ALLOWED


def test_verified_tokens_are_cached_until_shortly_before_expiry():
    now = [1_000.0]
    verifier, fake = verifier_with({"t": claims(exp=1_100)}, clock=lambda: now[0])
    verifier.authenticate("Bearer t")
    verifier.authenticate("Bearer t")
    assert len(fake.calls) == 1
    now[0] = 1_095  # past exp minus clock skew: verify again
    verifier.authenticate("Bearer t")
    assert len(fake.calls) == 2


def test_cache_still_applies_the_current_allowlist():
    verifier, _ = verifier_with({"t": claims(email="stranger@example.com")})
    for _ in range(2):
        with pytest.raises(HTTPException) as exc:
            verifier.authenticate("Bearer t")
        assert exc.value.status_code == 403


def test_disabled_mode_returns_local_user_without_a_token():
    verifier = TokenVerifier(AuthSettings(mode="disabled"), verify=FakeVerify({}))
    assert verifier.authenticate(None).email == auth.LOCAL_USER_EMAIL


# --- endpoints ----------------------------------------------------------------

class StubModel:
    def predict(self, data):
        return np.array([1] * len(data))


@pytest.fixture
def client(real_auth, monkeypatch):
    monkeypatch.setattr(api_main, "model", StubModel())
    monkeypatch.setattr(api_main, "model_version", "test-version")
    verifier, _ = verifier_with({
        "good": claims(),
        "stranger": claims(email="stranger@example.com"),
    })
    monkeypatch.setattr(auth, "verifier", verifier)
    return TestClient(api_main.app)


def test_health_is_open(client):
    assert client.get("/health").status_code == 200


@pytest.mark.parametrize("method, path, body", [
    ("get", "/model-info", None),
    ("post", "/predict", {"text": "great video"}),
    ("post", "/analyze-video", {"video_id": "dQw4w9WgXcQ"}),
])
def test_protected_endpoints_require_a_token(client, method, path, body):
    response = client.request(method.upper(), path, json=body)
    assert response.status_code == 401
    assert response.json()["detail"]["error"] == "unauthenticated"
    assert response.headers["www-authenticate"] == "Bearer"


def test_auth_is_checked_before_request_validation(client):
    response = client.post("/analyze-video", json={"video_id": "bad"})
    assert response.status_code == 401


def test_not_allowlisted_account_gets_403(client):
    response = client.post("/predict", json={"text": "great video"},
                           headers={"Authorization": "Bearer stranger"})
    assert response.status_code == 403
    assert response.json()["detail"]["error"] == "forbidden"


def test_allowed_account_can_call_protected_endpoints(client):
    headers = {"Authorization": "Bearer good"}
    assert client.get("/model-info", headers=headers).status_code == 200
    response = client.post("/predict", json={"text": "great video"}, headers=headers)
    assert response.status_code == 200
    assert response.json()["sentiment"] == "Positive"
    invalid = client.post("/analyze-video", json={"video_id": "bad"}, headers=headers)
    assert invalid.status_code == 422


def test_protected_endpoints_fail_closed_when_auth_not_configured(real_auth, monkeypatch):
    monkeypatch.setattr(api_main, "model", StubModel())
    monkeypatch.setattr(auth, "verifier", None)
    response = TestClient(api_main.app).post("/predict", json={"text": "hi"})
    assert response.status_code == 503
