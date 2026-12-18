# Documentation

Documentation for **YouTube Sentiment Insights** — an end-to-end MLOps project that classifies the sentiment of YouTube comments and shows the analysis in a Chrome side panel. Start with the [project README](../README.md) for the overview, architecture and quickstart; the pages below go deeper.

## Index

| Document | What it covers |
|---|---|
| [architecture.md](architecture.md) | Components, the `/analyze-video` request flow, the production path (GKE Ingress), and the security model |
| [api.md](api.md) | The HTTP API contract: endpoints, authentication, analytics definitions, errors, caching and rate limiting |
| [development.md](development.md) | Local development: environment variables, running the API, the DVC pipeline and the test suite |
| [ml-pipeline.md](ml-pipeline.md) | The five DVC pipeline stages, their parameters, and MLflow experiment tracking and model registration |
| [chrome-extension.md](chrome-extension.md) | Extension design, permissions, Google sign-in, production packaging, and the manual test checklist |
| [user-onboarding.md](user-onboarding.md) | How to authorize a new user: Google OAuth test users plus the `AUTH_ALLOWED_EMAILS` allowlist |
| [security.md](security.md) | Secrets handling, authentication and authorization, abuse protection, and what callers can and cannot see |
| [phase3-deployment.md](phase3-deployment.md) | Production HTTPS runbook: the GKE Ingress, BackendConfig/FrontendConfig, certificate and DNS, and operations |
| [troubleshooting/](troubleshooting/) | MLflow authentication/workspace issues and Cloud Run deployment notes |

## Current production status

The API is **live** at `https://sentiment-api.vipani.ai`, exposed through a GKE Ingress (a global external Application Load Balancer). Unauthenticated and invalid-token requests to the protected endpoints are rejected with `401`; `/health` is public. Authenticated access uses Google ID tokens with an email allowlist. See [Known limitations](../README.md#known-limitations) for what has and has not been verified end-to-end.
