# ML pipeline and model management

The training pipeline is versioned with **DVC** (`dvc.yaml`, parameters in `params.yaml`) and tracked with **MLflow**. The API consumes only the final registered model; it does not run any pipeline stage.

## Dataset

Despite the project name, the model is trained on a **Reddit** comment dataset with three sentiment labels: `-1` Negative, `0` Neutral, `1` Positive. Phase 4 will measure how well it generalizes to real YouTube comments.

| Split | Records |
|---|---:|
| Training | 29,434 |
| Testing | 7,359 |
| **Total** | **36,793** |

`src/data/data_ingestion.py` reads the source CSV and splits it into train/test using `data_ingestion.test_size` (`0.20`).

## The five DVC stages

```
data_ingestion → data_preprocessing → model_building → model_evaluation → model_registration
```

| # | Stage | Command | Key inputs | Key outputs |
|---|---|---|---|---|
| 1 | `data_ingestion` | `python src/data/data_ingestion.py` | source CSV | `data/raw/` (`train.csv`, `test.csv`) |
| 2 | `data_preprocessing` | `python src/data/data_preprocessing.py` | `data/raw/*.csv` | `data/interim/` (`train_processed.csv`, `test_processed.csv`) |
| 3 | `model_building` | `python src/model/model_building.py` | `data/interim/train_processed.csv` | `linear_svm_model.pkl`, `tfidf_vectorizer.pkl`, `validation_metrics.json` |
| 4 | `model_evaluation` | `python src/model/model_evaluation.py` | `data/interim/{train,test}_processed.csv` | `final_linear_svm_model.pkl`, `final_tfidf_vectorizer.pkl`, `sentiment_pipeline.pkl`, `experiment_info.json`, `confusion_matrix_test.png` |
| 5 | `model_registration` | `python src/model/register_model.py` | `experiment_info.json` | registered MLflow model version + `candidate` alias |

Reproduce or inspect the pipeline:

```bash
dvc repro    # run any out-of-date stages in order
dvc status   # show which stages are stale
dvc push     # upload tracked data and outputs to the GCS remote
```

The DVC remote is a Google Cloud Storage bucket (configured in `.dvc/config`; credentials are kept in the git-ignored `.dvc/config.local` and are never committed).

## Preprocessing

Text cleaning lives in `src/features/text_preprocessing.py` and is **shared** between the training pipeline and the API (`/predict` and `/analyze-video`), so inference applies exactly the same transformation as evaluation. It relies on the NLTK `stopwords` and `wordnet` corpora.

## Model

- **Algorithm:** scikit-learn `LinearSVC` on **TF-IDF** features. Feature extraction and the classifier are packaged together as a single `Pipeline`, registered as one MLflow model, so the API loads one artifact.
- **Parameters** (`params.yaml`, `model_building`):
  - `random_state: 42`, `validation_size: 0.20`
  - TF-IDF: `max_features: 10000`, `ngram_range: [1, 2]`, `min_df: 2`, `max_df: 0.95`, `sublinear_tf: true`
  - Classifier: `LinearSVC`, `C: 1.0`, `max_iter: 3000`, `class_weight: {-1: 2.0, 0: 1.0, 1: 1.0}` (the Negative class is up-weighted to offset class imbalance)
- **Metrics:** per-class precision, recall and F1, plus accuracy, macro F1 and weighted F1. **Macro F1** is the primary metric because there are three classes and they are imbalanced. A confusion matrix for the test split is saved to `confusion_matrix_test.png`.

## MLflow tracking and registry

MLflow runs on Cloud Run (tracking server) with a Cloud SQL metadata store and a Cloud Storage artifact store.

- The evaluation stage logs parameters, metrics and artifacts to MLflow and writes `experiment_info.json` (the selected run/model details).
- `register_model.py` registers the model under the name **`youtube-sentiment-linear-svm`** and assigns the **`candidate`** alias (`MODEL_ALIAS = "candidate"`) to the new version.
- The API loads `models:/youtube-sentiment-linear-svm@candidate` **once at startup** and reports the resolved version via `/model-info` and in every response. Moving the alias to a new version takes effect only after the API restarts.

To promote a newly trained model, register it (stage 5 assigns `candidate`) and restart the API pods so they load the new version.
