import os
import re
from contextlib import asynccontextmanager
from pathlib import Path

import mlflow
import pandas as pd
from dotenv import load_dotenv
from fastapi import Depends, FastAPI, HTTPException
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware
from mlflow.tracking import MlflowClient

from api import auth
from api.analytics import TTLCache, analyze_comments
from api.auth import AuthenticatedUser, TokenVerifier, load_auth_settings, require_user
from api.rate_limit import SlidingWindowRateLimiter
from api.schemas import (
    AnalyzeVideoRequest,
    AnalyzeVideoResponse,
    PredictionRequest,
    PredictionResponse,
)
from api.youtube_client import (
    MAX_COMMENTS,
    YouTubeAPIError,
    YouTubeClient,
    get_youtube_api_key,
)
from src.features.text_preprocessing import (
    ensure_nltk_resources,
    preprocess_comment,
)


# Load environment variables from the project root
PROJECT_ROOT = Path(__file__).resolve().parents[1]
load_dotenv(PROJECT_ROOT / ".env")

MODEL_NAME = "youtube-sentiment-linear-svm"
MODEL_ALIAS = "candidate"

SENTIMENT_MAP = {
    -1: "Negative",
    0: "Neutral",
    1: "Positive",
}

model = None
model_version = None

ANALYZE_CACHE_TTL_SECONDS = float(os.getenv("ANALYZE_CACHE_TTL_SECONDS", "900"))
ANALYZE_CACHE_MAX_ENTRIES = int(os.getenv("ANALYZE_CACHE_MAX_ENTRIES", "256"))

# In-memory, per-process cache of /analyze-video results keyed by (video_id, order)
analysis_cache = TTLCache(
    ttl_seconds=ANALYZE_CACHE_TTL_SECONDS,
    max_entries=ANALYZE_CACHE_MAX_ENTRIES,
)

# Per-user cap on cache-miss analyses (each one spends YouTube API quota).
ANALYZE_RATE_LIMIT_PER_HOUR = int(os.getenv("ANALYZE_RATE_LIMIT_PER_HOUR", "30"))
analysis_rate_limiter = SlidingWindowRateLimiter(
    limit=ANALYZE_RATE_LIMIT_PER_HOUR,
    window_seconds=3600,
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    global model, model_version

    # Fail fast if the NLTK corpora used for preprocessing are missing.
    # They are installed at image build time; nothing is downloaded here.
    ensure_nltk_resources()

    # Fail fast (closed) if authentication is misconfigured.
    auth.verifier = TokenVerifier(load_auth_settings())
    print(f"Authentication mode: {auth.verifier.settings.mode}")

    tracking_uri = os.getenv("MLFLOW_TRACKING_URI")
    workspace = os.getenv("MLFLOW_WORKSPACE")

    if not tracking_uri or not workspace:
        raise RuntimeError("MLflow tracking URI or workspace is missing.")

    mlflow.set_tracking_uri(tracking_uri)
    mlflow.set_registry_uri(tracking_uri)
    mlflow.set_workspace(workspace)

    client = MlflowClient()

    # Resolve the current model version behind the candidate alias
    version_info = client.get_model_version_by_alias(
        name=MODEL_NAME,
        alias=MODEL_ALIAS
    )

    model_version = str(version_info.version)

    model_uri = f"models:/{MODEL_NAME}@{MODEL_ALIAS}"

    # Load the registered model once during application startup
    model = mlflow.pyfunc.load_model(model_uri)

    print(
        f"Loaded model: {MODEL_NAME}, "
        f"version: {model_version}, alias: {MODEL_ALIAS}"
    )

    yield

    model = None
    model_version = None
    auth.verifier = None


app = FastAPI(
    title="YouTube Sentiment Insights API",
    description="Sentiment prediction API powered by an MLflow-registered model.",
    version="1.0.0",
    lifespan=lifespan
)

# Optional CORS. Off unless CORS_ORIGINS lists explicit origins (comma
# separated), e.g. "chrome-extension://<extension-id>,http://localhost:3000".
# The Chrome extension does not need this: extension pages with a matching
# host permission are exempt from CORS. Wildcards are rejected.
_ORIGIN_PATTERN = re.compile(r"^(https?|chrome-extension)://[^/\s*]+$")


def parse_cors_origins(value):
    origins = []
    for raw in (value or "").split(","):
        origin = raw.strip().rstrip("/")
        if not origin:
            continue
        if "*" in origin:
            raise ValueError(
                "CORS_ORIGINS must list explicit origins; wildcards are not allowed."
            )
        if not _ORIGIN_PATTERN.match(origin):
            raise ValueError(f"Invalid origin in CORS_ORIGINS: {origin!r}")
        origins.append(origin)
    return origins


def configure_cors(application, origins):
    if not origins:
        return
    application.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_methods=["GET", "POST"],
        allow_headers=["Authorization", "Content-Type"],
        allow_credentials=False,
        max_age=600,
    )


