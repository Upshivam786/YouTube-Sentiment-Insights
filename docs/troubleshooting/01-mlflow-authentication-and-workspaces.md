# Troubleshooting: MLflow Authentication and Workspace Issues

**Project:** YouTube Sentiment Insights  
**Phase:** MLflow Tracking Server Integration  
**Platform:** Google Cloud Run + PostgreSQL + Google Cloud Storage  
**MLflow Version:** 3.18.0  
**Status:** Resolved

---

## 1. Problem Overview

During integration of the local sentiment analysis training pipeline with the remotely hosted MLflow Tracking Server, the MLflow Python client failed to retrieve the experiment.

The initial API request returned:

```text
HTTP 401 Unauthorized

You are not authenticated.
Please see https://www.mlflow.org/docs/latest/auth/index.html
```

After investigating authentication, a second issue appeared: the experiment could not be found in the requested workspace.

This troubleshooting exercise involved two separate problems:

1. Incorrect local authentication credentials.
2. Missing workspace context in a direct REST API request.

## 2. Architecture and Configuration

The MLflow Tracking Server was deployed using Docker on Google Cloud Run.

| Component | Configuration |
|---|---|
| MLflow version | 3.18.0 |
| Hosting | Google Cloud Run |
| Backend store | PostgreSQL |
| Artifact storage | Google Cloud Storage |
| Authentication | MLflow Basic Auth |
| Workspace | sentiment-analysis |
| Experiment | youtube-sentiment-classification |
| Experiment ID | 1 |

**Tracking URI:**

```text
https://mlflow-tracking-134023873000.asia-south1.run.app
```

**Local `.env` configuration:**

```dotenv
MLFLOW_TRACKING_URI=https://mlflow-tracking-134023873000.asia-south1.run.app
MLFLOW_WORKSPACE=sentiment-analysis
MLFLOW_EXPERIMENT_NAME=youtube-sentiment-classification
MLFLOW_TRACKING_USERNAME=admin
MLFLOW_TRACKING_PASSWORD=<stored locally; never commit>
```

The password is intentionally omitted from this documentation.

## 3. Issue 1: HTTP 401 Unauthorized

### Error encountered

The MLflow Python client could not retrieve the experiment:

```text
HTTPError: 401 Client Error: Unauthorized
```

A direct REST API request also returned:

```text
HTTP status: 401
WWW-Authenticate: Basic realm="mlflow"
Server: Google Frontend
```

### Investigation

First, we verified that the credentials were loaded from `.env` and that the HTTP request contained a Basic Authentication header.

The diagnostic output confirmed:

```text
Username loaded: True
Password loaded: True
Authorization header present: True
Authorization scheme: Basic
HTTP status: 401
```

This established that the Python `requests` client was attaching the authentication header.

Next, we tested whether the local password matched the latest Secret Manager value.

The comparison returned:

```text
MISMATCH: .env password differs from the latest Secret Manager value
```

### Root cause

The local `.env` password was different from the latest value stored in Google Cloud Secret Manager under:

```text
mlflow-auth-admin-password
```

The browser login worked with the Secret Manager password, but the local Python client was using an older password.

### Solution implemented

We synchronized the local `MLFLOW_TRACKING_PASSWORD` value with the latest Secret Manager secret without printing the password.

The local `.env` file was updated programmatically.

After updating the password, we repeated the API request.

**Result:**

```text
HTTP status: 404
```

This was progress: authentication was now successful, and the next issue was related to workspace selection.

**Important security note:** `MLFLOW_AUTH_ADMIN_PASSWORD` is used to bootstrap the MLflow admin account. Changing the Secret Manager value does not automatically change an existing user's password in the MLflow authentication database. In this incident, the existing database password already matched the Secret Manager value used for browser login.

## 4. Issue 2: HTTP 404 — Experiment Not Found

### Error encountered

After resolving authentication, the API returned:

```json
{
  "error_code": "RESOURCE_DOES_NOT_EXIST",
  "message": "Could not find experiment with name 'youtube-sentiment-classification'"
}
```

### Investigation

We inspected the MLflow workspace configuration.

The experiment was created inside:

```text
sentiment-analysis
```

However, the direct REST API request did not explicitly provide this workspace context.

### Root cause

The REST API request was authenticated but did not include the intended MLflow workspace header.

### Solution implemented

We added the workspace header to the request:

```python
headers = {
    "X-MLflow-Workspace": "sentiment-analysis"
}
```

The complete diagnostic request was:

