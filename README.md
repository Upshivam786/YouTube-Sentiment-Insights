# YouTube Sentiment Insights

An end-to-end MLOps project for sentiment classification, covering data versioning, model experimentation and tracking, model registration, containerized inference, Kubernetes deployment, and automated CI/CD/CT on Google Cloud Platform (GCP).

> **Dataset note:** Despite the project name, the current dataset contains Reddit comments with sentiment labels. The project name is intentionally retained.

## Project overview

The project demonstrates an ML lifecycle from data preparation through deployed inference:

```text
Data → Preprocessing → Model Training/Evaluation → MLflow
  → Model Registry → FastAPI → Docker → Artifact Registry → GKE
```

DVC manages pipeline reproducibility and data/artifact versioning. MLflow tracks experiments and manages registered model versions. GitHub Actions automates validation, image build, deployment, and post-deployment API checks.

## Architecture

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
    L[GitHub Actions] --> M[CI: validate and build]
    M --> N[CD: deploy image to GKE]
    N --> O[CT: test deployed API]
    O --> J
    P[Cloud Run MLflow tracking server] --- D
    Q[Cloud SQL metadata backend] --- P
    R[Cloud Storage artifact store] --- P
```

### Main components

| Component | Implementation | Purpose |
|---|---|---|
| Data and pipeline versioning | DVC + Google Cloud Storage | Version data dependencies and reproduce pipeline stages |
| Experiment tracking | MLflow Tracking | Record model experiments and artifacts |
| Model registry | MLflow Model Registry | Manage registered model versions and aliases |
| Inference API | FastAPI | Expose health, model information, and prediction endpoints |
| Containerization | Docker | Package the API and inference dependencies |
| Image registry | Google Artifact Registry | Store versioned API container images |
| Runtime | Google Kubernetes Engine (GKE) Autopilot | Run the sentiment inference API |
| Service discovery | Kubernetes ClusterIP Service | Provide an internal, stable API address inside the cluster |
| Autoscaling | Kubernetes Horizontal Pod Autoscaler (HPA) | Configure CPU- and memory-based replica scaling |
| Automation | GitHub Actions | Run CI, CD, and post-deployment CT checks |
| MLflow infrastructure | Cloud Run, Cloud SQL, Cloud Storage | Host tracking service, metadata backend, and artifacts |

## Dataset

The current dataset contains English and multilingual Reddit comments with three sentiment labels.

| Split | Records |
|---|---:|
| Training | 29,434 |
| Testing | 7,359 |
| **Total** | **36,793** |

Target labels:

- `-1`: Negative
- `0`: Neutral
- `1`: Positive

Unicode-aware preprocessing is used to avoid unnecessarily removing non-English characters.

## Machine learning workflow

The repository includes notebooks for exploratory data analysis, preprocessing, bag-of-words and TF-IDF experiments, sentiment classification, and MLflow experiment tracking.

The deployed inference model is a scikit-learn `LinearSVC` model using TF-IDF text features. The preprocessing/feature extraction and classifier are packaged together in the model pipeline so inference uses the same feature transformation as evaluation.

Evaluation includes class-wise precision, recall, and F1-score, along with aggregate metrics such as accuracy, macro F1, and weighted F1. The project uses macro F1 as an important metric because the task has three sentiment classes.

## Reproducible pipeline and model management

DVC tracks the pipeline dependencies and outputs. The pipeline includes stages for data ingestion, preprocessing, model evaluation, and model registration.

Typical commands from the project environment:

```bash
# Reproduce the pipeline
 dvc repro

# Check whether tracked dependencies and stages are up to date
 dvc status

# Push tracked data and pipeline outputs to the configured DVC remote
 dvc push
```

MLflow is used for experiment tracking and model registration. The deployed API loads the registered model through MLflow. Model versions and aliases are managed in the registry rather than hard-coded into the API response.

## Model inference API

The FastAPI application exposes the following endpoints:

| Method | Endpoint | Purpose |
|---|---|---|
| `GET` | `/health` | Report API health and whether the model is loaded |
| `GET` | `/model-info` | Return the loaded model name, alias/version, framework, and algorithm |
| `POST` | `/predict` | Predict the sentiment of a text input |

Example prediction request:

```bash
curl -X POST http://sentiment-api-service/predict \
  -H "Content-Type: application/json" \
  -d '{"text":"This video is excellent and very informative"}'
