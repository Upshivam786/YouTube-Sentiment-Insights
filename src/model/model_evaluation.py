
import os
import json
import pickle
import logging

import mlflow
import mlflow.sklearn
import pandas as pd
import yaml
import matplotlib.pyplot as plt
import seaborn as sns

from dotenv import load_dotenv

from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.svm import LinearSVC
from sklearn.pipeline import Pipeline
from sklearn.compose import ColumnTransformer

from sklearn.metrics import (
    accuracy_score,
    precision_score,
    recall_score,
    f1_score,
    classification_report,
    confusion_matrix
)

from mlflow.models import infer_signature


# --------------------------------------------------
# Logging configuration
# --------------------------------------------------

logger = logging.getLogger("model_evaluation")
logger.setLevel(logging.INFO)

if not logger.handlers:
    handler = logging.StreamHandler()
    handler.setFormatter(
        logging.Formatter(
            "%(asctime)s - %(levelname)s - %(message)s"
        )
    )
    logger.addHandler(handler)


# --------------------------------------------------
# Utility functions
# --------------------------------------------------

def get_root_directory():
    """Return the project root directory."""
    return os.path.abspath(
        os.path.join(os.path.dirname(__file__), "../../")
    )


def load_params(path):
    """Load model configuration from params.yaml."""
    with open(path, "r") as file:
        return yaml.safe_load(file)


def load_data(path):
    """Load processed dataset and handle missing text."""
    df = pd.read_csv(path)
    df["clean_comment"] = df["clean_comment"].fillna("")
    return df


def save_pickle(obj, path):
    """Save Python object as pickle."""
    with open(path, "wb") as file:
        pickle.dump(obj, file)


# --------------------------------------------------
# Main pipeline
# --------------------------------------------------

