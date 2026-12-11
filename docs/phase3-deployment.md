# Phase 3 deployment runbook: HTTPS, Secret Manager, sign-in, rate limits

This runbook takes the API from cluster-internal to a public HTTPS endpoint that only allowlisted Google accounts can use. Run the steps **in order**. Steps 1–8 must be done before the Phase 3 PR is merged, because CD applies manifests that depend on them, and the API refuses to start without its auth settings.

Values in `<angle brackets>` are placeholders. Real email addresses and the OAuth client secret (if one is ever shown) are never committed.

## What gets created

| Resource | Name | Notes |
|---|---|---|
| Global static IPv4 | `sentiment-api-ip` | Hostname `<ip-with-dashes>.sslip.io` |
| Certificate Manager certificate + map | `sentiment-api-cert`, `sentiment-api-certmap` | Google-managed, load-balancer authorization |
| Secret Manager secret | `youtube-api-key` | Mounted into pods by the GKE Secret Manager add-on |
| Cloud Armor policy | `sentiment-api-armor` | Per-IP throttle, HTTP 429 |
| OAuth consent screen + client | (console) | External, Testing mode, test users only |
| Kubernetes | `Gateway`, `HTTPRoute` ×2, `HealthCheckPolicy`, `GCPBackendPolicy`, `SecretProviderClass` | Applied by CD from `k8s/` |

Approximate cost: **$25–35 per month**, mostly the load balancer's forwarding rule (~$18–20) and Cloud Armor (~$7). Check the pricing calculator for your region.

The project also hosts unrelated workloads. Every resource here uses the `sentiment-api-` prefix; do not modify anything else.

## 0. Shell variables

```bash
PROJECT_ID=bluet-terra
REGION=asia-south1
CLUSTER=sentiment-analysis-gke
PROJECT_NUMBER=$(gcloud projects describe "$PROJECT_ID" --format='value(projectNumber)')
```

## 1. Enable Certificate Manager

```bash
gcloud services enable certificatemanager.googleapis.com --project "$PROJECT_ID"
```

## 2. Reserve the static IP and derive the hostname

```bash
gcloud compute addresses create sentiment-api-ip --global --ip-version=IPV4 --project "$PROJECT_ID"
IP=$(gcloud compute addresses describe sentiment-api-ip --global --project "$PROJECT_ID" --format='value(address)')
HOST="$(echo "$IP" | tr . -).sslip.io"
echo "$HOST"
```

## 3. Google-managed certificate and certificate map

```bash
gcloud certificate-manager certificates create sentiment-api-cert \
  --domains="$HOST" --project "$PROJECT_ID"
gcloud certificate-manager maps create sentiment-api-certmap --project "$PROJECT_ID"
gcloud certificate-manager maps entries create sentiment-api-certmap-entry \
  --map=sentiment-api-certmap --certificates=sentiment-api-cert \
  --hostname="$HOST" --project "$PROJECT_ID"
```

The certificate becomes `ACTIVE` only after the Gateway is serving on the IP (step 10). This typically takes 15–60 minutes.

## 4. YouTube API key in Secret Manager

Create the secret from the local `.env` without printing the key:

```bash
grep -E '^YOUTUBE_API_KEY=' .env | head -1 | cut -d= -f2- \
  | sed -e 's/^["'\'']//' -e 's/["'\'']$//' | tr -d '\r\n' \
  | gcloud secrets create youtube-api-key --replication-policy=automatic \
      --data-file=- --project "$PROJECT_ID"
```

Grant read access on this secret only, to the API's Kubernetes service account:

```bash
gcloud secrets add-iam-policy-binding youtube-api-key --project "$PROJECT_ID" \
  --role=roles/secretmanager.secretAccessor \
  --member="principal://iam.googleapis.com/projects/${PROJECT_NUMBER}/locations/global/workloadIdentityPools/${PROJECT_ID}.svc.id.goog/subject/ns/default/sa/sentiment-api-ksa"
```

`sentiment-api-ksa` is also annotated with the Google service account `sentiment-api-gke@…`. If the volume mount reports a permission error after rollout, grant the same role on this secret to that service account as well.

## 5. Enable the GKE Secret Manager add-on

```bash
gcloud container clusters update "$CLUSTER" --region "$REGION" \
  --enable-secret-manager --project "$PROJECT_ID"
kubectl get crd secretproviderclasses.secrets-store.csi.x-k8s.io
```

## 6. Cloud Armor policy

