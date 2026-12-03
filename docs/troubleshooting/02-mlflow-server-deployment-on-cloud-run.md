# Troubleshooting: MLflow Tracking Server Deployment on Google Cloud Run

**Project:** YouTube Sentiment Insights  
**Phase:** MLflow Tracking Server Infrastructure Deployment  
**Platform:** Google Cloud Run, Cloud SQL, Google Cloud Storage  
**MLflow Version:** 3.18.0  
**GCP Project:** `bluet-terra`  
**Region:** `asia-south1`

---

## 1. Problem Overview

The project required a centralized MLflow Tracking Server to support experiment tracking and model management across multiple ML projects.

Instead of running a local MLflow server, we deployed MLflow on Google Cloud Run with:

- Cloud SQL PostgreSQL as the backend metadata store.
- Google Cloud Storage (GCS) for artifact storage.
- MLflow Basic Authentication.
- MLflow workspaces for project separation.
- A dedicated Cloud Run service account.
- Secret Manager for sensitive configuration.

During deployment and configuration, we investigated database connectivity, Cloud Run configuration, container startup, and database connection capacity.

## 2. Deployment Architecture

| Component | Configuration |
|---|---|
| MLflow | 3.18.0 |
| Hosting | Google Cloud Run |
| Region | `asia-south1` |
| Container image | Artifact Registry |
| Backend database | Cloud SQL PostgreSQL |
| Database instance | `mlflow-postgres` |
| Database name | `mlflow` |
| Database user | `mlflow-user` |
| Artifact storage | Google Cloud Storage |
| Artifact bucket | `gs://bluet-terra-mlflow-artifacts` |
| Authentication | MLflow Basic Auth |
| Workspace support | Enabled |

### Cloud SQL connection

The Cloud SQL instance connection name is:

```text
bluet-terra:asia-south1:mlflow-postgres
```

Cloud Run connects to Cloud SQL through the Unix socket:

```text
/cloudsql/bluet-terra:asia-south1:mlflow-postgres
```

The PostgreSQL database uses the `mlflow` database and the `mlflow-user` account.

### Cloud Run service configuration

The deployed service used the following configuration:

| Setting | Value |
|---|---|
| Service | `mlflow-tracking` |
| CPU | 2 |
| Memory | 4 GiB |
| Service account | `mlflow-server@bluet-terra.iam.gserviceaccount.com` |
| Cloud SQL attachment | `mlflow-postgres` |
| Container port | Configured through `PORT` |
| Container image repository | `asia-south1-docker.pkg.dev/bluet-terra/mlflow-images/mlflow-server` |

The container image was maintained in Artifact Registry. Cloud Run revisions were used to deploy updated versions.

## 3. Container Configuration

The deployment used a custom Dockerfile and an `entrypoint.sh` script.

The Dockerfile pinned MLflow to version 3.18.0 and installed the required authentication, GCS, and PostgreSQL dependencies.

The relevant installation configuration was:

```dockerfile
RUN pip install --no-cache-dir \
    "mlflow[auth]==3.18.0" \
    google-cloud-storage \
    psycopg2-binary
```

The entrypoint was responsible for configuring the MLflow server at container startup.

Its responsibilities included:

1. Reading configuration from environment variables.
2. Configuring the PostgreSQL backend connection.
3. Using the Cloud SQL Unix socket.
4. Reading authentication secrets from environment variables.
5. Enabling MLflow authentication and workspaces.
6. Configuring artifact proxying with `--serve-artifacts`.
7. Starting MLflow on the Cloud Run-provided port.

The container listened on:

```bash
${PORT:-5000}
```

**Important:** Cloud Run provides the `PORT` environment variable. The application must listen on the configured port.

## 4. Issue: Cloud SQL Database Connection Exhaustion

### Error encountered

During deployment and server operation, PostgreSQL returned a connection-capacity error:

```text
remaining connection slots are reserved for
non-replication superuser connections
```

### Investigation

The backend database was running on a small Cloud SQL instance:

```text
Database instance: mlflow-postgres
Database: mlflow
Machine tier: db-f1-micro
```

The MLflow server was configured with multiple workers and database connection pools.

The investigation identified that multiple application workers and their connection pools could consume more database connections than the small Cloud SQL instance could comfortably support.

### Root cause

The issue was database connection exhaustion.

The combination of MLflow server workers and SQLAlchemy connection pools created excessive concurrent database connections for the available PostgreSQL connection capacity.

