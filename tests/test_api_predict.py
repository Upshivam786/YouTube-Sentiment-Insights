"""Tests for the FastAPI /predict endpoint with shared preprocessing.

A stub replaces the MLflow model, and the application lifespan (which loads
the model from the MLflow registry) is not run, so no MLflow, GCP, Kubernetes
or network access is needed.
"""

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

import api.main as api_main
from src.features.text_preprocessing import NLTKResourceError, preprocess_comment

RESPONSE_FIELDS = {"text", "sentiment", "sentiment_label", "model_name", "model_version"}


class StubModel:
    """Records model inputs and returns a fixed label."""

    def __init__(self, label=1):
        self.label = label
        self.inputs = []

    def predict(self, data):
        self.inputs.append(data.copy())
        return np.array([self.label])


@pytest.fixture
def stub_model(monkeypatch):
    model = StubModel()
    monkeypatch.setattr(api_main, "model", model)
    monkeypatch.setattr(api_main, "model_version", "test-version")
    return model


@pytest.fixture
def client():
    # Not used as a context manager, so the MLflow-loading lifespan does not run.
    return TestClient(api_main.app)


def test_predict_passes_preprocessed_text_to_model(client, stub_model):
    text = "This video is NOT good!!"

    response = client.post("/predict", json={"text": text})

    assert response.status_code == 200
    assert len(stub_model.inputs) == 1

    model_input = stub_model.inputs[0]
    assert isinstance(model_input, pd.DataFrame)
    assert list(model_input.columns) == ["clean_comment"]
    assert model_input["clean_comment"].tolist() == [preprocess_comment(text)]
    assert model_input["clean_comment"].tolist() == ["video not good!!"]


def test_response_preserves_original_text_and_format(client, stub_model):
    text = "I LOVE THIS!!! 10/10 would watch again"

    response = client.post("/predict", json={"text": text})

    assert response.status_code == 200
    body = response.json()
    assert set(body) == RESPONSE_FIELDS
    assert body == {
        "text": text,
        "sentiment": "Positive",
        "sentiment_label": 1,
        "model_name": "youtube-sentiment-linear-svm",
        "model_version": "test-version",
    }
    # The model saw the cleaned text, not the original.
    assert stub_model.inputs[0]["clean_comment"].tolist() == [
        "love this!!! 1010 would watch"
    ]


def test_response_text_keeps_existing_strip_behaviour(client, stub_model):
    # The existing request schema strips surrounding whitespace; unchanged.
    response = client.post("/predict", json={"text": "  Great video  "})

    assert response.status_code == 200
    assert response.json()["text"] == "Great video"


@pytest.mark.parametrize(
    "label, sentiment",
    [(-1, "Negative"), (0, "Neutral"), (1, "Positive")],
)
def test_sentiment_label_mapping(client, stub_model, label, sentiment):
    stub_model.label = label

    response = client.post("/predict", json={"text": "some comment"})

    assert response.status_code == 200
    assert response.json()["sentiment"] == sentiment
    assert response.json()["sentiment_label"] == label


@pytest.mark.parametrize("text", ["   ", "\n\t ", ""])
def test_whitespace_only_input_returns_422(client, stub_model, text):
    response = client.post("/predict", json={"text": text})

    assert response.status_code == 422
    assert stub_model.inputs == []


@pytest.mark.parametrize("text", ["😍🔥", "यह वीडियो अच्छा है", "the a an"])
def test_text_empty_after_preprocessing_is_still_predicted(client, stub_model, text):
    assert preprocess_comment(text) == ""

    response = client.post("/predict", json={"text": text})

    assert response.status_code == 200
    assert response.json()["text"] == text
    assert stub_model.inputs[0]["clean_comment"].tolist() == [""]


def test_predict_returns_503_when_model_not_loaded(client, monkeypatch):
    monkeypatch.setattr(api_main, "model", None)

    response = client.post("/predict", json={"text": "hello"})

    assert response.status_code == 503


def test_startup_verifies_nltk_resources_before_loading_model(monkeypatch):
    calls = []

    def missing_resources():
        calls.append("ensure_nltk_resources")
        raise NLTKResourceError("Missing required NLTK resources: wordnet")

    def mlflow_must_not_be_called(*args, **kwargs):
        raise AssertionError("MLflow was contacted before NLTK verification")

    monkeypatch.setattr(api_main, "ensure_nltk_resources", missing_resources)
    monkeypatch.setattr(api_main.mlflow, "set_tracking_uri", mlflow_must_not_be_called)
    monkeypatch.setattr(api_main, "MlflowClient", mlflow_must_not_be_called)

    with pytest.raises(NLTKResourceError):
        with TestClient(api_main.app):
            pass

    assert calls == ["ensure_nltk_resources"]
