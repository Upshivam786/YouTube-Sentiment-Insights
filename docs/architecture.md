# Architecture

This page covers the video-analysis path added in Phases 1 and 2, the production exposure added in Phase 3, and the security model around them. The training, MLflow and GKE platform are described in the [README](../README.md#ml-pipeline-and-model-management).

## Components

| Component | Location | Responsibility |
|---|---|---|
| Side panel extension | `chrome-extension/` | Detects the video in the active tab, calls the backend, renders analytics |
| FastAPI app | `api/main.py` | Loads the model at startup, exposes the endpoints, caches results, maps errors |
| YouTube client | `api/youtube_client.py` | Async `commentThreads.list` calls: pagination, 1,000-comment cap, error mapping |
| Analytics | `api/analytics.py` | Preprocessing, one batch prediction per request, aggregation, `TTLCache` |
| Authentication | `api/auth.py` | Google ID token verification, email allowlist, fail-closed startup checks |
| Rate limit | `api/rate_limit.py` | Per-user sliding window on cache-miss analyses |
| Edge (Phase 3) | `k8s/ingress.yaml`, `frontendconfig.yaml`, `backendconfig.yaml` | GKE Ingress (external ALB): HTTPS, exact-path allowlist, HTTP→HTTPS redirect, `/health` health check, 90 s timeout |
| Shared preprocessing | `src/features/text_preprocessing.py` | Text cleaning shared by training, `/predict` and `/analyze-video` |
| Model | MLflow registry | `youtube-sentiment-linear-svm@candidate` (TF-IDF + `LinearSVC`) |

## Production path (Phase 3)

Public exposure uses a GKE Ingress (`gce` class) against the existing static IP `sentiment-api-ip` (`8.232.10.154`) and pre-shared certificate `sentiment-api-cert`, on host `sentiment-api.vipani.ai`. The endpoint is **live**: `GET /health` returns `200` over HTTPS, HTTP redirects to HTTPS, and the protected paths return `401` without a token.

```mermaid
flowchart LR
    U[Side panel<br/>signed in with Google] -->|HTTPS + Bearer ID token| LB[Global external ALB<br/>GKE Ingress, sentiment-api-cert]
    LB -->|FrontendConfig:<br/>HTTP 80 → 301 HTTPS| R{Ingress:<br/>4 exact API paths only}
    R --> S[sentiment-api-service<br/>ClusterIP]
    S --> API[FastAPI pods]
    API -->|verify token + allowlist| G[Google signing certs]
    SM[(Secret Manager<br/>youtube-api-key)] -->|CSI volume| API
```

HTTP on port 80 only redirects to HTTPS (FrontendConfig). The Service stays ClusterIP; the load balancer reaches pods through network endpoint groups (NEGs), configured by the BackendConfig (90 s timeout, `/health` check on port 8000, access logging). Abuse protection is application-level only — no Cloud Armor.

## Request flow: `POST /analyze-video`

```mermaid
sequenceDiagram
    participant P as Side panel
    participant A as FastAPI
    participant C as TTL cache
    participant Y as YouTube Data API v3
    participant M as MLflow model (in memory)

    P->>A: POST /analyze-video {video_id, order} + Bearer token
    A->>A: verify ID token, check allowlist (401 / 403)
    A->>C: get((video_id, order))
    alt cache hit (within 15 min)
        C-->>A: stored response
        A-->>P: 200, cached: true
    else cache miss
        A->>A: per-user limit: 30 new analyses / hour (429)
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

- The YouTube API key exists only on the backend. Locally it comes from the git-ignored `.env` file. In GKE (Phase 3) the Secret Manager add-on mounts it as a file (`YOUTUBE_API_KEY_FILE`), with read access granted on that one secret to the API's service account. The file is read on each request, so a rotated key needs no restart; a missing file means "not configured" rather than a silent fallback.
- The extension's signing key (which fixes its ID) is kept outside the repository; only the public half is in `manifest.json`.
- The key is sent in the `X-Goog-Api-Key` header, not as a `key=` query parameter, so it never appears in URLs, httpx logs or exception messages. `YouTubeClient.__repr__` hides it.
- Network errors are logged by exception type only, and YouTube API errors by status and reason only.

### Authentication and authorization

- Protected endpoints need a Google ID token. `google-auth` checks the signature, expiry, issuer and audience; the token's email must be verified and on `AUTH_ALLOWED_EMAILS`. Missing or invalid tokens get `401`; valid tokens for other accounts get `403`.
- Authentication runs before request validation and before any YouTube call, so unauthenticated traffic spends no quota.
- **Fails closed:** in the default `google` mode the API won't start without audiences and an allowlist; if auth was never initialised, protected endpoints return `503`.
- The OAuth consent screen is in *Testing* mode with only the allowed accounts as test users, a second gate in front of the allowlist.
- CI's post-deployment test uses a short-lived ID token for the deploy service account (audience `sentiment-api-ct`), delivered to the test Pod on stdin.

### Abuse and quota protection

- Each signed-in user can start 30 cache-miss analyses per hour (`429` with `Retry-After`). Counted per pod. This is the only abuse limit; the Ingress does not configure Cloud Armor.
- Only `/health`, `/model-info`, `/predict` and `/analyze-video` are routed publicly, each as an exact path. Everything else (including `/docs` and `/openapi.json`) gets a 404 from the load balancer.

### What callers can see

- YouTube failures become a fixed set of error codes with fixed messages (see [api.md](api.md#errors)). Upstream bodies, URLs and exception text are never returned.
- Analysis failures return a generic `"Sentiment analysis failed."` message.
- Inputs are validated: `video_id` must match `^[A-Za-z0-9_-]{11}$`, and `order` must be `relevance` or `time`.

### CORS

CORS is **off by default**. The extension doesn't need it: Chrome exempts an extension page from CORS for any origin listed in its `host_permissions`. `CORS_ORIGINS` accepts only an explicit comma-separated list of `http(s)://` or `chrome-extension://` origins. Wildcards are rejected at startup. Cookies are not allowed, and only `GET`/`POST` with `Authorization` and `Content-Type` headers are permitted. CORS limits which browser pages can read responses; it is not authentication, which is why every protected endpoint checks the token.

### Extension

- It contains no keys or credentials and can reach only YouTube, `http://localhost:8000` and the production HTTPS host (see [chrome-extension.md](chrome-extension.md#permissions)).
- The ID token is stored in `chrome.storage.session` (memory only, cleared when the browser closes) and sent only to the configured backend.
- All API data, especially comment text, is rendered with `textContent` and created elements. A test fails the build if `innerHTML` appears.
- Chart.js is vendored locally, because Manifest V3 forbids remote code.

### Remaining limits

| Limit | Mitigation / next step |
|---|---|
| Rate-limit counts are per pod (up to 2× with 2 replicas) | Acceptable at this scale; a shared store (e.g. Memorystore) if replicas grow |
| Public hostname `sentiment-api.vipani.ai` needs a DNS A record to the static IP, and a valid certificate, before it serves | One-time DNS and certificate setup (see [phase3-deployment.md](phase3-deployment.md)) |
| OAuth app in Testing mode (max 100 test users, consent re-prompts weekly) | Publish the app if access widens beyond a few people |
| In-memory cache and limiter reset on pod restart | Acceptable; no persistent state is required |