### Proposed mitigation

We identified the following configuration changes to reduce database connection consumption:

```bash
MLFLOW_SQLALCHEMYSTORE_POOL_SIZE=2
MLFLOW_SQLALCHEMYSTORE_MAX_OVERFLOW=1
```

We also considered reducing the MLflow server worker count:

```bash
--workers 1
```

These settings were proposed to reduce the number of simultaneous database connections.

**Important:** Treat these values as the investigated mitigation configuration. Do not assume they were permanently applied or that the database connection issue was fully resolved without checking the final deployed revision and Cloud Run logs.

## 5. Cloud Run and Cloud SQL Connectivity

### Cloud SQL Unix socket

The Cloud Run service was configured with a Cloud SQL attachment.

The connection path was:

```text
Cloud Run container
       |
       v
/cloudsql/
       |
       v
Cloud SQL PostgreSQL
       |
       v
mlflow database
```

The application used the Cloud SQL Unix socket rather than connecting through a manually configured public IP address.

### Service account

The dedicated Cloud Run service account was:

```text
mlflow-server@bluet-terra.iam.gserviceaccount.com
```

This identity was used by the Cloud Run service to access the required GCP resources.

### Secret Manager configuration

The service used the following secrets:

| Secret | Purpose |
|---|---|
| `mlflow-db-password` | PostgreSQL database password |
| `mlflow-auth-admin-password` | MLflow admin account bootstrap password |
| `mlflow-flask-secret-key` | Flask application secret |

Sensitive values were supplied through the Cloud Run secret configuration rather than hardcoded into the Docker image.

## 6. Artifact Storage Configuration

The MLflow server used Google Cloud Storage for experiment artifacts and model files.

The configured artifact bucket was:

```text
gs://bluet-terra-mlflow-artifacts
```

The server used MLflow artifact proxying:

```bash
--serve-artifacts
```

This allows clients to communicate with the MLflow Tracking Server for artifact operations instead of requiring every client to access the artifact store directly.

The sentiment analysis experiment used the following artifact location:

```text
gs://bluet-terra-mlflow-artifacts/sentiment-analysis/1
```

The workspace and experiment structure provided logical separation for project tracking.

## 7. Deployment Verification Checklist

After deploying a new Cloud Run revision, verify the following:

| Check | Expected result |
|---|---|
| Cloud Run revision | Ready |
| Container startup | No startup or port-binding errors |
| MLflow server | Responds to requests |
| Cloud SQL attachment | Connected |
| PostgreSQL backend | No connection exhaustion errors |
| Secret Manager | Required secrets available |
| GCS artifact storage | Artifact upload and download work |
| Authentication | Admin login works |
| Workspace support | Intended workspace is accessible |

A successful Cloud Run deployment alone does not prove that PostgreSQL writes and GCS artifact operations work correctly. Create a test experiment, log a small artifact, and verify that it can be retrieved.

## 8. Key Learnings

1. A successful container deployment does not guarantee that all backend integrations are functional.
2. Cloud Run and Cloud SQL must be configured with the correct connection attachment and service identity.
3. Small Cloud SQL instances can run out of database connections when application workers and connection pools are not sized appropriately.
4. Database connection pool settings should be considered alongside the MLflow worker count.
5. Use Secret Manager rather than hardcoding credentials in Dockerfiles or source code.
6. Keep the MLflow server image version pinned for reproducible deployments.
7. Artifact proxying simplifies artifact access through the tracking server.
8. Verify PostgreSQL metadata operations and GCS artifact operations independently.

## 9. Final Status and Follow-up

| Area | Status |
|---|---|
| Custom MLflow Docker image | Configured |
| Artifact Registry | Configured |
| Cloud Run deployment | Deployed |
| Cloud SQL Unix socket attachment | Configured |
| PostgreSQL backend | Configured |
| Secret Manager integration | Configured |
| GCS artifact storage | Configured |
| Database connection exhaustion | Root cause identified; mitigation investigated |
| End-to-end artifact verification | Verify against the current deployed revision |

**Conclusion:** The centralized MLflow Tracking Server was deployed using Cloud Run, Cloud SQL PostgreSQL, and GCS. The deployment investigation also highlighted the importance of sizing database connection pools and worker counts according to the Cloud SQL instance capacity.

---

*Documentation based on the MLflow infrastructure deployment and troubleshooting performed during the YouTube Sentiment Insights MLOps project.*
