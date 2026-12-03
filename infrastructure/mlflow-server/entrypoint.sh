#!/bin/bash
set -euo pipefail

: "${DB_USER:?DB_USER is required}"
: "${DB_PASSWORD:?DB_PASSWORD is required}"
: "${MLFLOW_AUTH_ADMIN_PASSWORD:?MLFLOW_AUTH_ADMIN_PASSWORD is required}"
: "${MLFLOW_FLASK_SERVER_SECRET_KEY:?MLFLOW_FLASK_SERVER_SECRET_KEY is required}"
: "${DB_HOST:?DB_HOST is required}"
: "${DB_PORT:?DB_PORT is required}"
: "${MLFLOW_ARTIFACTS_BUCKET:?MLFLOW_ARTIFACTS_BUCKET is required}"
: "${MLFLOW_ALLOWED_HOST:?MLFLOW_ALLOWED_HOST is required}"

DB_NAME="${DB_NAME:-mlflow}"

export BACKEND_STORE_URI="$(
python - <<'PY'
import os
from urllib.parse import quote

user = quote(os.environ["DB_USER"], safe="")
password = quote(os.environ["DB_PASSWORD"], safe="")
database = quote(os.environ["DB_NAME"], safe="")
host = os.environ["DB_HOST"]
port = os.environ["DB_PORT"]

print(
    f"postgresql+psycopg2://{user}:{password}"
    f"@{host}:{port}/{database}?sslmode=require"
)
PY
)"

python - <<'PY'
import os

uri = os.environ["BACKEND_STORE_URI"].replace("%", "%%")

with open("/tmp/basic_auth.ini", "w") as f:
    f.write("[mlflow]\n")
    f.write(f"database_uri = {uri}\n")
    f.write("admin_username = admin\n")
    f.write("default_permission = READ\n")
    f.write(
        "authorization_function = "
        "mlflow.server.auth:authenticate_request_basic_auth\n"
    )
    f.write("grant_default_workspace_access = false\n")

os.chmod("/tmp/basic_auth.ini", 0o600)
PY

export MLFLOW_AUTH_CONFIG_PATH=/tmp/basic_auth.ini
export MLFLOW_SQLALCHEMYSTORE_POOL_SIZE=1
export MLFLOW_SQLALCHEMYSTORE_MAX_OVERFLOW=0
export MLFLOW_SQLALCHEMYSTORE_POOL_RECYCLE=1800

echo "Starting MLflow 3.18.0"
echo "Database: ${DB_NAME}"
echo "Database host: ${DB_HOST}:${DB_PORT}"
echo "Artifacts bucket: ${MLFLOW_ARTIFACTS_BUCKET}"

exec mlflow server \
    --host 0.0.0.0 \
    --port "${PORT:-5000}" \
    --backend-store-uri "$BACKEND_STORE_URI" \
    --default-artifact-root "mlflow-artifacts:/" \
    --artifacts-destination "gs://${MLFLOW_ARTIFACTS_BUCKET}" \
    --serve-artifacts \
    --app-name basic-auth \
    --enable-workspaces \
    --allowed-hosts "${MLFLOW_ALLOWED_HOST}" \
    --cors-allowed-origins "https://${MLFLOW_ALLOWED_HOST}" \
    --workers 1
