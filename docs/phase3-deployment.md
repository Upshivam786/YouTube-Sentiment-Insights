# Phase 3 deployment runbook: HTTPS, Secret Manager, sign-in, rate limits

This runbook takes the API from cluster-internal to a public HTTPS endpoint that only allowlisted Google accounts can use. Public exposure uses a **GKE Ingress** (`gce` class), which provisions a global external Application Load Balancer.

> **Status:** the public endpoint is **live** at `https://sentiment-api.vipani.ai`. Verified from outside the cluster: `GET /health` returns `200`, HTTP redirects to HTTPS (`301`), the protected endpoints (`/model-info`, `/predict`, `/analyze-video`) return `401` without a token, and `/docs` / `/openapi.json` return `404`. The running Deployment serves the Phase-3 authenticated image. **Not yet verified end-to-end:** that a valid Google ID token for an email *not* on the allowlist receives `403` (see the note under [Verifying from outside the cluster](#verifying-from-outside-the-cluster)). This document remains the reference for how the configuration was built and how to operate it.

Values in `<angle brackets>` are placeholders. Real email addresses and the OAuth client secret (if one is ever shown) are never committed.

## Architecture

```
HTTP/HTTPS client
      │
      ▼
Global external Application Load Balancer  (GKE Ingress, class "gce")
  static IP  sentiment-api-ip  (8.232.10.154)
  cert       sentiment-api-cert  (pre-shared Compute SSL certificate)
  host       sentiment-api.vipani.ai
  FrontendConfig sentiment-api-frontend → HTTP (80) 301-redirects to HTTPS (443)
  exact paths only: /health /model-info /predict /analyze-video
      │  (NEG, container-native load balancing)
      ▼
sentiment-api-service  (ClusterIP :80 → :8000)
  BackendConfig sentiment-api-backend → 90 s timeout, /health:8000 check, access logging
      │
      ▼
sentiment-api pods (FastAPI)  ← youtube-api-key via Secret Manager CSI volume
```

Any path that is not one of the four exact paths (including FastAPI's `/docs` and `/openapi.json`) has no Ingress rule and returns 404 at the load balancer.

## Already-created GCP resources

These exist in project `bluet-terra` (region `asia-south1`, cluster `sentiment-analysis-gke`) and are **reused by name** — do not recreate or modify them.

| Resource | Name / value | Notes |
|---|---|---|
| Global static IPv4 | `sentiment-api-ip` → `8.232.10.154` | Referenced by the Ingress |
| Compute SSL certificate | `sentiment-api-cert` | Referenced as a pre-shared cert by the Ingress |
| Public hostname | `sentiment-api.vipani.ai` | DNS record still required (see below) |
| Secret Manager secret | `youtube-api-key` | Readable by the workload identity SA; mounted via CSI |
| GKE Secret Manager CSI add-on | (cluster feature) | Already enabled |
| OAuth client (Web application) | client ID in `chrome-extension/config.js` | Public value, not a secret |

## Created by CD (Kubernetes manifests in `k8s/`)

CD applies these on a push to `main` (see `.github/workflows/mlops-cicd-ct.yaml`). They do **not** create new GCP infrastructure; they configure the load balancer against the resources above.

| Kind | Name | File |
|---|---|---|
| `SecretProviderClass` | `sentiment-api-secrets` | `k8s/secretproviderclass.yaml` |
| `HorizontalPodAutoscaler` | `sentiment-api-hpa` | `k8s/hpa.yaml` |
| `FrontendConfig` | `sentiment-api-frontend` | `k8s/frontendconfig.yaml` |
| `BackendConfig` | `sentiment-api-backend` | `k8s/backendconfig.yaml` |
| `Ingress` | `sentiment-api-ingress` | `k8s/ingress.yaml` |
| `Deployment` | `sentiment-api` | `k8s/deployment.yaml` (image SHA substituted) |

The existing `Service` is **not** reapplied. CD instead associates the BackendConfig with a scoped annotation so the controller-managed NEG annotation is preserved:

```bash
kubectl annotate service sentiment-api-service \
  cloud.google.com/backend-config='{"default":"sentiment-api-backend"}' --overwrite
```

The old Gateway API manifests (`k8s/gateway.yaml`, `httproute.yaml`, `backendpolicy.yaml`, `healthcheckpolicy.yaml`) are no longer applied by CD. They remain in the repository for history and can be removed in a later cleanup.

### Routing and HTTPS redirect

- **Exact-path routing.** The Ingress defines one `pathType: Exact` rule per endpoint (`/health`, `/model-info`, `/predict`, `/analyze-video`) under host `sentiment-api.vipani.ai`, each routed to `sentiment-api-service:80`. There is no default backend, so unmatched paths get the load balancer's 404.
- **HTTP-to-HTTPS redirect.** `kubernetes.io/ingress.allow-http: "true"` keeps HTTP listening on port 80; the FrontendConfig `redirectToHttps` then returns a 301 to HTTPS. TLS is terminated with the pre-shared certificate `sentiment-api-cert`.
- **Backend behaviour.** The BackendConfig sets a 90 s backend timeout (an analysis can fetch up to 10 pages from YouTube and score up to 1,000 comments), an HTTP health check on `/health` port 8000 (the default `/` check returns 404 on this API), and access logging at full sample rate (`1.0`).

### Abuse / rate limiting

Rate limiting is enforced **in the application** (`api/rate_limit.py`): each signed-in user may start 30 cache-miss analyses per hour. **No Cloud Armor policy** is configured or referenced by this architecture.

## Steps still required

### A. DNS (required before the certificate can serve)

Point the hostname at the static IP. `vipani.ai` is a real domain, so this is a manual DNS change (unlike an automatic `sslip.io` name):

```
sentiment-api.vipani.ai.  A  8.232.10.154
```

If `sentiment-api-cert` is a Google-managed certificate, it provisions and becomes `ACTIVE` only after DNS resolves to the IP and the load balancer is serving (typically 15–60 minutes). A self-managed certificate does not need this but its SAN must cover the hostname.

### B. API configuration (ConfigMap)

The API fails closed without its auth settings. Find the deploy service account's email so CT can call the protected endpoints:

```bash
PROJECT_ID=bluet-terra
REGION=asia-south1
CLUSTER=sentiment-analysis-gke
gh variable get GCP_DEPLOY_SERVICE_ACCOUNT
```

Add the auth and rate-limit settings. Typing the values at a prompt keeps them out of shell history:

```bash
read -r -p "OAuth client ID: " CLIENT_ID
read -r -p "Allowed emails (comma-separated, include the deploy service account): " EMAILS
kubectl patch configmap sentiment-api-config -n default --type merge -p "$(printf \
  '{"data":{"AUTH_MODE":"google","AUTH_AUDIENCES":"%s,sentiment-api-ct","AUTH_ALLOWED_EMAILS":"%s","ANALYZE_RATE_LIMIT_PER_HOUR":"30"}}' \
  "$CLIENT_ID" "$EMAILS")"
unset CLIENT_ID EMAILS
```

CT authenticates with an ID token for the deploy service account, minted through Workload Identity Federation. If CT fails with a permission error from that step, grant the WIF principal `roles/iam.serviceAccountOpenIdTokenCreator` on the deploy service account.

### C. Extension configuration

`chrome-extension/config.js` already targets production:

- `production.baseUrl` is `https://sentiment-api.vipani.ai`.
- `GOOGLE_OAUTH_CLIENT_ID` is set.
- `REQUEST_TIMEOUT_MS` is `120000` (120 s), kept above the 90 s backend timeout.

`BACKEND` stays `"local"` for development; set it to `"production"` only when building the production extension. The OAuth client's authorized redirect URI must be `https://<extension-id>.chromiumapp.org/` (the extension ID comes from the `key` in `manifest.json`).

### D. Deploy

Merge to `main`; CD applies the manifests (SecretProviderClass → HPA → FrontendConfig → BackendConfig → annotate Service → Ingress → Deployment), waits for rollout, then runs CT against the in-cluster Service.

Watch the Ingress and the certificate (replace with the real cert state command for your cert type):

```bash
kubectl get ingress sentiment-api-ingress -n default
kubectl describe ingress sentiment-api-ingress -n default | grep -A3 -i "annotations\|events"
```

## Verifying from outside the cluster

The following checks have been run against the live endpoint and returned the results shown:

```bash
HOST=sentiment-api.vipani.ai
curl -sI "http://$HOST/health" | head -1                             # 301 redirect to HTTPS ✓
curl -s  "https://$HOST/health"                                      # {"status":"healthy",...} ✓
curl -s -o /dev/null -w '%{http_code}\n' "https://$HOST/model-info"  # 401 (no token) ✓
curl -s -o /dev/null -w '%{http_code}\n' "https://$HOST/predict"     # 401 (no token) ✓
curl -s -o /dev/null -w '%{http_code}\n' "https://$HOST/docs"        # 404 (not routed) ✓
```

Then, in the extension (with `BACKEND = "production"`):

1. Sign in with an allowed account and analyze a video: **verified** — authorized users have signed in and received `200` analyses.
2. Sign in with an account that isn't on the allowlist: expect "Account not allowed" (`403`). **Not yet verified end-to-end.** The `403` path is covered by unit tests (`tests/test_auth.py`), but reproducing it against the live API needs a real Google ID token for an unlisted identity, which requires IAM permissions (`roles/iam.serviceAccountTokenCreator` to mint a token with an audience in `AUTH_AUDIENCES`) that are not currently granted. Until that test runs, treat live `403` enforcement as designed and unit-tested, not end-to-end verified.

## Clean up the old key copy

Once pods read the key from Secret Manager, check that the mounted file is present (this prints no value), then remove the key from the Kubernetes Secret:

```bash
kubectl exec deploy/sentiment-api -n default -- sh -c \
  'test -s "$YOUTUBE_API_KEY_FILE" && echo "key file present"'
kubectl patch secret sentiment-api-secret -n default --type json \
  -p '[{"op":"remove","path":"/data/YOUTUBE_API_KEY"}]'
```

## Rollback

| Undo | How |
|---|---|
| Stop public access (keeps everything else) | `kubectl delete ingress sentiment-api-ingress -n default` (CD re-applies it on the next deploy unless `k8s/ingress.yaml` is removed from the workflow too) |
| Remove the monthly cost | Delete the Ingress as above (which tears down the load balancer), then `gcloud compute addresses delete sentiment-api-ip --global` if the IP is no longer needed |
| Re-open the API without auth | Not recommended on a public endpoint. Use `AUTH_MODE=disabled` only for a cluster-internal deployment. |
