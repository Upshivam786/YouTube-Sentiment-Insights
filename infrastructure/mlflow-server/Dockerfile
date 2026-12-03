
FROM ghcr.io/mlflow/mlflow:v3.18.0-full

RUN pip install --no-cache-dir \
    "mlflow[auth]==3.18.0" \
    google-cloud-storage \
    psycopg2-binary

COPY entrypoint.sh /entrypoint.sh

RUN chmod 755 /entrypoint.sh

EXPOSE 5000

ENTRYPOINT ["/entrypoint.sh"]
