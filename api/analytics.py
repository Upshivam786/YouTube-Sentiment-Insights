"""Batch sentiment inference and aggregation for a video's comments."""

from __future__ import annotations

import threading
import time
from collections import Counter, OrderedDict, defaultdict
from datetime import datetime
from typing import Any, Callable, Hashable, Iterable

import pandas as pd

from api.youtube_client import YouTubeComment
from src.features.text_preprocessing import preprocess_comment

SENTIMENT_MAP = {
    -1: "Negative",
    0: "Neutral",
    1: "Positive",
}
SENTIMENTS = ("Positive", "Negative", "Neutral")
UNSCORED = "unscored"

TOP_COMMENTS_LIMIT = 10
# Use daily trend buckets when comments span at most this many days,
# otherwise monthly buckets.
DAILY_TREND_MAX_SPAN_DAYS = 60


def _round(value: float) -> float:
    return round(value, 2)


def _parse_timestamp(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def score_comments(comments: list[YouTubeComment], model) -> list[str]:
    """Return a sentiment label (or ``"unscored"``) for each comment.

    Comments that are empty after preprocessing are not sent to the model.
    All remaining comments are predicted in a single batch call.
    """
    cleaned = [preprocess_comment(c.text) for c in comments]
    scoreable = [i for i, text in enumerate(cleaned) if text.strip()]

    labels = [UNSCORED] * len(comments)
    if not scoreable:
        return labels

    batch = pd.DataFrame({"clean_comment": [cleaned[i] for i in scoreable]})
    predictions = model.predict(batch)

    if len(predictions) != len(scoreable):
        raise RuntimeError("Model returned an unexpected number of predictions.")

    for index, prediction in zip(scoreable, predictions):
        labels[index] = SENTIMENT_MAP.get(int(prediction), UNSCORED)
    return labels


def _sentiment_summary(labels: list[str]) -> dict[str, Any]:
    counts = Counter(labels)
    scored = sum(counts[s] for s in SENTIMENTS)
    percentages = {
        s: _round(100.0 * counts[s] / scored) if scored else 0.0
        for s in SENTIMENTS
    }
    net_score = (
        _round(100.0 * (counts["Positive"] - counts["Negative"]) / scored)
        if scored else 0.0
    )
    return {
        "counts": {s: counts[s] for s in SENTIMENTS},
        "percentages": percentages,
        "scored_comments": scored,
        "unscored_comments": counts[UNSCORED],
        "net_score": net_score,
    }


def _time_trends(comments: list[YouTubeComment], labels: list[str]) -> dict[str, Any]:
    dated = [
        (ts, label)
        for c, label in zip(comments, labels)
        if label != UNSCORED and (ts := _parse_timestamp(c.published_at))
    ]
    if not dated:
        return {"granularity": "day", "points": []}

    span_days = (max(t for t, _ in dated) - min(t for t, _ in dated)).days
    granularity = "day" if span_days <= DAILY_TREND_MAX_SPAN_DAYS else "month"
    fmt = "%Y-%m-%d" if granularity == "day" else "%Y-%m"

    buckets: dict[str, Counter] = defaultdict(Counter)
    for ts, label in dated:
        buckets[ts.strftime(fmt)][label] += 1

    points = []
    for period in sorted(buckets):
        counts = buckets[period]
        total = sum(counts.values())
        points.append({
            "period": period,
            "total": total,
            "counts": {s: counts[s] for s in SENTIMENTS},
            "net_score": _round(
                100.0 * (counts["Positive"] - counts["Negative"]) / total
            ),
        })
    return {"granularity": granularity, "points": points}


def _top_comments(
    comments: list[YouTubeComment], labels: list[str], limit: int
) -> list[dict[str, Any]]:
    ranked = sorted(
        zip(comments, labels), key=lambda pair: pair[0].like_count, reverse=True
    )
    return [
        {
            "comment_id": c.comment_id,
            "text": c.text,
            "like_count": c.like_count,
            "reply_count": c.reply_count,
            "published_at": c.published_at,
            "sentiment": label,
        }
        for c, label in ranked[:limit]
    ]


def _engagement(comments: list[YouTubeComment]) -> dict[str, Any]:
    total = len(comments)
    likes = sum(c.like_count for c in comments)
    replies = sum(c.reply_count for c in comments)
    return {
        "total_likes": likes,
        "total_replies": replies,
        "avg_likes_per_comment": _round(likes / total) if total else 0.0,
        "avg_replies_per_comment": _round(replies / total) if total else 0.0,
        "comments_with_replies": sum(1 for c in comments if c.reply_count > 0),
    }


def analyze_comments(
    comments: list[YouTubeComment], model, top_limit: int = TOP_COMMENTS_LIMIT
) -> dict[str, Any]:
    """Score comments in one batch and build the aggregate analytics."""
    labels = score_comments(comments, model)
    return {
        "total_comments": len(comments),
        "sentiment": _sentiment_summary(labels),
        "trends": _time_trends(comments, labels),
        "top_comments": _top_comments(comments, labels, top_limit),
        "engagement": _engagement(comments),
    }


class TTLCache:
    """A small thread-safe in-memory cache with per-entry TTL and LRU eviction."""

    def __init__(
        self,
        ttl_seconds: float,
        max_entries: int = 256,
        clock: Callable[[], float] = time.monotonic,
    ):
        self.ttl_seconds = ttl_seconds
        self.max_entries = max_entries
        self._clock = clock
        self._data: OrderedDict[Hashable, tuple[float, Any]] = OrderedDict()
        self._lock = threading.Lock()

    def get(self, key: Hashable) -> Any | None:
        with self._lock:
            entry = self._data.get(key)
            if entry is None:
                return None
            expires_at, value = entry
            if self._clock() >= expires_at:
                del self._data[key]
                return None
            self._data.move_to_end(key)
            return value

    def set(self, key: Hashable, value: Any) -> None:
        if self.ttl_seconds <= 0:
            return
        with self._lock:
            self._data[key] = (self._clock() + self.ttl_seconds, value)
            self._data.move_to_end(key)
            while len(self._data) > self.max_entries:
                self._data.popitem(last=False)

    def clear(self) -> None:
        with self._lock:
            self._data.clear()

    def __len__(self) -> int:
        with self._lock:
            return len(self._data)

    def keys(self) -> Iterable[Hashable]:
        with self._lock:
            return list(self._data)
