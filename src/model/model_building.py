
import os
import json
import pickle
import logging

import pandas as pd
import yaml

from sklearn.model_selection import train_test_split
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.svm import LinearSVC
from sklearn.metrics import (
    accuracy_score,
    precision_score,
    recall_score,
    f1_score,
    classification_report
)

logger = logging.getLogger("model_building")
logger.setLevel(logging.INFO)

if not logger.handlers:
    handler = logging.StreamHandler()
    handler.setFormatter(
        logging.Formatter("%(asctime)s - %(levelname)s - %(message)s")
    )
    logger.addHandler(handler)


def get_root_directory():
    return os.path.abspath(
        os.path.join(os.path.dirname(__file__), "../../")
    )


def load_params(params_path):
    with open(params_path, "r") as file:
        return yaml.safe_load(file)


def load_data(file_path):
    df = pd.read_csv(file_path)
    df["clean_comment"] = df["clean_comment"].fillna("")
    return df


def save_pickle(obj, file_path):
    with open(file_path, "wb") as file:
        pickle.dump(obj, file)


def main():
    root_dir = get_root_directory()

    try:
        # Load configuration
        params = load_params(os.path.join(root_dir, "params.yaml"))
        config = params["model_building"]

        tfidf_config = config["tfidf"]
        classifier_config = config["classifier"]

        # Load training data
        train_data = load_data(
            os.path.join(root_dir, "data/interim/train_processed.csv")
        )

        X_text = train_data["clean_comment"].values
        y = train_data["category"].values

        # Stratified train-validation split
        X_fit_text, X_val_text, y_fit, y_val = train_test_split(
            X_text,
            y,
            test_size=config["validation_size"],
            random_state=config["random_state"],
            stratify=y
        )

        logger.info(
            "Training records: %s | Validation records: %s",
            len(X_fit_text),
            len(X_val_text)
        )

        # Fit TF-IDF only on training data
        vectorizer = TfidfVectorizer(
            max_features=tfidf_config["max_features"],
            ngram_range=tuple(tfidf_config["ngram_range"]),
            min_df=tfidf_config["min_df"],
            max_df=tfidf_config["max_df"],
            sublinear_tf=tfidf_config["sublinear_tf"]
        )

        X_fit = vectorizer.fit_transform(X_fit_text)
        X_val = vectorizer.transform(X_val_text)

        logger.info("TF-IDF training shape: %s", X_fit.shape)
        logger.info("TF-IDF validation shape: %s", X_val.shape)

        # Convert YAML string keys into integer class labels
        class_weight = {
            int(label): weight
            for label, weight in classifier_config["class_weight"].items()
        }

        # Train LinearSVC
        model = LinearSVC(
            C=classifier_config["C"],
            class_weight=class_weight,
            max_iter=classifier_config["max_iter"],
            random_state=config["random_state"]
        )

        model.fit(X_fit, y_fit)

        # Validation evaluation
        y_val_pred = model.predict(X_val)

        report = classification_report(
            y_val,
            y_val_pred,
            labels=[-1, 0, 1],
            output_dict=True,
            zero_division=0
        )

        metrics = {
            "accuracy": float(accuracy_score(y_val, y_val_pred)),
            "precision_weighted": float(
                precision_score(y_val, y_val_pred, average="weighted")
            ),
            "recall_weighted": float(
                recall_score(y_val, y_val_pred, average="weighted")
            ),
            "f1_weighted": float(
                f1_score(y_val, y_val_pred, average="weighted")
            ),
            "macro_f1": float(
                f1_score(y_val, y_val_pred, average="macro")
            ),
            "per_class": {
                label: {
                    metric: float(value)
                    for metric, value in class_metrics.items()
                    if metric in ["precision", "recall", "f1-score", "support"]
                }
                for label, class_metrics in report.items()
                if label in ["-1", "0", "1"]
            }
        }

        # Save artifacts
        save_pickle(
            model,
            os.path.join(root_dir, "linear_svm_model.pkl")
        )

        save_pickle(
            vectorizer,
            os.path.join(root_dir, "tfidf_vectorizer.pkl")
        )

        with open(
            os.path.join(root_dir, "validation_metrics.json"), "w"
        ) as file:
            json.dump(metrics, file, indent=4)

        logger.info("Model building completed successfully.")
        logger.info("Validation metrics: %s", metrics)

    except Exception:
        logger.exception("Model building failed.")
        raise


if __name__ == "__main__":
    main()
