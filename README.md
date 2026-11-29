# YouTube Sentiment Insights

An end-to-end MLOps learning project exploring sentiment analysis using
NLP and machine learning, with a roadmap toward production deployment on
Google Cloud Platform (GCP).

> **Dataset note:** Despite the project name, the current dataset
> contains Reddit comments with sentiment labels. The existing project
> name is intentionally retained.

## Project Overview

The goal of this project is to build a complete, reproducible ML
lifecycle:

**Data Exploration → Text Preprocessing → Feature Engineering → Model
Experiments → Model Tracking → Model Registry → Deployment → Monitoring
→ Retraining**

Rather than directly selecting an algorithm, this project follows an
experimental approach. Different text preprocessing techniques, feature
extraction methods, and machine learning algorithms will be evaluated
before selecting a final model.

## Dataset

The project currently uses a Reddit sentiment dataset containing:

  Dataset      Records
  ---------- ---------
  Training      29,434
  Testing        7,359
  Total         36,793

**Target labels:**

-   `-1`: Negative
-   `0`: Neutral
-   `1`: Positive

The dataset contains English and multilingual comments, making
Unicode-aware text processing an important part of the project.

## Work Completed

### 1. Project and Environment Setup

-   Created a Python virtual environment.
-   Installed and validated the initial ML and NLP dependencies.
-   Inspected the inherited project structure and existing pipeline.

### 2. Exploratory Data Analysis

Completed in `notebooks/01_data_exploration.ipynb`.

-   Inspected dataset dimensions, columns, data types and missing
    values.
-   Analyzed sentiment class distribution.
-   Explored comment length using word and character counts.
-   Investigated Unicode and multilingual text.
-   Checked duplicate comments and train/test overlap.

### 3. Text Preprocessing Experiments

Completed in `notebooks/02_text_preprocessing.ipynb`.

Experiments include:

-   Lowercase conversion and whitespace normalization.
-   ASCII cleaning versus Unicode-aware cleaning.
-   Standard versus negation-aware stopword removal.
-   Porter stemming versus lemmatization.
-   Comparison of multiple preprocessing pipelines.
-   Validation on a reproducible sample and the complete training
    dataset.

**Key observations:**

-   ASCII cleaning can destroy non-English text.
-   Unicode-aware cleaning preserves multilingual characters more
    effectively.
-   Standard stopword removal can remove sentiment-related negations.
-   Preprocessing choices can result in empty comments, so their impact
    must be evaluated before filtering data.

Three preprocessing candidates have been retained for downstream
experiments. No final preprocessing pipeline has been selected yet.

## Technology Stack

  Area                     Technologies
  ------------------------ ----------------------------------------------
  Language                 Python
  Data Analysis            Pandas, NumPy, Matplotlib, Seaborn
  NLP                      NLTK, scikit-learn
  Machine Learning         scikit-learn, LightGBM (planned experiments)
  Experiment Tracking      MLflow (planned)
  Data Versioning          DVC
  Cloud                    Google Cloud Platform
  Infrastructure as Code   Terraform (planned)
  CI/CD                    GitHub Actions (planned)
  Monitoring               Evidently AI, Prometheus, Grafana (planned)

## Project Roadmap

### Phase 1 --- Data Understanding and NLP Experiments

-   [x] Project environment setup
-   [x] Dataset inspection and audit
-   [x] Exploratory data analysis
-   [x] Text preprocessing experiments
-   [ ] Bag of Words feature extraction experiments
-   [ ] TF-IDF feature extraction experiments
-   [ ] Compare machine learning algorithms
-   [ ] Hyperparameter tuning and final model selection

### Phase 2 --- Reproducible ML Pipeline

-   [ ] Organize reusable data, feature and model modules
-   [ ] Centralize hyperparameters in a JSON configuration file
-   [ ] Build a reproducible training and evaluation pipeline
-   [ ] Integrate MLflow experiment tracking
-   [ ] Set up model registration and versioning
-   [ ] Integrate DVC data and pipeline versioning with GCS

### Phase 3 --- GCP Deployment

-   [ ] Provision cloud infrastructure using Terraform
-   [ ] Configure Cloud SQL for MLflow metadata
-   [ ] Use Google Cloud Storage for ML artifacts
-   [ ] Configure Artifact Registry
-   [ ] Containerize the training and inference applications
-   [ ] Run training through Cloud Run Jobs
-   [ ] Deploy the inference API on Cloud Run

### Phase 4 --- CI/CD and Monitoring

-   [ ] Automate testing and deployment with GitHub Actions
-   [ ] Monitor API and infrastructure metrics
-   [ ] Implement data and prediction drift monitoring with Evidently AI
-   [ ] Define model performance and drift thresholds
-   [ ] Build a controlled model retraining and promotion workflow

## Repository Structure

The structure will evolve as the project progresses.

``` text
YouTube-Sentiment-Insights/
├── data/
│   ├── raw/
│   ├── interim/
│   └── processed/
├── notebooks/
│   ├── 01_data_exploration.ipynb
│   └── 02_text_preprocessing.ipynb
├── src/
├── configs/
├── tests/
├── .dvc/
├── dvc.yaml
├── params.json
├── requirements.txt
└── README.md
```

## Learning Approach

This project is being developed incrementally:

1.  Understand the data before building models.
2.  Experiment with multiple approaches rather than assuming one is
    best.
3.  Evaluate models using appropriate metrics, including macro F1-score.
4.  Track experiments and make the ML workflow reproducible.
5.  Deploy and monitor the selected model on GCP.

Each phase will be documented with experiments, observations and
measurable results.

## Project Status

**Current stage:** Exploratory Data Analysis and Text Preprocessing
completed. Feature extraction experiments are next.

This is an active learning and portfolio project. The roadmap represents
planned work, not completed production capabilities.