```

Example response:

```json
{
  "text": "This video is excellent and very informative",
  "sentiment": "Positive",
  "sentiment_label": 1,
  "model_name": "youtube-sentiment-linear-svm",
  "model_version": "4"
}
```

The example above reflects a verified test response; the model version may change as new versions are registered and deployed.

## GKE deployment

The inference API is containerized and deployed to a GKE Autopilot cluster. The Kubernetes resources are maintained in `k8s/`:

- `deployment.yaml` — API Deployment, container configuration, environment references, and health probes.
- `service.yaml` — internal ClusterIP Service.
- `hpa.yaml` — Horizontal Pod Autoscaler configuration.

The Service is currently **internal to the Kubernetes cluster**. Its DNS name is:

```text
http://sentiment-api-service
```

Pods in the same namespace can call the API using that service name. The local development machine cannot resolve this Kubernetes-only DNS name directly. No public internet endpoint is configured at this stage.

The HPA is configured with a minimum of one replica and a maximum of two replicas, with CPU and memory utilization targets defined in the Kubernetes manifest.

## CI/CD/CT with GitHub Actions

The workflow is defined in `.github/workflows/mlops-cicd-ct.yaml`.

1. **CI — Validate and build**
   - Checks out the repository and configures Python.
   - Installs API dependencies and performs Python compilation checks.
   - Builds the Docker image.
2. **CD — Deploy to GKE**
   - Authenticates to Google Cloud using Workload Identity Federation (WIF), avoiding a long-lived service-account key in GitHub.
   - Builds and pushes a commit-SHA-tagged image to Artifact Registry.
   - Connects to GKE, applies Kubernetes manifests, updates the Deployment image, and waits for rollout completion.
3. **CT — Test the deployed API**
   - Runs a temporary curl Pod inside the cluster.
   - Checks `/health` and `/model-info`.
   - Sends a sample request to `/predict` and verifies the expected positive sentiment response.

The CI, CD, and CT jobs have completed successfully in the verified workflow run. The workflow is designed to run CI for pull requests and pushes, with deployment and post-deployment testing on pushes to `main`.

## Repository structure

```text
YouTube-Sentiment-Insights/
├── .github/
│   └── workflows/
│       └── mlops-cicd-ct.yaml
├── api/
│   ├── main.py
│   └── schemas.py
├── data/
│   ├── raw/
│   └── interim/
├── docs/
│   └── troubleshooting/
├── infrastructure/
│   └── mlflow-server/
├── k8s/
│   ├── deployment.yaml
│   ├── hpa.yaml
│   └── service.yaml
├── notebooks/
├── scripts/
├── src/
│   ├── data/
│   └── model/
├── Dockerfile
├── dvc.yaml
├── dvc.lock
├── params.yaml
├── requirements-api.txt
├── requirements.txt
├── setup.py
└── README.md
```

## Current status and roadmap

### Implemented

- [x] Exploratory data analysis and text preprocessing experiments
- [x] Bag-of-words and TF-IDF experiments
- [x] Sentiment model training and evaluation
- [x] MLflow experiment tracking and model registration
- [x] DVC pipeline and remote storage integration with GCS
- [x] FastAPI inference application with health, model-info, and predict endpoints
- [x] Docker image build and publishing to Artifact Registry
- [x] GKE Autopilot deployment with Kubernetes Service and HPA
- [x] GitHub Actions CI/CD/CT using Workload Identity Federation
- [x] Successful post-deployment tests of all three API endpoints from inside the cluster

### Remaining improvements

- [ ] Add centralized application and infrastructure dashboards/alerts
- [ ] Add systematic prediction and data-drift monitoring
- [ ] Define alert thresholds and an operational response process
- [ ] Automate a governed model promotion and rollback process
- [ ] Add broader automated unit and integration test coverage
- [ ] Evaluate an authenticated HTTPS entry point if external API access is required

## Security notes

- Keep `.env`, local DVC configuration, credentials, and Kubernetes secret values out of source control.
- GitHub Actions uses Workload Identity Federation for Google Cloud authentication rather than a stored service-account key.
- The current Kubernetes Service is `ClusterIP`; it is not directly exposed to the public internet.

## Learning goals

This project is developed incrementally to demonstrate reproducible ML workflows and practical MLOps engineering: data and model versioning, experiment tracking, model packaging, cloud deployment, automated delivery, and operational monitoring.
