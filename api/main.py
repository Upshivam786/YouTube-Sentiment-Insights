import os
from contextlib import asynccontextmanager
from pathlib import Path

import mlflow
import pandas as pd
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from mlflow.tracking import MlflowClient

from api.schemas import PredictionRequest, PredictionResponse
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


@asynccontextmanager
async def lifespan(app: FastAPI):
    global model, model_version

    # Fail fast if the NLTK corpora used for preprocessing are missing.
    # They are installed at image build time; nothing is downloaded here.
    ensure_nltk_resources()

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


app = FastAPI(
    title="YouTube Sentiment Insights API",
    description="Sentiment prediction API powered by an MLflow-registered model.",
    version="1.0.0",
    lifespan=lifespan
)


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
def get_model_info():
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
def predict_sentiment(request: PredictionRequest):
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