```bash
gcloud compute security-policies create sentiment-api-armor \
  --description="Per-IP rate limit for sentiment-api" --project "$PROJECT_ID"
gcloud compute security-policies rules create 1000 \
  --security-policy=sentiment-api-armor --project "$PROJECT_ID" \
  --src-ip-ranges="*" --action=throttle \
  --rate-limit-threshold-count=60 --rate-limit-threshold-interval-sec=60 \
  --conform-action=allow --exceed-action=deny-429 --enforce-on-key=IP
```

## 7. OAuth consent screen and client (Google Cloud console)

1. **Google Auth Platform → Branding:** app name *YouTube Sentiment Insights*, your support email.
2. **Audience:** user type **External**, publishing status **Testing**. Add each allowed Google account as a **test user**.
3. **Clients → Create client:** type **Web application**. Under **Authorized redirect URIs** add `https://<extension-id>.chromiumapp.org/`.
   - The extension ID comes from the `key` in `chrome-extension/manifest.json`; `chrome://extensions` shows it once the extension is loaded.
4. Copy the **client ID** (`<number>-<hash>.apps.googleusercontent.com`). It is public, not a secret. The extension does not use the client secret; don't store it anywhere.

## 8. API configuration (ConfigMap)

Find the deploy service account's email, so CT can call the protected endpoints:

```bash
gh variable get GCP_DEPLOY_SERVICE_ACCOUNT
```

Add the auth and rate-limit settings. Typing the emails at a prompt keeps them out of shell history:

```bash
read -r -p "OAuth client ID: " CLIENT_ID
read -r -p "Allowed emails (comma-separated, include the deploy service account): " EMAILS
kubectl patch configmap sentiment-api-config -n default --type merge -p "$(printf \
  '{"data":{"AUTH_MODE":"google","AUTH_AUDIENCES":"%s,sentiment-api-ct","AUTH_ALLOWED_EMAILS":"%s","ANALYZE_RATE_LIMIT_PER_HOUR":"30"}}' \
  "$CLIENT_ID" "$EMAILS")"
unset CLIENT_ID EMAILS
kubectl get configmap sentiment-api-config -n default \
  -o go-template='{{range $k, $v := .data}}{{$k}}{{"\n"}}{{end}}'
```

CT authenticates with an ID token for the deploy service account, minted through Workload Identity Federation. If CT fails with a permission error from that step, grant the WIF principal `roles/iam.serviceAccountOpenIdTokenCreator` on the deploy service account.

## 9. Extension configuration

In `chrome-extension/config.js`:

- Set `production.baseUrl` to `https://<HOST>`.
- Set `GOOGLE_OAUTH_CLIENT_ID`.
- Set `BACKEND = "production"`.

In `manifest.json`, replace `https://0-0-0-0.sslip.io/*` with `https://<HOST>/*`. Commit these with the Phase 3 PR. The hostname and the client ID are not secrets.

## 10. Merge and deploy

Open the PR, wait for CI and the tests, then merge. CD:

1. applies the `SecretProviderClass`, policies, `Gateway` and `HTTPRoute`
2. rolls out the new image
3. runs CT, which checks 401 without a token, 200 and 422 with the CI token, and the positive `/predict` result

Watch the Gateway and the certificate:

```bash
kubectl get gateway sentiment-api-gateway -n default
kubectl describe gateway sentiment-api-gateway -n default | grep -A3 -i "conditions"
gcloud certificate-manager certificates describe sentiment-api-cert \
  --project "$PROJECT_ID" --format='value(managed.state)'
```

## 11. Verify from outside the cluster

```bash
curl -sI "http://$HOST/health" | head -1                    # 301 redirect to HTTPS
curl -s  "https://$HOST/health"                             # {"status":"healthy",...}
curl -s -o /dev/null -w '%{http_code}\n' "https://$HOST/model-info"   # 401
curl -s -o /dev/null -w '%{http_code}\n' "https://$HOST/docs"         # 404 (not routed)
```

Then, in the extension:

1. Sign in with an allowed account and analyze a video: expect 200.
2. Sign in with an account that isn't on the allowlist: expect "Account not allowed" (403).

## 12. Clean up the old key copy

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
| Stop public access (keeps everything else) | `kubectl delete -f k8s/httproute.yaml -f k8s/gateway.yaml` (CD re-applies these on the next deploy unless they are removed from the workflow too) |
| Remove the monthly cost | Delete the Gateway as above, then `gcloud compute security-policies delete sentiment-api-armor` and `gcloud compute addresses delete sentiment-api-ip --global` |
| Re-open the API without auth | Not recommended on a public endpoint. Use `AUTH_MODE=disabled` only for a cluster-internal deployment. |