def main():

    root_dir = get_root_directory()

    # Load environment configuration
    load_dotenv(os.path.join(root_dir, ".env"))

    tracking_uri = os.getenv("MLFLOW_TRACKING_URI")
    workspace = os.getenv("MLFLOW_WORKSPACE")
    experiment_name = os.getenv("MLFLOW_EXPERIMENT_NAME")

    if not all([tracking_uri, workspace, experiment_name]):
        raise ValueError(
            "Missing MLflow environment configuration."
        )

    # Configure MLflow
    mlflow.set_tracking_uri(tracking_uri)
    mlflow.set_registry_uri(tracking_uri)
    mlflow.set_workspace(workspace)
    mlflow.set_experiment(experiment_name)

    try:

        # --------------------------------------------------
        # 1. Load configuration
        # --------------------------------------------------

        params = load_params(
            os.path.join(root_dir, "params.yaml")
        )

        config = params["model_building"]
        tfidf_config = config["tfidf"]
        classifier_config = config["classifier"]

        logger.info("Model configuration loaded.")

        # --------------------------------------------------
        # 2. Load complete training and test datasets
        # --------------------------------------------------

        train_data = load_data(
            os.path.join(
                root_dir,
                "data/interim/train_processed.csv"
            )
        )

        test_data = load_data(
            os.path.join(
                root_dir,
                "data/interim/test_processed.csv"
            )
        )

        X_train_text = train_data["clean_comment"].values
        y_train = train_data["category"].values

        X_test_text = test_data["clean_comment"].values
        y_test = test_data["category"].values

        logger.info(
            "Training records: %s",
            len(X_train_text)
        )

        logger.info(
            "Test records: %s",
            len(X_test_text)
        )

        # --------------------------------------------------
        # --------------------------------------------------
        # 3. Prepare DataFrame inputs for inference pipeline
        # --------------------------------------------------

        X_train_df = pd.DataFrame({
            "clean_comment": X_train_text
        })

        X_test_df = pd.DataFrame({
            "clean_comment": X_test_text
        })

        # --------------------------------------------------
        # 4. Configure TF-IDF and LinearSVC
        # --------------------------------------------------

        vectorizer = TfidfVectorizer(
            max_features=tfidf_config["max_features"],
            ngram_range=tuple(tfidf_config["ngram_range"]),
            min_df=tfidf_config["min_df"],
            max_df=tfidf_config["max_df"],
            sublinear_tf=tfidf_config["sublinear_tf"]
        )

        text_preprocessor = ColumnTransformer(
            transformers=[
                ("tfidf", vectorizer, "clean_comment")
            ],
            remainder="drop"
        )

        class_weight = {
            int(label): float(weight)
            for label, weight
            in classifier_config["class_weight"].items()
        }

        classifier = LinearSVC(
            C=classifier_config["C"],
            class_weight=class_weight,
            max_iter=classifier_config["max_iter"],
            random_state=config["random_state"]
        )

        # --------------------------------------------------
        # 5. Create and train DataFrame-compatible pipeline
        # --------------------------------------------------

        inference_pipeline = Pipeline([
            ("features", text_preprocessor),
            ("classifier", classifier)
        ])

        inference_pipeline.fit(
            X_train_df,
            y_train
        )

        # Retrieve the fitted TF-IDF vectorizer
        vectorizer = (
            inference_pipeline
            .named_steps["features"]
            .named_transformers_["tfidf"]
        )

        logger.info(
            "Final pipeline training completed."
        )

        logger.info(
            "Training TF-IDF shape: %s",
            inference_pipeline.named_steps["features"]
            .transform(X_train_df).shape
        )

        logger.info(
            "Test TF-IDF shape: %s",
            inference_pipeline.named_steps["features"]
            .transform(X_test_df).shape
        )

        # --------------------------------------------------
        # 6. Predict using DataFrame input
        # --------------------------------------------------

        y_pred = inference_pipeline.predict(X_test_df)

        # 7. Calculate final test metrics
        # --------------------------------------------------

        report = classification_report(
            y_test,
            y_pred,
            labels=[-1, 0, 1],
            output_dict=True,
            zero_division=0
        )

        metrics = {
            "test_accuracy": float(
                accuracy_score(y_test, y_pred)
            ),
            "test_precision_weighted": float(
                precision_score(
                    y_test,
                    y_pred,
                    average="weighted"
                )
            ),
            "test_recall_weighted": float(
                recall_score(
                    y_test,
                    y_pred,
                    average="weighted"
                )
            ),
            "test_f1_weighted": float(
                f1_score(
                    y_test,
                    y_pred,
                    average="weighted"
                )
            ),
            "test_macro_f1": float(
                f1_score(
                    y_test,
                    y_pred,
                    average="macro"
                )
            )
        }

        cm = confusion_matrix(
            y_test,
            y_pred,
            labels=[-1, 0, 1]
        )

        logger.info(
            "Final test metrics: %s",
            metrics
        )

        # --------------------------------------------------
        # 8. Save final model artifacts locally
        # --------------------------------------------------

        model_path = os.path.join(
            root_dir,
            "final_linear_svm_model.pkl"
        )

        vectorizer_path = os.path.join(
            root_dir,
            "final_tfidf_vectorizer.pkl"
        )

        pipeline_path = os.path.join(
            root_dir,
            "sentiment_pipeline.pkl"
        )

        save_pickle(
            classifier,
            model_path
        )

        save_pickle(
            vectorizer,
            vectorizer_path
        )

        save_pickle(
            inference_pipeline,
            pipeline_path
        )

        logger.info(
            "Final model artifacts saved."
        )

        # --------------------------------------------------
        # 9. Log final experiment to MLflow
        # --------------------------------------------------

        with mlflow.start_run(
            run_name="Linear_SVM_Final_Test_Evaluation"
        ) as run:

            # Log parameters
            mlflow.log_params({
                "algorithm": "LinearSVC",
                "C": classifier_config["C"],
                "class_weight": str(class_weight),
                "max_iter": classifier_config["max_iter"],
                "random_state": config["random_state"],
                "training_records": len(X_train_text),
                "test_records": len(X_test_text),
                "tfidf_max_features": tfidf_config["max_features"],
                "tfidf_ngram_range": str(
                    tfidf_config["ngram_range"]
                ),
                "tfidf_min_df": tfidf_config["min_df"],
                "tfidf_max_df": tfidf_config["max_df"],
                "tfidf_sublinear_tf": tfidf_config["sublinear_tf"]
            })

            # Log overall test metrics
            mlflow.log_metrics(metrics)

            # Log per-class test metrics
            for label, name in [
                ("-1", "negative"),
                ("0", "neutral"),
                ("1", "positive")
            ]:

                mlflow.log_metrics({
                    f"test_{name}_precision":
                        float(report[label]["precision"]),

                    f"test_{name}_recall":
                        float(report[label]["recall"]),

                    f"test_{name}_f1":
                        float(report[label]["f1-score"])
                })

            # --------------------------------------------------
            # 10. Log complete raw-text inference pipeline
            # --------------------------------------------------

            input_example = pd.DataFrame({
                "clean_comment": X_train_text[:5]
            })

            signature = infer_signature(
                input_example,
                inference_pipeline.predict(input_example)
            )

            model_info = mlflow.sklearn.log_model(
                sk_model=inference_pipeline,
                name="linear_svm_model",
                signature=signature,
                input_example=input_example
            )

            logger.info(
                "Complete inference pipeline logged to MLflow."
            )

            # Log individual artifacts
            mlflow.log_artifact(
                model_path
            )

            mlflow.log_artifact(
                vectorizer_path
            )

            mlflow.log_artifact(
                pipeline_path
            )

            # --------------------------------------------------
            # 11. Generate confusion matrix
            # --------------------------------------------------

            plt.figure(figsize=(8, 6))

            sns.heatmap(
                cm,
                annot=True,
                fmt="d",
                cmap="Blues",
                xticklabels=[
                    "Negative",
                    "Neutral",
                    "Positive"
                ],
                yticklabels=[
                    "Negative",
                    "Neutral",
                    "Positive"
                ]
            )

            plt.xlabel("Predicted")
            plt.ylabel("Actual")
            plt.title("Final Test Confusion Matrix")

            cm_path = os.path.join(
                root_dir,
                "confusion_matrix_test.png"
            )

            plt.savefig(
                cm_path,
                bbox_inches="tight"
            )

            plt.close()

            mlflow.log_artifact(
                cm_path
            )

            # --------------------------------------------------
            # 12. Set experiment tags
            # --------------------------------------------------

            mlflow.set_tags({
                "model_type": "LinearSVC",
                "task": "Sentiment Analysis",
                "dataset": "YouTube Comments",
                "evaluation_stage": "final_test",
                "inference_input": "raw_text",
                "model_selection": "validation_based"
            })

            # --------------------------------------------------
            # 13. Save registration metadata
            # --------------------------------------------------

            experiment_info = {
                "run_id": run.info.run_id,
                "model_path": "linear_svm_model",
                "model_name": "youtube-sentiment-linear-svm",
                "model_uri": model_info.model_uri,
                "metrics": metrics
            }

            experiment_info_path = os.path.join(
                root_dir,
                "experiment_info.json"
            )

            with open(
                experiment_info_path,
                "w"
            ) as file:

                json.dump(
                    experiment_info,
                    file,
                    indent=4
                )

        logger.info(
            "Final training and evaluation completed successfully."
        )

        logger.info(
            "MLflow Run ID: %s",
            run.info.run_id
        )

        logger.info(
            "Classification report:\n%s",
            classification_report(
                y_test,
                y_pred,
                labels=[-1, 0, 1],
                target_names=[
                    "Negative",
                    "Neutral",
                    "Positive"
                ],
                zero_division=0
            )
        )

    except Exception:
        logger.exception(
            "Final model evaluation failed."
        )
        raise


if __name__ == "__main__":
    main()
