# API contract

Base URL locally: `http://localhost:8000`. Inside the cluster: `http://sentiment-api-service`. FastAPI also serves interactive docs at `/docs` and the schema at `/openapi.json`. Models are defined in `api/schemas.py`.

## `GET /health`

`200 {"status": "healthy", "model_loaded": true}`, or `503 {"detail": "Model is not loaded."}`.

## `GET /model-info`

```json
{
  "model_name": "youtube-sentiment-linear-svm",
  "model_alias": "candidate",
  "model_version": "4",
  "framework": "MLflow",
  "algorithm": "LinearSVC"
}
```

## `POST /predict`

Request: `{"text": "<comment>"}`. The text must not be empty or whitespace only; otherwise the API returns `422`.

Response: `text`, `sentiment` (`Positive` / `Neutral` / `Negative`), `sentiment_label` (`1` / `0` / `-1`), `model_name`, `model_version`.

## `POST /analyze-video`

### Request

| Field | Type | Rules |
|---|---|---|
| `video_id` | string | Required; `^[A-Za-z0-9_-]{11}$` |
| `order` | string | `"relevance"` (default) or `"time"`; passed to YouTube as the comment ordering |

### Response (`200`)

| Field | Description |
|---|---|
| `video_id`, `order` | Echo of the request |
| `status` | `"ok"` or `"comments_disabled"` |
| `cached` | `true` if served from the in-memory cache |
| `model_name`, `model_version` | Model that scored the comments |
| `total_comments` | Top-level comments fetched (0–1,000) |
| `comment_cap` | `1000` |
| `truncated` | `true` if the video had more comments than the cap |
| `sentiment` | Summary (below), or `null` when comments are disabled |
| `trends` | Time series (below), or `null` when comments are disabled |
| `top_comments` | Up to 10 comments, sorted by likes (highest first) |
| `engagement` | Like and reply totals, or `null` when comments are disabled |

A video with comments enabled but none posted returns `status: "ok"` with `total_comments: 0`.

### How the numbers are calculated

- **Scored comments**: comments that are non-empty after preprocessing. `unscored_comments` counts the rest.
- **`percentages`**: share of *scored* comments for each class, in percent, rounded to 2 decimals.
- **`net_score`**: `(Positive − Negative) / scored × 100`, in the range [−100, 100].
- **`trends`**: scored comments grouped by `published_at`. The API uses `day` buckets (`YYYY-MM-DD`) when the comments span 60 days or less and `month` buckets (`YYYY-MM`) otherwise. Each point has `period`, `total`, `counts` and `net_score`.
- **`top_comments[]`**: `comment_id`, `text` (plain text), `like_count`, `reply_count`, `published_at`, and `sentiment` (one of the three classes, or `unscored`).
- **`engagement`**: `total_likes`, `total_replies`, `avg_likes_per_comment`, `avg_replies_per_comment`, `comments_with_replies`. These are computed over **all** fetched comments, scored or not.

### Errors

YouTube-related errors use a structured `detail`:

```json
{ "detail": { "error": "video_not_found", "message": "The requested video was not found or is not accessible." } }
```

| HTTP | `detail.error` | Cause |
|---|---|---|
| 404 | `video_not_found` | YouTube `videoNotFound` or 404 |
| 502 | `youtube_access_denied` | YouTube 403 or key/auth reasons (`keyInvalid`, `accessNotConfigured`, …) |
| 502 | `youtube_unavailable` | Network error or YouTube 5xx |
| 502 | `youtube_upstream_error` | Any other unexpected YouTube response |
| 503 | `youtube_api_not_configured` | `YOUTUBE_API_KEY` not set |
| 503 | `youtube_quota_exceeded` | `quotaExceeded`, rate-limit reasons, or 429 |
| 504 | `youtube_timeout` | No response within 10 s per page |

Other errors use a plain string `detail`:

| HTTP | `detail` |
|---|---|
| 422 | FastAPI validation error list (invalid `video_id` or `order`) |
| 500 | `"Sentiment analysis failed."` |
| 503 | `"Model is not loaded."` |

### Caching

Results are cached per process, keyed by `(video_id, order)`. Two settings control the cache:

| Variable | Default | Effect |
|---|---|---|
| `ANALYZE_CACHE_TTL_SECONDS` | `900` | Entry lifetime; `0` disables caching |
| `ANALYZE_CACHE_MAX_ENTRIES` | `256` | Least recently used entries are evicted beyond this |

Errors are never cached. To force a fresh fetch, wait for the entry to expire or restart the API.

### Quota

On a cache miss, the API makes one `commentThreads.list` call per page of 100 comments, so at most 10 calls. Each call costs 1 YouTube API quota unit.
