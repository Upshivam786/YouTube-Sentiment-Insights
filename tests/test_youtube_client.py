"""Tests for the YouTube Data API client, using a mocked httpx transport.

No network access or real API key is used.
"""

import asyncio

import httpx
import pytest

from api import youtube_client as yt
from api.youtube_client import YouTubeAPIError, YouTubeClient

FAKE_KEY = "fake-test-key-123"
VIDEO_ID = "abcdefghijk"


def make_item(n, likes=0, replies=0, published="2026-01-01T00:00:00Z", text=None):
    return {
        "id": f"thread-{n}",
        "snippet": {
            "totalReplyCount": replies,
            "topLevelComment": {
                "id": f"comment-{n}",
                "snippet": {
                    "textDisplay": text if text is not None else f"comment {n}",
                    "likeCount": likes,
                    "publishedAt": published,
                },
            },
        },
    }


def page(start, count, next_token=None):
    body = {"items": [make_item(start + i) for i in range(count)]}
    if next_token:
        body["nextPageToken"] = next_token
    return body


def error_body(status, reason):
    return {"error": {"code": status, "message": "upstream detail",
                      "errors": [{"reason": reason, "message": "upstream detail"}]}}


class Recorder:
    """A mock transport handler that records requests and replays responses."""

    def __init__(self, responses):
        self.responses = list(responses)
        self.requests = []

    def __call__(self, request):
        self.requests.append(request)
        status, body = self.responses.pop(0)
        return httpx.Response(status, json=body)


def fetch(handler, api_key=FAKE_KEY, **kwargs):
    async def run():
        transport = httpx.MockTransport(handler)
        async with httpx.AsyncClient(transport=transport) as http:
            client = YouTubeClient(api_key=api_key, http_client=http)
            return await client.fetch_comments(VIDEO_ID, **kwargs)

    return asyncio.run(run())


def test_single_page_request_parameters_and_parsing():
    rec = Recorder([(200, {"items": [make_item(1, likes=5, replies=2)]})])

    result = fetch(rec, order="time")

    assert result.status == "ok"
    assert result.pages_fetched == 1
    assert result.truncated is False
    assert len(result.comments) == 1
    c = result.comments[0]
    assert (c.comment_id, c.text, c.like_count, c.reply_count) == (
        "comment-1", "comment 1", 5, 2)

    req = rec.requests[0]
    assert req.url.path == "/youtube/v3/commentThreads"
    assert dict(req.url.params) == {
        "part": "snippet",
        "videoId": VIDEO_ID,
        "maxResults": "100",
        "textFormat": "plainText",
        "order": "time",
    }
    # The key travels in a header, never in the URL.
    assert req.headers["X-Goog-Api-Key"] == FAKE_KEY
    assert FAKE_KEY not in str(req.url)


def test_paginates_with_next_page_token():
    rec = Recorder([
        (200, page(0, 100, "tok-2")),
        (200, page(100, 100, "tok-3")),
        (200, page(200, 30)),
    ])

    result = fetch(rec)

    assert result.status == "ok"
    assert len(result.comments) == 230
    assert result.pages_fetched == 3
    assert result.truncated is False
    assert "pageToken" not in rec.requests[0].url.params
    assert rec.requests[1].url.params["pageToken"] == "tok-2"
    assert rec.requests[2].url.params["pageToken"] == "tok-3"


def test_stops_at_hard_cap_of_1000_comments_and_10_pages():
    rec = Recorder([(200, page(i * 100, 100, f"tok-{i + 1}")) for i in range(15)])

    result = fetch(rec)

    assert len(rec.requests) == 10
    assert result.pages_fetched == 10
    assert len(result.comments) == 1000
    assert result.truncated is True


def test_cap_cannot_be_raised_by_caller():
    rec = Recorder([(200, page(i * 100, 100, f"tok-{i + 1}")) for i in range(15)])

    result = fetch(rec, max_comments=5000)

    assert len(result.comments) == 1000
    assert len(rec.requests) == 10


def test_smaller_limit_truncates_within_page():
    rec = Recorder([(200, page(0, 100, "tok-2"))])

    result = fetch(rec, max_comments=50)

    assert len(result.comments) == 50
    assert len(rec.requests) == 1
    assert result.truncated is True


