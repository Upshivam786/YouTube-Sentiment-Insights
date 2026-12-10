"""Tests for batch analytics, the TTL cache and the /analyze-video endpoint.

The MLflow model and YouTube client are replaced with stubs; the application
lifespan is not run, so no MLflow, GCP, Kubernetes or network access is used.
"""

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

import api.main as api_main
from api.analytics import TTLCache, analyze_comments, score_comments
from api.youtube_client import (
    CommentFetchResult,
    YouTubeAPIError,
    YouTubeClient,
    YouTubeComment,
)
from src.features.text_preprocessing import preprocess_comment

VIDEO_ID = "abcdefghijk"
FAKE_KEY = "fake-test-key-123"


def comment(n, text, likes=0, replies=0, published="2026-03-01T10:00:00Z"):
    return YouTubeComment(
        comment_id=f"c{n}", text=text, like_count=likes,
        reply_count=replies, published_at=published,
    )


class KeywordModel:
    """Batch stub: 'great' -> 1, 'awful' -> -1, else 0. Records each batch."""

    def __init__(self):
        self.batches = []

    def predict(self, data):
        assert isinstance(data, pd.DataFrame)
        assert list(data.columns) == ["clean_comment"]
        self.batches.append(data["clean_comment"].tolist())
        return np.array([
            1 if "great" in t else -1 if "awful" in t else 0
            for t in data["clean_comment"]
        ])


class FakeYouTube:
    """Stands in for YouTubeClient in the endpoint tests."""

    def __init__(self, result=None, error=None):
        self.result = result
        self.error = error
        self.calls = []

    async def fetch_comments(self, video_id, order="relevance"):
        self.calls.append((video_id, order))
        if self.error:
            raise self.error
        return self.result


COMMENTS = [
    comment(1, "This is a GREAT video", likes=50, replies=3,
            published="2026-03-01T10:00:00Z"),
    comment(2, "awful audio", likes=5, published="2026-03-01T12:00:00Z"),
    comment(3, "It was okay I guess", likes=10, replies=1,
            published="2026-03-02T09:00:00Z"),
    comment(4, "great editing!!", likes=0, published="2026-03-02T11:00:00Z"),
    comment(5, "😍🔥", likes=100, published="2026-03-03T08:00:00Z"),
]


# --- analytics -------------------------------------------------------------

def test_score_comments_batches_once_and_marks_unscored():
    model = KeywordModel()

    labels = score_comments(COMMENTS, model)

    assert labels == ["Positive", "Negative", "Neutral", "Positive", "unscored"]
    # One batch call, containing only scoreable, preprocessed texts.
    assert len(model.batches) == 1
    assert model.batches[0] == [preprocess_comment(c.text) for c in COMMENTS[:4]]
    assert "" not in model.batches[0]


def test_score_comments_skips_model_when_nothing_scoreable():
    model = KeywordModel()

    labels = score_comments([comment(1, "the a an"), comment(2, "😍")], model)

    assert labels == ["unscored", "unscored"]
    assert model.batches == []


def test_analyze_comments_aggregates():
    result = analyze_comments(COMMENTS, KeywordModel())

    assert result["total_comments"] == 5
    s = result["sentiment"]
    assert s["counts"] == {"Positive": 2, "Negative": 1, "Neutral": 1}
    assert s["percentages"] == {"Positive": 50.0, "Negative": 25.0, "Neutral": 25.0}
    assert s["scored_comments"] == 4
    assert s["unscored_comments"] == 1
    assert s["net_score"] == 25.0

    trends = result["trends"]
    assert trends["granularity"] == "day"
    assert [p["period"] for p in trends["points"]] == ["2026-03-01", "2026-03-02"]
    assert trends["points"][0]["counts"] == {"Positive": 1, "Negative": 1, "Neutral": 0}
    assert trends["points"][0]["net_score"] == 0.0
    assert trends["points"][1]["net_score"] == 50.0

    top = result["top_comments"]
    assert [t["comment_id"] for t in top] == ["c5", "c1", "c3", "c2", "c4"]
    assert top[0]["sentiment"] == "unscored"
    assert top[0]["text"] == "😍🔥"  # original text, not preprocessed

    assert result["engagement"] == {
        "total_likes": 165,
        "total_replies": 4,
        "avg_likes_per_comment": 33.0,
        "avg_replies_per_comment": 0.8,
        "comments_with_replies": 2,
    }


