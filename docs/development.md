# Development

How to run the backend, the ML pipeline and the tests locally. For the API contract see [api.md](api.md); for the pipeline internals see [ml-pipeline.md](ml-pipeline.md).

## Prerequisites

- **Python 3.11** — the version used in CI and in the Docker image.
- **Node.js 18+** — only to run the Chrome extension unit tests directly (`pytest` also runs them when `node` is on `PATH`).
- Access to the **MLflow tracking server** (the API loads the model from the registry at startup).
- A **YouTube Data API v3** key — required only for `/analyze-video`.

## Set up a virtual environment

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt   # API runtime dependencies + pytest
```

`requirements-dev.txt` includes `requirements-api.txt` (the API runtime: MLflow, FastAPI, scikit-learn, NLTK, httpx, `google-auth`, …) and adds `pytest`. Use `requirements.txt` only when working on the full training pipeline.

## NLTK corpora

The shared preprocessing (`src/features/text_preprocessing.py`) needs the `stopwords` and `wordnet` corpora, and the API checks for them at startup:

```bash
export NLTK_DATA="$HOME/nltk_data"
python -m nltk.downloader -d "$NLTK_DATA" stopwords wordnet
```

## Environment variables (`.env`)

Create a `.env` file in the project root. It is git-ignored (`.gitignore` covers `.env` and `.env.*`), so **never commit it**. The API loads it at startup.

| Variable | Required | Purpose |
|---|---|---|
| `MLFLOW_TRACKING_URI` | Yes | MLflow tracking server URL |
| `MLFLOW_WORKSPACE` | Yes | MLflow workspace |
| `MLFLOW_TRACKING_USERNAME` | If the server requires auth | MLflow basic-auth username |
| `MLFLOW_TRACKING_PASSWORD` | If the server requires auth | MLflow basic-auth password |
| `YOUTUBE_API_KEY` | For `/analyze-video` | YouTube Data API v3 key (backend only) |
| `YOUTUBE_API_KEY_FILE` | Optional | Read the key from a file instead (used in GKE via Secret Manager) |
| `AUTH_MODE` | Default `google` | `disabled` turns authentication off — **local development only** |
| `AUTH_AUDIENCES` | In `google` mode | Comma-separated accepted token audiences |
| `AUTH_ALLOWED_EMAILS` | In `google` mode | Comma-separated allowlisted emails |
| `ANALYZE_CACHE_TTL_SECONDS` | Optional (`900`) | Cache entry lifetime; `0` disables the cache |
| `ANALYZE_CACHE_MAX_ENTRIES` | Optional (`256`) | Max cached analyses (LRU eviction) |
| `ANALYZE_RATE_LIMIT_PER_HOUR` | Optional (`30`) | New (cache-miss) analyses per user per hour; `0` disables |
| `CORS_ORIGINS` | Optional | Explicit comma-separated origins; not needed by the extension |

Example for local development (authentication off — never use `disabled` on a public endpoint):

```dotenv
MLFLOW_TRACKING_URI=<your MLflow tracking server URL>
MLFLOW_WORKSPACE=<your MLflow workspace>
MLFLOW_TRACKING_USERNAME=<username>
MLFLOW_TRACKING_PASSWORD=<password>
YOUTUBE_API_KEY=<your key>
AUTH_MODE=disabled
```

To exercise authentication locally, set `AUTH_MODE=google` and supply `AUTH_AUDIENCES` and `AUTH_ALLOWED_EMAILS`; the API refuses to start in `google` mode without both.

## Run the API

```bash
uvicorn api.main:app --host 127.0.0.1 --port 8000
```

Confirm the model loaded:

```bash
curl -s http://localhost:8000/health      # {"status":"healthy","model_loaded":true}
curl -s http://localhost:8000/model-info  # requires auth unless AUTH_MODE=disabled
```

The API fails at startup if `MLFLOW_TRACKING_URI` or `MLFLOW_WORKSPACE` is missing, if the NLTK corpora are not installed, or if `AUTH_MODE=google` is missing its audiences or allowlist. If the YouTube key is missing the API still starts, but `/analyze-video` returns `503 youtube_api_not_configured`.

## Run the ML pipeline

The pipeline is defined in `dvc.yaml` with parameters in `params.yaml`. See [ml-pipeline.md](ml-pipeline.md) for each stage.

```bash
dvc repro    # reproduce any out-of-date stages
dvc status   # show which stages are stale
dvc push     # upload tracked data and outputs to the GCS remote
```

## Run the tests

```bash
# All Python tests (API, YouTube client, analytics, CORS, auth, rate limit, preprocessing, extension checks)
python -m pytest -q

# Chrome extension unit tests only (Node.js 18+)
node --test tests/extension/*.test.mjs
```

The tests mock MLflow and the YouTube API, so they need no network access or credentials — but they do need the NLTK corpora installed (above).

| Test file | Covers |
|---|---|
| `tests/test_text_preprocessing.py` | Shared NLTK preprocessing |
| `tests/test_api_predict.py` | `/health`, `/model-info`, `/predict` |
| `tests/test_youtube_client.py` | Pagination, 1,000-comment cap, error mapping, key handling |
| `tests/test_analyze_video.py` | `/analyze-video` responses, analytics, caching |
| `tests/test_cors.py` | `CORS_ORIGINS` parsing and middleware |
| `tests/test_auth.py` | Auth settings, ID-token checks, allowlist, `401`/`403` on endpoints |
| `tests/test_rate_limit.py` | Sliding-window limiter, `429` on `/analyze-video`, cache hits not counted |
| `tests/test_chrome_extension.py` | Manifest, no `innerHTML`, no secrets; runs the Node tests |
| `tests/extension/*.test.mjs` | Video-ID extraction, view-model formatting and error copy, sign-in helpers |

> **Automated vs manual.** The table above is the *automated* suite (unit/integration level, fully mocked). End-to-end behaviour of the Chrome extension against a real backend is checked by the **manual** checklist in [chrome-extension.md](chrome-extension.md#manual-test-checklist) and is only partially complete.

## Docker build (optional, local)

```bash
docker build -t youtube-sentiment-api:dev .
```

The build downloads the NLTK `stopwords` and `wordnet` corpora, verifies the 198-word stopword list against a SHA-256 fingerprint, and checks that WordNet is version 3.0; it fails if either check fails. The model is **not** baked into the image — it is loaded from the MLflow registry at container start.
