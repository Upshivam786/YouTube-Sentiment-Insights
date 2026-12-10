# Architecture

This page covers the video-analysis path added in Phases 1 and 2 and the security model around it. The training, MLflow and GKE platform are described in the [README](../README.md#ml-pipeline-and-model-management).

## Components

| Component | Location | Responsibility |
|---|---|---|
| Side panel extension | `chrome-extension/` | Detects the video in the active tab, calls the backend, renders analytics |
| FastAPI app | `api/main.py` | Loads the model at startup, exposes the endpoints, caches results, maps errors |
| YouTube client | `api/youtube_client.py` | Async `commentThreads.list` calls: pagination, 1,000-comment cap, error mapping |
| Analytics | `api/analytics.py` | Preprocessing, one batch prediction per request, aggregation, `TTLCache` |
| Shared preprocessing | `src/features/text_preprocessing.py` | Text cleaning shared by training, `/predict` and `/analyze-video` |
| Model | MLflow registry | `youtube-sentiment-linear-svm@candidate` (TF-IDF + `LinearSVC`) |

## Request flow: `POST /analyze-video`

```mermaid
sequenceDiagram
    participant P as Side panel
    participant A as FastAPI
    participant C as TTL cache
    participant Y as YouTube Data API v3
    participant M as MLflow model (in memory)

    P->>A: POST /analyze-video {video_id, order}
    A->>C: get((video_id, order))
    alt cache hit (within 15 min)
        C-->>A: stored response
        A-->>P: 200, cached: true
    else cache miss
        loop up to 10 pages × 100 comments
            A->>Y: GET commentThreads (X-Goog-Api-Key header)
            Y-->>A: page of top-level comments
        end
        A->>A: preprocess each comment (thread pool)
        A->>M: predict(all non-empty comments) — single batch
        M-->>A: labels
        A->>A: summary, trends, top 10, engagement
        A->>C: set((video_id, order), response)
        A-->>P: 200, cached: false
    end
```

Notes:

- **Model loading.** The model is loaded once at startup, from the `candidate` alias. The version it resolves to is reported by `/model-info` and in every response. Changing the alias takes effect only after the API restarts.
- **CPU-bound work** (preprocessing and prediction) runs in a thread pool, so the event loop stays free.
- **Unscored comments.** A comment that is empty after preprocessing, such as an emoji-only comment, is labelled `unscored` and is not sent to the model.
- **Cache.** The cache is in memory and separate for each process (each pod in GKE has its own). Entries expire after 15 minutes, and at most 256 are kept, with the least recently used evicted first. Responses with `comments_disabled` are cached too. Errors are not.
- **Replies.** Only top-level comments are fetched. Replies count only through `reply_count`.

## Security model

### Secrets

- `YOUTUBE_API_KEY` exists only on the backend. Locally it comes from the git-ignored `.env` file; in GKE it comes from the `sentiment-api-secret` Kubernetes Secret, and Phase 3 moves it to Secret Manager.
- The key is sent in the `X-Goog-Api-Key` header, not as a `key=` query parameter, so it never appears in URLs, httpx logs or exception messages. `YouTubeClient.__repr__` hides it.
- Network errors are logged by exception type only, and YouTube API errors by status and reason only.

### What callers can see

- YouTube failures become a fixed set of error codes with fixed messages (see [api.md](api.md#errors)). Upstream bodies, URLs and exception text are never returned.
- Analysis failures return a generic `"Sentiment analysis failed."` message.
- Inputs are validated: `video_id` must match `^[A-Za-z0-9_-]{11}$`, and `order` must be `relevance` or `time`.

### CORS

CORS is **off by default**. The extension doesn't need it: Chrome exempts an extension page from CORS for any origin listed in its `host_permissions`. `CORS_ORIGINS` accepts only an explicit comma-separated list of `http(s)://` or `chrome-extension://` origins. Wildcards are rejected at startup. Credentials are not allowed, and only `GET`/`POST` with `Content-Type` are permitted.

### Extension

- It contains no keys or credentials and can reach only YouTube and `http://localhost:8000` (see [chrome-extension.md](chrome-extension.md#permissions)).
- All API data, especially comment text, is rendered with `textContent` and created elements. A test fails the build if `innerHTML` appears.
- Chart.js is vendored locally, because Manifest V3 forbids remote code.

### Current limits (Phase 3 work)

| Gap today | Planned in Phase 3 |
|---|---|
| No authentication on the backend | Google ID tokens or IAP, designed together with the extension |
| Backend is localhost or cluster-internal only | HTTPS through GKE Gateway/Ingress with a Google-managed certificate |
| Key in a Kubernetes Secret | Google Secret Manager via Workload Identity (`sentiment-api-ksa`) |
| No rate limiting; each cache miss uses YouTube quota | Cloud Armor and/or per-user rate limits |
| CORS not configured | Restricted to the published extension origin, where needed |

CORS controls which browser origins may read responses. It is not authentication: any non-browser client can call an open endpoint. The backend must not be exposed publicly until authentication is in place.