```python
import os
import requests
from dotenv import load_dotenv

load_dotenv(".env", override=True)

url = os.getenv("MLFLOW_TRACKING_URI").rstrip("/")

auth = (
    os.getenv("MLFLOW_TRACKING_USERNAME"),
    os.getenv("MLFLOW_TRACKING_PASSWORD"),
)

response = requests.get(
    f"{url}/api/2.0/mlflow/experiments/get-by-name",
    params={
        "experiment_name": "youtube-sentiment-classification"
    },
    headers={
        "X-MLflow-Workspace": "sentiment-analysis"
    },
    auth=auth,
    timeout=30
)

print("HTTP status:", response.status_code)
print("Response:", response.text[:500])
```

**Result: HTTP 200 OK**

The API successfully returned:

```json
{
  "experiment": {
    "experiment_id": "1",
    "name": "youtube-sentiment-classification",
    "artifact_location": "gs://bluet-terra-mlflow-artifacts/sentiment-analysis/1",
    "lifecycle_stage": "active",
    "workspace": "sentiment-analysis"
  }
}
```

## 5. Verification Using the MLflow Python Client

After correcting the credentials, we tested the actual MLflow Python client.

```python
import os
import mlflow
from dotenv import load_dotenv

load_dotenv(".env", override=True)

mlflow.set_tracking_uri(
    os.getenv("MLFLOW_TRACKING_URI")
)

mlflow.set_workspace(
    os.getenv("MLFLOW_WORKSPACE")
)

client = mlflow.tracking.MlflowClient()

experiment = client.get_experiment_by_name(
    os.getenv("MLFLOW_EXPERIMENT_NAME")
)

if experiment:
    print("SUCCESS: Experiment found")
    print("Experiment ID:", experiment.experiment_id)
    print("Experiment name:", experiment.name)
    print("Artifact location:", experiment.artifact_location)
```

**Final output:**

```text
MLflow version: 3.18.0
Workspace: sentiment-analysis
SUCCESS: Experiment found
Experiment ID: 1
Experiment name: youtube-sentiment-classification
Artifact location: gs://bluet-terra-mlflow-artifacts/sentiment-analysis/1
```

This confirmed that the MLflow Python client could authenticate and retrieve the intended experiment.

## 6. Additional Investigation: Missing Local Authentication Dependency

During source-code inspection, importing the MLflow authentication module in the local virtual environment produced:

```text
ModuleNotFoundError: No module named 'flask_wtf'
```

The error indicated that the local environment did not have all dependencies required by MLflow's authentication module.

Our Cloud Run Dockerfile installs the authentication extra:

```dockerfile
RUN pip install --no-cache-dir \
    "mlflow[auth]==3.18.0" \
    google-cloud-storage \
    psycopg2-binary
```

This local import error was separate from the remote HTTP 401 issue. It did not establish that the Cloud Run image was missing the dependency.

## 7. Lessons Learned

1. Verify that local credentials match the intended Secret Manager value.
2. Do not assume that changing a Secret Manager value automatically changes an existing MLflow user's database password.
3. Authentication and workspace selection are separate concerns.
4. When debugging MLflow REST API errors, inspect HTTP status codes and response bodies.
5. Test direct REST API access before debugging the higher-level MLflow Python client.
6. Configure the MLflow workspace explicitly in the Python client.
7. Keep passwords, service-account keys and other secrets outside Git.
8. Keep local development dependencies consistent with the server image.

## 8. Final Status

| Check | Result |
|---|---|
| Basic Authentication | Resolved |
| Local and remote password consistency | Resolved |
| Workspace selection | Resolved |
| REST API experiment lookup | HTTP 200 |
| MLflow Python client | Successful |
| Experiment ID | 1 |

**Conclusion:** The MLflow Tracking Server integration became functional after correcting the local authentication password and ensuring that the intended workspace was selected.

---

*Documentation based on the actual troubleshooting and verification performed during the YouTube Sentiment Insights MLOps project.*


## 6. Key Learnings

1. Verify that the local `.env` credentials match the credentials of the existing MLflow user.
2. Sending a Basic Authentication header does not guarantee that the credentials are valid.
3. Changing the Secret Manager bootstrap password does not automatically update an existing MLflow user's database password.
4. When using MLflow workspaces, include the intended workspace context in direct REST API requests.
5. Use `mlflow.set_workspace()` when configuring the MLflow Python client.
6. Never print passwords or commit `.env` files to Git.



## 7. Final Status

| Check | Result |
|---|---|
| Basic Authentication | Resolved |
| Secret Manager credential mismatch | Resolved |
| Workspace context in REST API | Resolved |
| Experiment retrieval through REST API | HTTP 200 |
| Experiment retrieval through Python client | Successful |
| Documentation status | Completed |