def test_comments_disabled_is_a_clean_status():
    rec = Recorder([(403, error_body(403, "commentsDisabled"))])

    result = fetch(rec)

    assert result.status == "comments_disabled"
    assert result.comments == []


def test_comments_disabled_mid_pagination_keeps_fetched_comments():
    rec = Recorder([
        (200, page(0, 100, "tok-2")),
        (403, error_body(403, "commentsDisabled")),
    ])

    result = fetch(rec)

    assert result.status == "ok"
    assert len(result.comments) == 100


@pytest.mark.parametrize(
    "status, reason, expected_status, expected_code",
    [
        (404, "videoNotFound", 404, "video_not_found"),
        (403, "quotaExceeded", 503, "youtube_quota_exceeded"),
        (403, "dailyLimitExceeded", 503, "youtube_quota_exceeded"),
        (403, "forbidden", 502, "youtube_access_denied"),
        (403, None, 502, "youtube_access_denied"),
        (400, "keyInvalid", 502, "youtube_access_denied"),
        (400, "badRequest", 502, "youtube_upstream_error"),
        (500, "backendError", 502, "youtube_unavailable"),
        (503, None, 502, "youtube_unavailable"),
    ],
)
def test_error_mapping(status, reason, expected_status, expected_code):
    body = error_body(status, reason) if reason else {"error": {"code": status}}
    rec = Recorder([(status, body)])

    with pytest.raises(YouTubeAPIError) as info:
        fetch(rec)

    err = info.value
    assert err.status_code == expected_status
    assert err.code == expected_code
    for text in (err.message, str(err)):
        assert FAKE_KEY not in text
        assert "googleapis" not in text
        assert "upstream detail" not in text


def test_network_error_does_not_leak_url_or_key():
    def handler(request):
        raise httpx.ConnectError(f"failed to connect to {request.url}", request=request)

    with pytest.raises(YouTubeAPIError) as info:
        fetch(handler)

    assert info.value.code == "youtube_unavailable"
    assert info.value.__cause__ is None
    assert "googleapis" not in str(info.value)


def test_timeout_maps_to_504():
    def handler(request):
        raise httpx.ReadTimeout("timed out", request=request)

    with pytest.raises(YouTubeAPIError) as info:
        fetch(handler)

    assert info.value.status_code == 504
    assert info.value.code == "youtube_timeout"


def test_missing_api_key_fails_without_network():
    rec = Recorder([])

    with pytest.raises(YouTubeAPIError) as info:
        fetch(rec, api_key=None)

    assert info.value.code == "youtube_api_not_configured"
    assert rec.requests == []


def test_api_key_is_read_from_environment(monkeypatch):
    monkeypatch.delenv(yt.YOUTUBE_API_KEY_FILE_ENV, raising=False)
    monkeypatch.setenv(yt.YOUTUBE_API_KEY_ENV, "  env-key  ")
    assert yt.get_youtube_api_key() == "env-key"

    monkeypatch.setenv(yt.YOUTUBE_API_KEY_ENV, "   ")
    assert yt.get_youtube_api_key() is None

    monkeypatch.delenv(yt.YOUTUBE_API_KEY_ENV)
    assert yt.get_youtube_api_key() is None


def test_api_key_file_takes_precedence_over_environment(monkeypatch, tmp_path):
    key_file = tmp_path / "youtube-api-key"
    key_file.write_text("  file-key\n")
    monkeypatch.setenv(yt.YOUTUBE_API_KEY_ENV, "env-key")
    monkeypatch.setenv(yt.YOUTUBE_API_KEY_FILE_ENV, str(key_file))
    assert yt.get_youtube_api_key() == "file-key"

    key_file.write_text("rotated-key")  # re-read on each call
    assert yt.get_youtube_api_key() == "rotated-key"


@pytest.mark.parametrize("contents", [None, "", "  \n"])
def test_missing_or_empty_key_file_means_not_configured(monkeypatch, tmp_path, contents):
    key_file = tmp_path / "youtube-api-key"
    if contents is not None:
        key_file.write_text(contents)
    monkeypatch.setenv(yt.YOUTUBE_API_KEY_ENV, "env-key")  # no silent fallback
    monkeypatch.setenv(yt.YOUTUBE_API_KEY_FILE_ENV, str(key_file))
    assert yt.get_youtube_api_key() is None


def test_repr_does_not_expose_key():
    assert FAKE_KEY not in repr(YouTubeClient(api_key=FAKE_KEY))
