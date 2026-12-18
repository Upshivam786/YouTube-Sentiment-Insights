"""Async client for the YouTube Data API v3 ``commentThreads.list`` endpoint.

Security notes
--------------
* The API key is read by :func:`get_youtube_api_key` from the file named by
  ``YOUTUBE_API_KEY_FILE`` (a Secret Manager volume in GKE) or, failing that,
  from ``YOUTUBE_API_KEY`` (local development). It is never hardcoded or logged.
* The key is sent in the ``X-Goog-Api-Key`` header rather than as a ``key=``
  query parameter, so it never appears in request URLs (and therefore not in
  httpx logs or exception messages that include the URL).
* Upstream failures are mapped to :class:`YouTubeAPIError` instances that
  carry only a fixed, safe code and message. Upstream response bodies,
  URLs and exception text are never propagated to API callers.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

import httpx

logger = logging.getLogger(__name__)

YOUTUBE_API_KEY_ENV = "YOUTUBE_API_KEY"
YOUTUBE_API_KEY_FILE_ENV = "YOUTUBE_API_KEY_FILE"
COMMENT_THREADS_URL = "https://www.googleapis.com/youtube/v3/commentThreads"

PAGE_SIZE = 100
MAX_PAGES = 10
MAX_COMMENTS = PAGE_SIZE * MAX_PAGES  # hard cap: 1,000 top-level comments

VALID_ORDERS = ("relevance", "time")
DEFAULT_TIMEOUT_SECONDS = 10.0

QUOTA_REASONS = {"quotaExceeded", "dailyLimitExceeded", "rateLimitExceeded",
                 "userRateLimitExceeded"}
AUTH_REASONS = {"keyInvalid", "keyExpired", "accessNotConfigured", "forbidden",
                "ipRefererBlocked", "API_KEY_INVALID"}


def get_youtube_api_key() -> str | None:
    """Return the YouTube API key, or ``None`` if it is not configured.

    ``YOUTUBE_API_KEY_FILE`` wins when set; the file is read on each call, so a
    rotated secret is picked up without a restart. If the file is missing or
    empty, the key is treated as not configured (no fallback), so a broken
    mount is noticed instead of silently using an older key.
    """
    key_file = os.getenv(YOUTUBE_API_KEY_FILE_ENV, "").strip()
    if key_file:
        try:
            key = Path(key_file).read_text(encoding="utf-8").strip()
        except OSError as exc:
            logger.warning("Could not read %s: %s", YOUTUBE_API_KEY_FILE_ENV,
                           type(exc).__name__)
            return None
        return key or None
    key = os.getenv(YOUTUBE_API_KEY_ENV, "").strip()
    return key or None


class YouTubeAPIError(Exception):
    """A YouTube failure mapped to a safe, client-facing error.

    ``status_code`` is the HTTP status this API should return; ``code`` and
    ``message`` are fixed strings safe to expose to callers.
    """

    def __init__(self, status_code: int, code: str, message: str):
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message


# Safe, fixed error definitions: (our HTTP status, error code, message)
ERROR_NOT_CONFIGURED = (503, "youtube_api_not_configured",
                        "YouTube API access is not configured on this server.")
ERROR_VIDEO_NOT_FOUND = (404, "video_not_found",
                         "The requested video was not found or is not accessible.")
ERROR_QUOTA = (503, "youtube_quota_exceeded",
               "YouTube API quota is exhausted. Please try again later.")
ERROR_FORBIDDEN = (502, "youtube_access_denied",
                   "The YouTube API denied access to this video's comments.")
ERROR_UPSTREAM = (502, "youtube_upstream_error",
                  "The YouTube API returned an unexpected error.")
ERROR_UNAVAILABLE = (502, "youtube_unavailable",
                     "The YouTube API is temporarily unavailable.")
ERROR_TIMEOUT = (504, "youtube_timeout",
                 "The YouTube API did not respond in time.")


def _error(definition: tuple[int, str, str]) -> YouTubeAPIError:
    return YouTubeAPIError(*definition)


@dataclass(frozen=True)
class YouTubeComment:
    comment_id: str
    text: str
    like_count: int
    reply_count: int
    published_at: str | None


@dataclass
class CommentFetchResult:
    status: Literal["ok", "comments_disabled"]
    comments: list[YouTubeComment] = field(default_factory=list)
    pages_fetched: int = 0
    truncated: bool = False  # True if more comments existed beyond the cap


def _error_reason(response: httpx.Response) -> str | None:
    """Extract ``error.errors[0].reason`` from a Google API error body."""
    try:
        payload = response.json()
    except ValueError:
        return None
    error = payload.get("error") if isinstance(payload, dict) else None
    if not isinstance(error, dict):
        return None
    errors = error.get("errors")
    if isinstance(errors, list) and errors and isinstance(errors[0], dict):
        reason = errors[0].get("reason")
        if isinstance(reason, str):
            return reason
    # Newer error format: error.details[].reason / error.status
    for detail in error.get("details") or []:
        if isinstance(detail, dict) and isinstance(detail.get("reason"), str):
            return detail["reason"]
    return None


def _parse_comment(item: dict) -> YouTubeComment | None:
    try:
        top = item["snippet"]["topLevelComment"]
        snippet = top["snippet"]
    except (KeyError, TypeError):
        return None
    text = snippet.get("textDisplay") or snippet.get("textOriginal") or ""
    return YouTubeComment(
        comment_id=str(top.get("id") or item.get("id") or ""),
        text=str(text),
        like_count=int(snippet.get("likeCount") or 0),
        reply_count=int(item["snippet"].get("totalReplyCount") or 0),
        published_at=snippet.get("publishedAt"),
    )


class YouTubeClient:
    """Fetches top-level comments for a video, with pagination and a hard cap."""

    def __init__(
        self,
        api_key: str | None,
        http_client: httpx.AsyncClient | None = None,
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
    ):
        self._api_key = api_key
        self._http_client = http_client
        self._owns_client = http_client is None
        self._timeout = timeout

    def __repr__(self) -> str:  # never expose the key
        return f"{type(self).__name__}(configured={self._api_key is not None})"

    async def __aenter__(self) -> "YouTubeClient":
        if self._http_client is None:
            self._http_client = httpx.AsyncClient(timeout=self._timeout)
        return self

    async def __aexit__(self, *exc_info) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        if self._owns_client and self._http_client is not None:
            await self._http_client.aclose()
            self._http_client = None

    async def fetch_comments(
        self,
        video_id: str,
        order: str = "relevance",
        max_comments: int = MAX_COMMENTS,
    ) -> CommentFetchResult:
        """Fetch up to ``max_comments`` (capped at 1,000) top-level comments.

        Returns ``status="comments_disabled"`` when the video has comments
        turned off. Raises :class:`YouTubeAPIError` for every other failure.
        """
        if not self._api_key:
            raise _error(ERROR_NOT_CONFIGURED)
        if order not in VALID_ORDERS:
            raise ValueError(f"order must be one of {VALID_ORDERS}")

        limit = max(0, min(max_comments, MAX_COMMENTS))
        comments: list[YouTubeComment] = []
        page_token: str | None = None
        pages = 0
        truncated = False

        if self._http_client is None:
            await self.__aenter__()

        while len(comments) < limit and pages < MAX_PAGES:
            params = {
                "part": "snippet",
                "videoId": video_id,
                "maxResults": PAGE_SIZE,
                "textFormat": "plainText",
                "order": order,
            }
            if page_token:
                params["pageToken"] = page_token

            payload = await self._get_page(params)
            if payload is None:  # comments disabled
                if pages == 0:
                    return CommentFetchResult(status="comments_disabled")
                break  # disabled mid-pagination: keep what we already have
            pages += 1

            for item in payload.get("items") or []:
                comment = _parse_comment(item)
                if comment is None:
                    continue
                if len(comments) >= limit:
                    truncated = True
                    break
                comments.append(comment)

            page_token = payload.get("nextPageToken")
            if not page_token:
                break
        else:
            # Loop stopped because a cap was hit while more pages remained.
            truncated = truncated or bool(page_token)

        return CommentFetchResult(
            status="ok",
            comments=comments,
            pages_fetched=pages,
            truncated=truncated,
        )

    async def _get_page(self, params: dict) -> dict | None:
        """GET one page. Returns ``None`` if comments are disabled."""
        try:
            response = await self._http_client.get(
                COMMENT_THREADS_URL,
                params=params,
                headers={"X-Goog-Api-Key": self._api_key,
                         "Accept": "application/json"},
            )
        except httpx.TimeoutException:
            logger.warning("YouTube API request timed out")
            raise _error(ERROR_TIMEOUT) from None
        except httpx.HTTPError as exc:
            # Log only the exception type: messages may contain the URL.
            logger.warning("YouTube API request failed: %s", type(exc).__name__)
            raise _error(ERROR_UNAVAILABLE) from None

        status = response.status_code
        if status == 200:
            try:
                payload = response.json()
            except ValueError:
                raise _error(ERROR_UPSTREAM) from None
            if not isinstance(payload, dict):
                raise _error(ERROR_UPSTREAM)
            return payload

        reason = _error_reason(response)
        logger.warning("YouTube API error: status=%s reason=%s", status, reason)

        if reason == "commentsDisabled":
            return None
        if reason == "videoNotFound" or status == 404:
            raise _error(ERROR_VIDEO_NOT_FOUND)
        if reason in QUOTA_REASONS or status == 429:
            raise _error(ERROR_QUOTA)
        if status >= 500:
            raise _error(ERROR_UNAVAILABLE)
        if status == 403 or reason in AUTH_REASONS:
            raise _error(ERROR_FORBIDDEN)
        raise _error(ERROR_UPSTREAM)