def test_trends_use_monthly_buckets_for_long_spans():
    comments = [
        comment(1, "great", published="2025-01-15T00:00:00Z"),
        comment(2, "awful", published="2025-06-15T00:00:00Z"),
    ]

    trends = analyze_comments(comments, KeywordModel())["trends"]

    assert trends["granularity"] == "month"
    assert [p["period"] for p in trends["points"]] == ["2025-01", "2025-06"]


def test_analyze_empty_comment_list():
    result = analyze_comments([], KeywordModel())

    assert result["sentiment"]["scored_comments"] == 0
    assert result["sentiment"]["net_score"] == 0.0
    assert result["trends"]["points"] == []
    assert result["engagement"]["avg_likes_per_comment"] == 0.0


# --- TTL cache -------------------------------------------------------------

class FakeClock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def test_ttl_cache_expires_entries():
    clock = FakeClock()
    cache = TTLCache(ttl_seconds=60, clock=clock)

    cache.set(("vid", "time"), "value")
    clock.now += 59
    assert cache.get(("vid", "time")) == "value"
    clock.now += 1
    assert cache.get(("vid", "time")) is None
    assert len(cache) == 0


def test_ttl_cache_evicts_least_recently_used():
    cache = TTLCache(ttl_seconds=60, max_entries=2, clock=FakeClock())

    cache.set("a", 1)
    cache.set("b", 2)
    cache.get("a")
    cache.set("c", 3)

    assert cache.get("b") is None
    assert cache.get("a") == 1
    assert cache.get("c") == 3


def test_ttl_cache_disabled_with_zero_ttl():
    cache = TTLCache(ttl_seconds=0)
    cache.set("a", 1)
    assert cache.get("a") is None


# --- /analyze-video endpoint -------------------------------------------------

@pytest.fixture
def model(monkeypatch):
    stub = KeywordModel()
    monkeypatch.setattr(api_main, "model", stub)
    monkeypatch.setattr(api_main, "model_version", "test-version")
    return stub


@pytest.fixture(autouse=True)
def fresh_cache(monkeypatch):
    monkeypatch.setattr(api_main, "analysis_cache", TTLCache(ttl_seconds=300))


@pytest.fixture
def youtube():
    fake = FakeYouTube(result=CommentFetchResult(
        status="ok", comments=list(COMMENTS), pages_fetched=1))
    api_main.app.dependency_overrides[api_main.get_youtube_client] = lambda: fake
    yield fake
    api_main.app.dependency_overrides.clear()


@pytest.fixture
def client():
    return TestClient(api_main.app)


def test_analyze_video_success(client, model, youtube):
    response = client.post("/analyze-video", json={"video_id": VIDEO_ID})

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["video_id"] == VIDEO_ID
    assert body["order"] == "relevance"
    assert body["cached"] is False
    assert body["model_name"] == "youtube-sentiment-linear-svm"
    assert body["model_version"] == "test-version"
    assert body["comment_cap"] == 1000
    assert body["total_comments"] == 5
    assert body["sentiment"]["counts"] == {"Positive": 2, "Negative": 1, "Neutral": 1}
    assert body["sentiment"]["unscored_comments"] == 1
    assert body["sentiment"]["net_score"] == 25.0
    assert body["top_comments"][0]["sentiment"] == "unscored"
    assert body["engagement"]["total_likes"] == 165
    assert youtube.calls == [(VIDEO_ID, "relevance")]
    assert len(model.batches) == 1


def test_analyze_video_passes_order(client, model, youtube):
    response = client.post("/analyze-video", json={"video_id": VIDEO_ID, "order": "time"})

    assert response.status_code == 200
    assert response.json()["order"] == "time"
    assert youtube.calls == [(VIDEO_ID, "time")]


@pytest.mark.parametrize("video_id", [
    "short", "abcdefghijkl", "abc defghij", "abc$efghijk", "", "../etc/pass",
])
def test_invalid_video_id_returns_422(client, model, youtube, video_id):
    response = client.post("/analyze-video", json={"video_id": video_id})

    assert response.status_code == 422
    assert youtube.calls == []