configure_cors(app, parse_cors_origins(os.getenv("CORS_ORIGINS")))


@app.get("/health")
def health_check():
    if model is None:
        raise HTTPException(
            status_code=503,
            detail="Model is not loaded."
        )

    return {
        "status": "healthy",
        "model_loaded": True
    }


@app.get("/model-info")
def get_model_info(user: AuthenticatedUser = Depends(require_user)):
    if model is None:
        raise HTTPException(
            status_code=503,
            detail="Model is not loaded."
        )

    return {
        "model_name": MODEL_NAME,
        "model_alias": MODEL_ALIAS,
        "model_version": model_version,
        "framework": "MLflow",
        "algorithm": "LinearSVC"
    }


@app.post("/predict", response_model=PredictionResponse)
def predict_sentiment(
    request: PredictionRequest,
    user: AuthenticatedUser = Depends(require_user),
):
    if model is None:
        raise HTTPException(
            status_code=503,
            detail="Model is not loaded."
        )

    try:
        # Apply the same preprocessing used to build the training data
        clean_text = preprocess_comment(request.text)

        input_data = pd.DataFrame({
            "clean_comment": [clean_text]
        })

        prediction = int(model.predict(input_data)[0])

        return PredictionResponse(
            text=request.text,
            sentiment=SENTIMENT_MAP.get(prediction, "Unknown"),
            sentiment_label=prediction,
            model_name=MODEL_NAME,
            model_version=model_version
        )

    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail=f"Prediction failed: {str(exc)}"
        ) from exc


async def get_youtube_client():
    """Provide a YouTube client configured from the environment."""
    async with YouTubeClient(api_key=get_youtube_api_key()) as client:
        yield client


@app.post("/analyze-video", response_model=AnalyzeVideoResponse)
async def analyze_video(
    request: AnalyzeVideoRequest,
    user: AuthenticatedUser = Depends(require_user),
    youtube: YouTubeClient = Depends(get_youtube_client),
):
    if model is None:
        raise HTTPException(
            status_code=503,
            detail="Model is not loaded."
        )

    cache_key = (request.video_id, request.order)
    cached = analysis_cache.get(cache_key)
    if cached is not None:
        return cached.model_copy(update={"cached": True})

    # Only cache misses count: they are what spend YouTube API quota.
    retry_after = analysis_rate_limiter.acquire(user.email)
    if retry_after:
        raise HTTPException(
            status_code=429,
            detail={
                "error": "rate_limited",
                "message": (
                    f"Limit of {analysis_rate_limiter.limit} new video analyses "
                    "per hour reached. Cached results are still available."
                ),
            },
            headers={"Retry-After": str(int(retry_after))},
        )

    try:
        result = await youtube.fetch_comments(
            request.video_id, order=request.order
        )
    except YouTubeAPIError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail={"error": exc.code, "message": exc.message},
        ) from None

    base = {
        "video_id": request.video_id,
        "order": request.order,
        "model_name": MODEL_NAME,
        "model_version": model_version,
        "comment_cap": MAX_COMMENTS,
    }

    if result.status == "comments_disabled":
        response = AnalyzeVideoResponse(status="comments_disabled", **base)
    else:
        try:
            # Preprocessing and batch prediction are CPU-bound
            analytics = await run_in_threadpool(
                analyze_comments, result.comments, model
            )
        except Exception as exc:
            raise HTTPException(
                status_code=500,
                detail="Sentiment analysis failed."
            ) from exc

        response = AnalyzeVideoResponse(
            status="ok",
            truncated=result.truncated,
            **base,
            **analytics,
        )

    analysis_cache.set(cache_key, response)
    return response
