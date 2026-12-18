# Security

How the project handles secrets, authentication, authorization and abuse. This expands the summary in the [README](../README.md#security-notes) and the model in [architecture.md](architecture.md#security-model). The production API (`https://sentiment-api.vipani.ai`) is exposed through a GKE Ingress; see [phase3-deployment.md](phase3-deployment.md).

## Secrets

- **YouTube API key** lives only on the backend. Locally it comes from the git-ignored `.env`; in GKE the Secret Manager CSI add-on mounts it as a file referenced by `YOUTUBE_API_KEY_FILE`, and read access is granted on that one secret to the workload's service account. The key is sent to YouTube in the `X-Goog-Api-Key` header — never as a URL query parameter — so it never appears in URLs, httpx logs or exception text. `YouTubeClient.__repr__` hides it.
- **MLflow credentials** come from environment variables and are never logged.
- **The extension holds no secrets.** The only values in it are public: the OAuth client ID and the public half of the extension signing `key` in `manifest.json`.
- **Never commit:** `.env` / `.env.*`, `.dvc/config.local`, Kubernetes Secret values, model artifacts (`*.pkl`), extension signing keys (`*.pem`), and packaged builds (`*.zip`, `*.crx`, `dist/`). All of these are git-ignored.

## Authentication

Protected endpoints (`/model-info`, `/predict`, `/analyze-video`) require an `Authorization: Bearer <Google ID token>` header; `/health` is open.

`api/auth.py` verifies, with `google-auth`:

- the **signature** (against Google's published certificates),
- that the token is **unexpired**,
- the **issuer** is Google,
- the **audience** is one of `AUTH_AUDIENCES` (the extension's OAuth client ID, and CI's `sentiment-api-ct`),
- the **email is verified** (`email_verified`).

Verified tokens are cached by hash until shortly before they expire (at most 5 minutes). Tokens and emails are never logged.

**Fails closed.** In the default `AUTH_MODE=google`, the API refuses to start unless both `AUTH_AUDIENCES` and `AUTH_ALLOWED_EMAILS` are set. If authentication was never initialised, protected endpoints return `503`. `AUTH_MODE=disabled` skips authentication and is for **local development only** — never a public endpoint.

Authentication runs **before** request validation and before any YouTube call, so unauthenticated traffic spends no YouTube quota and gets `401` even with an invalid body.

## Authorization (email allowlist)

A valid token is not enough: the token's email must be on `AUTH_ALLOWED_EMAILS` (compared case-insensitively). A valid token for an email that is not on the list receives `403`. The allowlist lives only in the cluster ConfigMap `sentiment-api-config`, not in source control. Adding a user is documented in [user-onboarding.md](user-onboarding.md).

There is a second gate in front of the allowlist: the Google OAuth consent screen is in **Testing** mode, so only configured test users can obtain a token at all.

### Verification status

| Property | Status |
|---|---|
| `/health` reachable without a token (`200`) | Verified (in-cluster and public) |
| Protected endpoints reject no-token / invalid-token requests (`401`) | Verified (in-cluster and public) |
| `/docs`, `/openapi.json` not routed publicly (`404`) | Verified (public) |
| Valid token for an allowlisted user succeeds (`200`) | Verified via the extension by authorized users; unit-tested in `tests/test_auth.py` |
| Valid token for a **non-allowlisted** email is rejected (`403`) | **Unit-tested only** (`tests/test_auth.py`); **not** reproduced end-to-end against the live API |

The live `403` test is outstanding because minting a real Google ID token for an unlisted identity requires IAM permissions (`roles/iam.serviceAccountTokenCreator` to mint a token with an audience in `AUTH_AUDIENCES`) that are not currently granted. Until it runs, treat live `403` enforcement as designed and unit-tested, not end-to-end verified.

## Abuse and quota protection

- **Per-user rate limit** (`api/rate_limit.py`): each signed-in user may start at most `ANALYZE_RATE_LIMIT_PER_HOUR` (default **30**) cache-miss analyses per sliding hour, returning `429` with `Retry-After`. Cached results are always served. The counter is per pod, so with two replicas the effective ceiling can be up to double.
- **No Cloud Armor.** The GKE Ingress does **not** configure a Cloud Armor policy. The per-user limit above is the only abuse protection.
- **Minimal public surface.** Only the four exact API paths are routed; every other path (including `/docs` and `/openapi.json`) returns `404` at the load balancer.
- **Quota.** One `commentThreads.list` call per 100-comment page, at most 10 per analysis (1 quota unit each).

## What callers can see

- YouTube failures are mapped to a fixed set of error codes with fixed messages (see [api.md](api.md#errors)); upstream response bodies, URLs and exception text are never returned.
- Analysis failures return a generic `"Sentiment analysis failed."`
- Inputs are validated: `video_id` must match `^[A-Za-z0-9_-]{11}$`, and `order` must be `relevance` or `time`.

## CORS

CORS is **off by default** — the extension does not need it, because Chrome exempts an extension page from CORS for any origin in its `host_permissions`. `CORS_ORIGINS` accepts only an explicit comma-separated list of `http(s)://` or `chrome-extension://` origins; wildcards are rejected at startup. Cookies are not allowed. CORS controls which browser pages may read responses; it is not authentication, which is why every protected endpoint still checks the token.

## Extension

- Contains no keys or credentials and can reach only YouTube, `http://localhost:8000` and the production HTTPS host.
- The ID token is stored in `chrome.storage.session` (memory only, cleared when the browser closes) and sent only to the configured backend. The extension decodes the token only to show the email and expiry; **the backend performs all verification**.
- All API data, especially comment text, is rendered with `textContent` and created elements; a test (`tests/test_chrome_extension.py`) fails the build if `innerHTML` appears. Chart.js is vendored locally because Manifest V3 forbids remote code.

## CI/CD

GitHub Actions authenticates to Google Cloud with **Workload Identity Federation**, so no service-account key is stored in the repository or in GitHub secrets. The post-deployment test (CT) uses a short-lived ID token for the deploy service account (audience `sentiment-api-ct`), delivered to the in-cluster test Pod on stdin — never printed or placed in the Pod spec.