def test_invalid_order_returns_422(client, model, youtube):
    response = client.post(
        "/analyze-video", json={"video_id": VIDEO_ID, "order": "rating"})

    assert response.status_code == 422
    assert youtube.calls == []


def test_comments_disabled_returns_clean_status(client, model, youtube):
    youtube.result = CommentFetchResult(status="comments_disabled")

    response = client.post("/analyze-video", json={"video_id": VIDEO_ID})

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "comments_disabled"
    assert body["total_comments"] == 0
    assert body["sentiment"] is None
    assert model.batches == []


def test_cache_hit_skips_fetch_and_inference(client, model, youtube):
    first = client.post("/analyze-video", json={"video_id": VIDEO_ID})
    second = client.post("/analyze-video", json={"video_id": VIDEO_ID})

    assert first.json()["cached"] is False
    assert second.json()["cached"] is True
    assert {**second.json(), "cached": False} == first.json()
    assert len(youtube.calls) == 1
    assert len(model.batches) == 1


def test_cache_is_keyed_by_order(client, model, youtube):
    client.post("/analyze-video", json={"video_id": VIDEO_ID, "order": "relevance"})
    client.post("/analyze-video", json={"video_id": VIDEO_ID, "order": "time"})

    assert youtube.calls == [(VIDEO_ID, "relevance"), (VIDEO_ID, "time")]


def test_errors_are_not_cached(client, model, youtube):
    youtube.error = YouTubeAPIError(503, "youtube_quota_exceeded", "quota")
    assert client.post("/analyze-video", json={"video_id": VIDEO_ID}).status_code == 503

    youtube.error = None
    response = client.post("/analyze-video", json={"video_id": VIDEO_ID})

    assert response.status_code == 200
    assert response.json()["cached"] is False
    assert len(youtube.calls) == 2


@pytest.mark.parametrize("status, code", [
    (404, "video_not_found"),
    (503, "youtube_quota_exceeded"),
    (502, "youtube_access_denied"),
    (502, "youtube_unavailable"),
    (504, "youtube_timeout"),
    (503, "youtube_api_not_configured"),
])
def test_youtube_errors_map_to_safe_responses(client, model, youtube, status, code):
    youtube.error = YouTubeAPIError(status, code, "Safe message.")

    response = client.post("/analyze-video", json={"video_id": VIDEO_ID})

    assert response.status_code == status
    assert response.json() == {"detail": {"error": code, "message": "Safe message."}}


def test_real_client_errors_do_not_leak_key_or_url(client, model, monkeypatch):
    """End-to-end through the real client with a mocked transport."""
    import httpx

    def handler(request):
        return httpx.Response(403, json={"error": {
            "code": 403,
            "message": f"Quota exceeded for {request.url} key={FAKE_KEY}",
            "errors": [{"reason": "quotaExceeded"}],
        }})

    async def real_client():
        http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        async with http:
            yield YouTubeClient(api_key=FAKE_KEY, http_client=http)

    api_main.app.dependency_overrides[api_main.get_youtube_client] = real_client
    try:
        response = client.post("/analyze-video", json={"video_id": VIDEO_ID})
    finally:
        api_main.app.dependency_overrides.clear()

    assert response.status_code == 503
    assert response.json()["detail"]["error"] == "youtube_quota_exceeded"
    assert FAKE_KEY not in response.text
    assert "googleapis" not in response.text


def test_missing_api_key_returns_503(client, model, monkeypatch):
    monkeypatch.delenv("YOUTUBE_API_KEY", raising=False)

    response = client.post("/analyze-video", json={"video_id": VIDEO_ID})

    assert response.status_code == 503
    assert response.json()["detail"]["error"] == "youtube_api_not_configured"


def test_analyze_video_returns_503_when_model_not_loaded(client, youtube, monkeypatch):
    monkeypatch.setattr(api_main, "model", None)

    response = client.post("/analyze-video", json={"video_id": VIDEO_ID})

    assert response.status_code == 503
    assert youtube.calls == []


def test_inference_failure_returns_generic_500(client, youtube, monkeypatch):
    class BrokenModel:
        def predict(self, data):
            raise RuntimeError("internal path /secret/model.pkl")

    monkeypatch.setattr(api_main, "model", BrokenModel())

    response = client.post("/analyze-video", json={"video_id": VIDEO_ID})

    assert response.status_code == 500
    assert "/secret" not in response.text
