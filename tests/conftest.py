"""Shared fixtures.

Most API tests exercise endpoint behaviour, not authentication, so every test
runs as a fixed signed-in user by default. Tests of the auth layer itself use
the ``real_auth`` fixture to remove that override.
"""

import pytest

import api.main as api_main
from api.auth import AuthenticatedUser, require_user
from api.rate_limit import SlidingWindowRateLimiter

TEST_USER = AuthenticatedUser(email="tester@example.com")


@pytest.fixture(autouse=True)
def signed_in_user():
    api_main.app.dependency_overrides[require_user] = lambda: TEST_USER
    yield TEST_USER
    api_main.app.dependency_overrides.pop(require_user, None)


@pytest.fixture(autouse=True)
def fresh_rate_limiter(monkeypatch):
    limiter = SlidingWindowRateLimiter(limit=30, window_seconds=3600)
    monkeypatch.setattr(api_main, "analysis_rate_limiter", limiter)
    return limiter


@pytest.fixture
def real_auth():
    """Run the real ``require_user`` dependency instead of the test user."""
    api_main.app.dependency_overrides.pop(require_user, None)
