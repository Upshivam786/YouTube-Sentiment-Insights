"""Tests for the per-user analysis rate limit."""

import pytest
from fastapi.testclient import TestClient

import api.main as api_main
from api.analytics import TTLCache
from api.rate_limit import SlidingWindowRateLimiter
from api.youtube_client import CommentFetchResult, YouTubeComment


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


def test_allows_up_to_limit_then_reports_retry_after():
    clock = Clock()
    limiter = SlidingWindowRateLimiter(limit=3, window_seconds=60, clock=clock)
    assert [limiter.acquire("a") for _ in range(3)] == [0, 0, 0]
    clock.now = 10
    assert limiter.acquire("a") == 50


def test_window_slides():
    clock = Clock()
    limiter = SlidingWindowRateLimiter(limit=2, window_seconds=60, clock=clock)
    limiter.acquire("a")
    clock.now = 30
    limiter.acquire("a")
    clock.now = 60
    assert limiter.acquire("a") == 0  # the first event has left the window
    assert limiter.acquire("a") > 0


def test_keys_are_independent():
    limiter = SlidingWindowRateLimiter(limit=1, window_seconds=60, clock=Clock())
    assert limiter.acquire("a") == 0
    assert limiter.acquire("b") == 0
    assert limiter.acquire("a") > 0


def test_rejected_attempts_are_not_counted():
    clock = Clock()
    limiter = SlidingWindowRateLimiter(limit=1, window_seconds=60, clock=clock)
    limiter.acquire("a")
    for _ in range(5):
        limiter.acquire("a")
    clock.now = 60
    assert limiter.acquire("a") == 0


@pytest.mark.parametrize("limit", [0, -1])
def test_non_positive_limit_disables(limit):
    limiter = SlidingWindowRateLimiter(limit=limit, window_seconds=60)
    assert all(limiter.acquire("a") == 0 for _ in range(100))


def test_stale_keys_are_pruned_when_full():
    clock = Clock()
    limiter = SlidingWindowRateLimiter(limit=1, window_seconds=60, clock=clock, max_keys=2)
    limiter.acquire("a")
    limiter.acquire("b")
    clock.now = 100
    limiter.acquire("c")
    assert set(limiter._events) == {"c"}


# --- /analyze-video integration ----------------------------------------------

class FakeYouTube:
    def __init__(self):
        self.calls = 0

    async def fetch_comments(self, video_id, order="relevance"):
        self.calls += 1
        return CommentFetchResult(status="ok", comments=[
            YouTubeComment("c1", "great", 1, 0, "2026-12-01T00:00:00Z")])


class StubModel:
    def predict(self, data):
        return [1] * len(data)


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(api_main, "model", StubModel())
    monkeypatch.setattr(api_main, "model_version", "test-version")
    monkeypatch.setattr(api_main, "analysis_cache", TTLCache(ttl_seconds=300))
    monkeypatch.setattr(api_main, "analysis_rate_limiter",
                        SlidingWindowRateLimiter(limit=2, window_seconds=3600))
    youtube = FakeYouTube()
    api_main.app.dependency_overrides[api_main.get_youtube_client] = lambda: youtube
    yield TestClient(api_main.app), youtube
    api_main.app.dependency_overrides.pop(api_main.get_youtube_client, None)


def test_cache_misses_beyond_limit_get_429(client):
    http, youtube = client
    for video in ("aaaaaaaaaaa", "bbbbbbbbbbb"):
        assert http.post("/analyze-video", json={"video_id": video}).status_code == 200
    response = http.post("/analyze-video", json={"video_id": "ccccccccccc"})
    assert response.status_code == 429
    assert response.json()["detail"]["error"] == "rate_limited"
    assert int(response.headers["retry-after"]) > 0
    assert youtube.calls == 2  # no YouTube call for the rejected request


def test_cache_hits_do_not_count(client):
    http, youtube = client
    for _ in range(5):
        response = http.post("/analyze-video", json={"video_id": "aaaaaaaaaaa"})
        assert response.status_code == 200
    assert youtube.calls == 1
    assert http.post("/analyze-video", json={"video_id": "bbbbbbbbbbb"}).status_code == 200
