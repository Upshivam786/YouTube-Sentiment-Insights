# YouTube Sentiment Insights

An end-to-end MLOps project that classifies the sentiment of YouTube comments and shows the analysis in a Chrome side panel. It covers data versioning, experiment tracking, model registration, containerized inference, Kubernetes deployment, and automated CI/CD/CT on Google Cloud Platform (GCP), plus a FastAPI backend that fetches a video's comments from the YouTube Data API v3 and a Manifest V3 Chrome extension that displays the results.

> **Dataset note:** Despite the project name, the model is trained on Reddit comments with sentiment labels. Phase 4 will check how well it performs on real YouTube comments.

## Contents

- [Architecture](#architecture)
- [Implementation status](#implementation-status)
- [Local backend setup](#local-backend-setup)
- [API endpoints](#api-endpoints)
- [Chrome extension](#chrome-extension)
- [Running the tests](#running-the-tests)
- [ML pipeline and model management](#ml-pipeline-and-model-management)
- [GKE deployment and CI/CD/CT](#gke-deployment-and-cicdct)
- [Repository structure](#repository-structure)
- [Security notes](#security-notes)
- [Known limitations](#known-limitations)
- [Further documentation](#further-documentation)

## Architecture

### Video analysis flow (Phases 1–2)

```mermaid
flowchart LR
    A[YouTube tab] -->|video ID from URL| B[Chrome MV3 side panel]
    B -->|POST /analyze-video| C[FastAPI backend]
    C -->|commentThreads.list<br/>up to 1,000 comments| D[YouTube Data API v3]
    C --> E[Shared NLTK preprocessing]
    E --> F[MLflow model<br/>youtube-sentiment-linear-svm@candidate]
    F --> G[Analytics:<br/>breakdown, trends, engagement, top comments]
    G -->|JSON| B
```

The extension never calls YouTube directly and holds no API key. The backend keeps the YouTube API key server-side, fetches comments, scores them in one batch, and returns aggregated analytics. Results are cached in memory for 15 minutes per `(video_id, order)`.

From Phase 3, the production API is reached over HTTPS at **`https://sentiment-api.vipani.ai`** through a **GKE Ingress** (a global external Application Load Balancer, configured by `BackendConfig` and `FrontendConfig`). Users sign in with Google in the extension; the API verifies the ID token and an email allowlist, and limits each user to 30 new analyses per hour. Abuse protection is application-level only — there is no Cloud Armor policy.

### MLOps platform (Phase 0 and earlier)

```mermaid
flowchart TD
    A[Reddit sentiment dataset] --> B[Data ingestion and preprocessing]
    B --> C[Feature engineering and model evaluation]
    C --> D[MLflow Tracking]
    D --> E[MLflow Model Registry]
    B -. data and pipeline versions .-> F[DVC with Google Cloud Storage]
    E --> G[FastAPI inference application]
    G --> H[Docker image]
    H --> I[Artifact Registry]
    I --> J[GKE Autopilot]
    J --> K[Kubernetes ClusterIP Service]
    L[GitHub Actions] --> M[CI: validate, test and build]
    M --> N[CD: deploy image to GKE]
    N --> O[CT: test deployed API]
    O --> J
    P[Cloud Run MLflow tracking server] --- D
    Q[Cloud SQL metadata backend] --- P
    R[Cloud Storage artifact store] --- P
```

See [docs/architecture.md](docs/architecture.md) for component responsibilities, data flow, and the security model.

## Implementation status

| Phase | Scope | Status |
|---|---|---|
| **0** | Shared NLTK preprocessing (`src/features/text_preprocessing.py`) used by training and the API; NLTK corpora downloaded and verified at Docker build time; unit-test job in CI; pinned FastAPI/Starlette/Uvicorn | ✅ Merged into `main` and deployed to GKE |
| **1** | `POST /analyze-video`: YouTube Data API v3 client, batch inference, analytics, TTL cache, safe error mapping | ✅ Merged into `main` (PR #2) and deployed to GKE |
| **2** | Manifest V3 Chrome side-panel extension in `chrome-extension/` | ✅ Merged into `main` (PR #2). Built and loaded locally. Manual tests 1–3 passed (public video, own channel, high-volume external video with the 1,000-comment cap, both sort orders, caching); Shorts, live streams and comments-disabled videos are still to be tested |
| **3** | Production exposure: HTTPS via a **GKE Ingress** (external Application Load Balancer) with a pre-shared certificate, YouTube key in Secret Manager, Google ID-token auth with an email allowlist, per-user rate limiting, extension sign-in | 🟢 **Live** at `https://sentiment-api.vipani.ai`. Unauthenticated requests are rejected (`401`); authorized users have signed in and analyzed videos through the extension. The automated unauthorized-user `403` test is not yet verified (see [Known limitations](#known-limitations)). Runbook: [docs/phase3-deployment.md](docs/phase3-deployment.md) |
| **4** | Model validation on real YouTube comments: labelled evaluation set versioned with DVC, metrics in MLflow, error analysis (emoji, slang, Hinglish, non-Latin text, sarcasm), retraining decision | ⏳ Upcoming |

### Phase 2 manual test plan

Passed so far: a public video, a video from the developer's own channel, and a high-volume external video (1,000-comment cap, both sort orders, caching). Remaining: Shorts, live streams, comments disabled, videos with very few comments, navigating between videos with the panel open, and the backend-down error. The checklist is in [docs/chrome-extension.md](docs/chrome-extension.md#manual-test-checklist).

## Local backend setup

Requirements: Python 3.11 (the version used in CI and the Docker image), access to the MLflow tracking server, and a YouTube Data API v3 key.

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt   # API dependencies plus pytest

# NLTK corpora used by the shared preprocessing (the API checks for them at startup)
export NLTK_DATA="$HOME/nltk_data"
python -m nltk.downloader -d "$NLTK_DATA" stopwords wordnet
```

Create a `.env` file in the project root. It is ignored by git (`.gitignore` ignores `.env` and `.env.*`), so never commit it. The API loads it at startup:

```dotenv
# MLflow (required: the API loads youtube-sentiment-linear-svm@candidate at startup)
MLFLOW_TRACKING_URI=<your MLflow tracking server URL>
MLFLOW_WORKSPACE=<your MLflow workspace>
MLFLOW_TRACKING_USERNAME=<username>
MLFLOW_TRACKING_PASSWORD=<password>

# YouTube Data API v3 (required for /analyze-video only)
YOUTUBE_API_KEY=<your key>

# Authentication. The API refuses to start in the default "google" mode
# unless AUTH_AUDIENCES and AUTH_ALLOWED_EMAILS are set. For local
# development on localhost only, turn it off:
AUTH_MODE=disabled
# AUTH_MODE=google
# AUTH_AUDIENCES=<oauth-client-id>.apps.googleusercontent.com
# AUTH_ALLOWED_EMAILS=<you@example.com>

# Optional
# ANALYZE_CACHE_TTL_SECONDS=900   # 0 disables the /analyze-video cache
# ANALYZE_CACHE_MAX_ENTRIES=256
# ANALYZE_RATE_LIMIT_PER_HOUR=30  # new (cache-miss) analyses per user; 0 disables
# YOUTUBE_API_KEY_FILE=           # read the key from a file instead (used in GKE)
# CORS_ORIGINS=                   # comma-separated explicit origins; not needed by the extension
```

The model artifacts may also need Google Cloud credentials to download from the MLflow artifact store, depending on your setup.

Start the API:

```bash
uvicorn api.main:app --host 127.0.0.1 --port 8000
```

Check that the model loaded:

```bash
curl -s http://localhost:8000/health
curl -s http://localhost:8000/model-info
```

The API fails at startup if `MLFLOW_TRACKING_URI` or `MLFLOW_WORKSPACE` is missing, if the NLTK corpora are not installed, or if `AUTH_MODE=google` (the default) is missing its audiences or allowlist. If the YouTube key is missing, the API still starts, but `/analyze-video` returns `503 youtube_api_not_configured`.

## API endpoints

| Method | Endpoint | Auth | Purpose |
|---|---|---|---|
| `GET` | `/health` | Open | `{"status":"healthy","model_loaded":true}`, or `503` if the model is not loaded |
| `GET` | `/model-info` | Required | Model name, alias (`candidate`), resolved version, framework, algorithm |
| `POST` | `/predict` | Required | Sentiment for a single text |
| `POST` | `/analyze-video` | Required | Fetch up to 1,000 top-level comments for a video and return sentiment analytics |

"Required" means `Authorization: Bearer <Google ID token>` for an allowlisted account when `AUTH_MODE=google`. Missing or invalid tokens get `401`, accounts not on the allowlist get `403`. With `AUTH_MODE=disabled` (local development only) no header is needed. Examples below assume local development.

### `POST /predict`

```bash
curl -s -X POST http://localhost:8000/predict \
  -H "Content-Type: application/json" \
  -d '{"text":"This video is excellent and very informative"}'
```

```json
{
  "text": "This video is excellent and very informative",
  "sentiment": "Positive",
  "sentiment_label": 1,
  "model_name": "youtube-sentiment-linear-svm",
  "model_version": "4"
}
```

The model version changes as new versions are registered under the `candidate` alias.

### `POST /analyze-video`

Request:

```json
{ "video_id": "dQw4w9WgXcQ", "order": "time" }
```

- `video_id`: exactly 11 characters from `[A-Za-z0-9_-]`
- `order`: `"relevance"` (default) or `"time"`

Response (`200`, abridged, illustrative values):

```json
{
  "video_id": "dQw4w9WgXcQ",
  "order": "time",
  "status": "ok",
  "cached": false,
  "model_name": "youtube-sentiment-linear-svm",
  "model_version": "4",
  "total_comments": 132,
  "comment_cap": 1000,
  "truncated": false,
  "sentiment": {
    "counts": {"Positive": 46, "Negative": 8, "Neutral": 78},
    "percentages": {"Positive": 34.85, "Negative": 6.06, "Neutral": 59.09},
    "scored_comments": 132,
    "unscored_comments": 0,
    "net_score": 28.79
  },
  "trends": {"granularity": "month", "points": [
    {"period": "2026-11", "total": 20, "counts": {"Positive": 7, "Negative": 2, "Neutral": 11}, "net_score": 25.0}
  ]},
  "top_comments": [{"comment_id": "...", "text": "...", "like_count": 12, "reply_count": 1, "published_at": "...", "sentiment": "Positive"}],
  "engagement": {"total_likes": 300, "total_replies": 40, "avg_likes_per_comment": 2.27, "avg_replies_per_comment": 0.3, "comments_with_replies": 25}
}
```

If the video has comments turned off, the API returns `200` with `"status": "comments_disabled"` and `sentiment`, `trends` and `engagement` set to `null`.

Errors:

| HTTP | `detail.error` | Meaning |
|---|---|---|
| 401 | `unauthenticated` | Missing, invalid or expired Google ID token |
| 403 | `forbidden` | Signed-in account is not on the allowlist |
| 404 | `video_not_found` | Video does not exist or is not accessible |
| 422 | *(FastAPI validation)* | Invalid `video_id` or `order` (checked after authentication) |
| 429 | `rate_limited` | More than 30 new (uncached) analyses in the last hour for this user; see `Retry-After` |
| 500 | *(plain message)* | Preprocessing or batch prediction failed |
| 502 | `youtube_access_denied` | YouTube refused access to the comments |
| 502 | `youtube_unavailable` | Network error or YouTube 5xx |
| 502 | `youtube_upstream_error` | Unexpected YouTube response |
| 503 | `youtube_api_not_configured` | `YOUTUBE_API_KEY` is not set on the server |
| 503 | `youtube_quota_exceeded` | YouTube API quota or rate limit reached |
| 503 | *(plain message)* | Model not loaded |
| 504 | `youtube_timeout` | YouTube did not respond within 10 s |

YouTube errors have the shape `{"detail": {"error": "<code>", "message": "<fixed safe text>"}}`. Upstream response bodies, URLs and the API key are never returned to the caller.

The full contract, including how scores are calculated, is in [docs/api.md](docs/api.md).

## Chrome extension

The extension is in `chrome-extension/` (Manifest V3, version 2.1.0, Chrome 116 or later). The older `yt-chrome-plugin-frontend/` is a legacy frontend and is not part of this work.

Load it unpacked:

1. Start the backend on `http://localhost:8000` (see above). With the default `BACKEND = "local"`, the extension sends no token, so run the local API with `AUTH_MODE=disabled`.
2. Open `chrome://extensions` and turn on **Developer mode**.
3. Click **Load unpacked** and select the `chrome-extension/` folder.
4. Open a YouTube video, then click the extension's toolbar icon to open the side panel.
5. Choose a sort order (**Top (relevance)** or **Newest (time)**) and click **Analyze comments**.

After editing extension files, click the reload icon on the extension card in `chrome://extensions` and reopen the side panel. To debug the panel, right-click inside it and choose **Inspect**.

`chrome-extension/config.js` selects the backend: `BACKEND = "local"` (`http://localhost:8000`, no sign-in) or `"production"` (the GKE HTTPS endpoint, Google sign-in required). With sign-in on, the panel shows **Sign in with Google**. The fixed `key` in `manifest.json` gives the extension the same ID on every machine, which the OAuth redirect URL depends on. Every backend URL must also be in `host_permissions`.

Design, permissions and the manual test checklist are in [docs/chrome-extension.md](docs/chrome-extension.md).

## Running the tests

```bash
# All Python tests (API, YouTube client, analytics, CORS, preprocessing, extension checks)
python -m pytest -q

# Extension unit tests only (Node.js 18+; pytest also runs these when node is on PATH)
node --test tests/extension/*.test.mjs
```

The tests mock MLflow and the YouTube API, so they need no network access or credentials. They do need the NLTK corpora (see [Local backend setup](#local-backend-setup)).

| Test file | Covers |
|---|---|
| `tests/test_text_preprocessing.py` | Shared NLTK preprocessing |
| `tests/test_api_predict.py` | `/health`, `/model-info`, `/predict` |
| `tests/test_youtube_client.py` | Pagination, 1,000-comment cap, error mapping, key handling |
| `tests/test_analyze_video.py` | `/analyze-video` responses, analytics, caching |
| `tests/test_cors.py` | `CORS_ORIGINS` parsing and middleware |
| `tests/test_auth.py` | Auth settings, ID token checks, allowlist, 401/403 on endpoints |
| `tests/test_rate_limit.py` | Sliding-window limiter, 429 on `/analyze-video`, cache hits not counted |
| `tests/test_chrome_extension.py` | Manifest, no `innerHTML`, no secrets; runs the Node tests |
| `tests/extension/*.test.mjs` | Video ID extraction, view-model formatting and error copy, sign-in helpers |

## ML pipeline and model management

The dataset contains English and multilingual Reddit comments with three labels: `-1` Negative, `0` Neutral, `1` Positive.

| Split | Records |
|---|---:|
| Training | 29,434 |
| Testing | 7,359 |
| **Total** | **36,793** |

The deployed model is a scikit-learn `LinearSVC` on TF-IDF features. Feature extraction and the classifier are packaged together in one MLflow model, so inference uses the same transformation as evaluation. Text cleaning (`src/features/text_preprocessing.py`) is shared between the training pipeline and the API. Evaluation reports per-class precision, recall and F1, plus accuracy, macro F1 and weighted F1. Macro F1 is the main metric because there are three classes.

DVC tracks the five pipeline stages — data ingestion, preprocessing, model building, model evaluation, and model registration (see [docs/ml-pipeline.md](docs/ml-pipeline.md) for inputs, outputs and parameters):

```bash
dvc repro    # reproduce the pipeline
dvc status   # check whether stages are up to date
dvc push     # push tracked data and outputs to the GCS remote
```

MLflow (Cloud Run tracking server, Cloud SQL metadata store, Cloud Storage artifacts) tracks experiments and holds the model registry. The API loads `models:/youtube-sentiment-linear-svm@candidate` at startup and reports the version it resolved.

## GKE deployment and CI/CD/CT

The API runs on GKE Autopilot. Manifests are in `k8s/`:

- `deployment.yaml`: Deployment `sentiment-api`, port 8000, health probes, config from the ConfigMap `sentiment-api-config` and the Secret `sentiment-api-secret`
- `service.yaml`: ClusterIP Service `sentiment-api-service` (port 80 → 8000)
- `hpa.yaml`: Horizontal Pod Autoscaler (1–2 replicas, CPU and memory targets)
- **Phase 3 (production exposure):** `ingress.yaml` (GKE Ingress, `gce` class; static IP `sentiment-api-ip`, pre-shared certificate `sentiment-api-cert`, four exact API paths only), `frontendconfig.yaml` (HTTP→HTTPS 301 redirect), `backendconfig.yaml` (90 s timeout, `/health:8000` health check, access logging), `secretproviderclass.yaml` (YouTube key from Secret Manager)

The Service stays ClusterIP; the load balancer reaches the pods through container-native network endpoint groups (NEGs). The earlier GKE Gateway API manifests (`gateway.yaml`, `httproute.yaml`, `healthcheckpolicy.yaml`, `backendpolicy.yaml`) are retained for history but are **no longer the active deployment path**. See [docs/phase3-deployment.md](docs/phase3-deployment.md).

`.github/workflows/mlops-cicd-ct.yaml` runs on pull requests to `main` and on pushes to `main`:

1. **CI: Validate and Build**: installs API dependencies, byte-compiles `api/`, builds the Docker image.
2. **Tests: Unit tests**: installs dev dependencies and NLTK corpora, runs `pytest` (including the Node extension tests). CD waits for this job.
3. **CD: Deploy to GKE** (pushes to `main` only): authenticates with Workload Identity Federation, pushes a commit-SHA-tagged image to Artifact Registry, applies the manifests, then applies the Deployment with the new image already set, and waits for the rollout.
4. **CT: Test Deployed API**: mints a short-lived ID token for the deploy service account and runs a temporary curl Pod in the cluster. It checks that `/health` is open, that protected endpoints return 401 without a token, and that with the token `/model-info` returns 200, an invalid `/analyze-video` ID returns 422, and `/predict` returns a positive result. The token reaches the Pod on stdin, never in its spec.

The Docker build downloads the NLTK `stopwords` and `wordnet` corpora, checks the 198-word stopword list against a SHA-256 fingerprint and checks that WordNet is version 3.0. The build fails if either check fails.

## Repository structure

```text
YouTube-Sentiment-Insights/
├── .github/workflows/mlops-cicd-ct.yaml   # CI, tests, CD, CT
├── api/
│   ├── main.py             # FastAPI app: /health, /model-info, /predict, /analyze-video
│   ├── schemas.py          # Pydantic request/response models
│   ├── youtube_client.py   # YouTube Data API v3 client (httpx, async)
│   ├── analytics.py        # Batch scoring, aggregation, TTL cache
│   ├── auth.py             # Google ID token verification + email allowlist
│   └── rate_limit.py       # Per-user sliding-window limit
├── chrome-extension/       # Manifest V3 side-panel extension (current)
│   ├── manifest.json
│   ├── background.js       # Service worker: opens the panel, tracks tab/video changes
│   ├── video-id.js         # URL → video ID
│   ├── sidepanel.html / sidepanel.css / sidepanel.js
│   ├── view-model.js       # DOM-free formatting and error mapping
│   ├── auth.js / auth-utils.js   # Google sign-in (launchWebAuthFlow) and token helpers
│   ├── config.js           # Backend selection, OAuth client ID, request timeout
│   └── vendor/chartjs/     # Chart.js 4 (vendored; MV3 forbids remote scripts)
├── docs/
│   ├── architecture.md
│   ├── api.md
│   ├── chrome-extension.md
│   ├── phase3-deployment.md
│   └── troubleshooting/
├── infrastructure/mlflow-server/
├── k8s/                    # deployment, service, hpa + ingress, frontend/backend config, secret provider (and retained legacy gateway manifests)
├── notebooks/              # EDA, preprocessing, BoW/TF-IDF, classification, MLflow
├── src/
│   ├── data/               # Ingestion and preprocessing stages
│   ├── features/text_preprocessing.py   # Shared NLTK preprocessing
│   └── model/              # Building, evaluation, registration
├── tests/                  # pytest suite + tests/extension/*.test.mjs
├── yt-chrome-plugin-frontend/   # Legacy frontend (unchanged)
├── Dockerfile
├── dvc.yaml / dvc.lock / params.yaml
├── requirements.txt / requirements-api.txt / requirements-dev.txt
└── pytest.ini
```

## Security notes

- The YouTube API key exists only on the backend: in GKE it is mounted from Secret Manager (`YOUTUBE_API_KEY_FILE`), locally it comes from `.env`. It is sent in the `X-Goog-Api-Key` header (never in a URL), and never logged or returned in responses.
- Protected endpoints require a Google ID token: signature, expiry, issuer and audience are verified with `google-auth`, the email must be verified and on the allowlist. Authentication fails closed: in `google` mode the API won't start without its audiences and allowlist.
- Each signed-in user can start at most 30 new (cache-miss) analyses per hour. This application-level limit (`api/rate_limit.py`) is the only abuse protection; **no Cloud Armor policy** is configured.
- Only `/health`, `/model-info`, `/predict` and `/analyze-video` are routed publicly, each as an exact path; any other path (including `/docs` and `/openapi.json`) returns `404` at the load balancer.
- The extension contains no keys or credentials; its ID token lives in `chrome.storage.session` (memory only). It renders all API data with `textContent` and created elements; there is no `innerHTML`.
- Keep `.env`, credentials, local DVC configuration, Kubernetes secret values, extension signing keys (`*.pem`) and packaged builds (`*.zip`, `*.crx`) out of source control. Allowlisted emails live only in the cluster ConfigMap.
- GitHub Actions authenticates to Google Cloud with Workload Identity Federation, so no service-account key is stored.

A fuller treatment is in [docs/security.md](docs/security.md).

## Known limitations

- **Unauthorized-user `403` not independently verified.** Protected endpoints correctly reject unauthenticated and invalid-token requests (`401`), verified in-cluster and over the public endpoint. The complementary case — a *valid* Google ID token for an email **not** on the allowlist receiving `403` — is covered by unit tests (`tests/test_auth.py`) but has **not** been reproduced as an end-to-end test against the live API, because minting a real Google ID token for an unlisted identity requires IAM permissions not currently granted. Treat live `403` enforcement as designed-and-unit-tested, not yet end-to-end verified.
- **Extension manual testing is partial.** Authorized users have signed in and successfully analyzed videos through the extension. Several scenarios remain unverified: Shorts, live streams, comments-disabled videos, very-low-comment videos, navigating between videos with the panel open, and the backend-down error (see [docs/chrome-extension.md](docs/chrome-extension.md#manual-test-checklist)).
- **Model trained on Reddit data.** Performance on real YouTube comments (emoji, slang, Hinglish, non-Latin text, sarcasm) is the subject of Phase 4 and is not yet measured.
- **Per-pod state.** The rate-limit counter and the result cache live in each pod's memory, so with two replicas the effective per-user ceiling can be up to double, and both reset on pod restart.
- **OAuth app in Testing mode.** The Google OAuth consent screen is in *Testing*, so only configured test users can sign in (max 100), and consent re-prompts periodically.

## Further documentation

- [docs/README.md](docs/README.md): documentation index
- [docs/architecture.md](docs/architecture.md): components, data flow, security model
- [docs/api.md](docs/api.md): API contract and analytics definitions
- [docs/development.md](docs/development.md): local development, environment variables, running the pipeline and tests
- [docs/ml-pipeline.md](docs/ml-pipeline.md): the five DVC stages, parameters, and MLflow model tracking
- [docs/chrome-extension.md](docs/chrome-extension.md): extension design, permissions, sign-in, manual testing
- [docs/user-onboarding.md](docs/user-onboarding.md): adding a user to the OAuth test users and the email allowlist
- [docs/security.md](docs/security.md): secrets, authentication, authorization, and abuse protection
- [docs/phase3-deployment.md](docs/phase3-deployment.md): production HTTPS (GKE Ingress) runbook
- [docs/troubleshooting/](docs/troubleshooting/): MLflow authentication and Cloud Run deployment notes
