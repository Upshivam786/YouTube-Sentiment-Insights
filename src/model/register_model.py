import json
import logging
import os
from pathlib import Path

import mlflow
from dotenv import load_dotenv
from mlflow import MlflowClient


# --------------------------------------------------
# Configuration
# --------------------------------------------------

PROJECT_ROOT = Path(__file__).resolve().parents[2]
load_dotenv(PROJECT_ROOT / ".env")

TRACKING_URI = os.getenv("MLFLOW_TRACKING_URI")
WORKSPACE = os.getenv("MLFLOW_WORKSPACE")

MODEL_INFO_PATH = PROJECT_ROOT / "experiment_info.json"
MODEL_ALIAS = "candidate"


# --------------------------------------------------
# Logging
# --------------------------------------------------

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s"
)

logger = logging.getLogger("model_registration")


# --------------------------------------------------
# Load model information
# --------------------------------------------------

def load_model_info(file_path: Path) -> dict:
    if not file_path.exists():
        raise FileNotFoundError(
            f"Model information file not found: {file_path}"
        )

    with open(file_path, "r") as file:
        model_info = json.load(file)

    logger.info("Model information loaded successfully.")
    return model_info


# --------------------------------------------------
# Register model
# --------------------------------------------------


def register_model(model_info: dict):

    model_name = model_info["model_name"]
    model_uri = model_info["model_uri"]

    if not model_uri:
        raise ValueError("model_uri is missing from experiment_info.json")

    logger.info("Registering model: %s", model_name)
    logger.info("Model URI: %s", model_uri)

    client = MlflowClient()

    # Check whether the same model URI is already registered.
    existing_versions = client.search_model_versions(
        filter_string=f"name = '{model_name}'"
    )

    registered_version = next(
        (
            version
            for version in existing_versions
            if version.source == model_uri
        ),
        None
    )

    if registered_version:
        logger.info(
            "Model URI already registered. Reusing version %s",
            registered_version.version
        )
    else:
        logger.info("New model URI detected. Creating model version.")

        registered_version = mlflow.register_model(
            model_uri=model_uri,
            name=model_name
        )

    # Assign candidate alias to the selected version.
    client.set_registered_model_alias(
        name=model_name,
        alias=MODEL_ALIAS,
        version=registered_version.version
    )

    logger.info(
        "Model registration completed: %s version %s",
        model_name,
        registered_version.version
    )

    logger.info(
        "Assigned alias '%s' to version %s",
        MODEL_ALIAS,
        registered_version.version
    )

    return registered_version



# --------------------------------------------------
# Main
# --------------------------------------------------

def main():

    if not TRACKING_URI:
        raise ValueError("MLFLOW_TRACKING_URI is missing from .env")

    if not WORKSPACE:
        raise ValueError("MLFLOW_WORKSPACE is missing from .env")

    mlflow.set_tracking_uri(TRACKING_URI)
    mlflow.set_registry_uri(TRACKING_URI)

    # Keep the workspace configuration consistent with tracking.
    os.environ["MLFLOW_WORKSPACE"] = WORKSPACE

    logger.info("MLflow tracking URI: %s", TRACKING_URI)
    logger.info("MLflow workspace: %s", WORKSPACE)

    model_info = load_model_info(MODEL_INFO_PATH)

    registered_version = register_model(model_info)

    print("\nModel registration completed.")
    print(f"Model name: {model_info['model_name']}")
    print(f"Model version: {registered_version.version}")
    print(f"Model alias: {MODEL_ALIAS}")


if __name__ == "__main__":
    try:
        main()
    except Exception:
        logger.exception("Model registration failed.")
        raise
