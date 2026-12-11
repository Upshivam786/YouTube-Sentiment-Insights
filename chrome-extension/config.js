// Backend configuration for the side panel.
//
// The extension only talks to the backend; it never calls the YouTube API
// directly and never holds a YouTube API key. The key lives on the backend.
//
// Every baseUrl below must also be listed in "host_permissions" in
// manifest.json (a test checks this).

// "local": the API running on this machine (uvicorn on port 8000).
// "production": the GKE deployment over HTTPS (requires Google sign-in).
export const BACKEND = "local";

export const BACKENDS = {
  local: {
    baseUrl: "http://localhost:8000",
    // Set to true if your local API runs with AUTH_MODE=google.
    requiresAuth: false,
  },
  production: {
    // Placeholder until the static IP is reserved: replace 0-0-0-0 with the
    // IP in dashed form (for example 34-120-1-2.sslip.io), here and in
    // manifest.json.
    baseUrl: "https://0-0-0-0.sslip.io",
    requiresAuth: true,
  },
};

export const API_BASE_URL = BACKENDS[BACKEND].baseUrl;
export const REQUIRES_AUTH = BACKENDS[BACKEND].requiresAuth;

// OAuth 2.0 client ID (type "Web application") whose authorized redirect URI
// is https://<extension-id>.chromiumapp.org/. A client ID is public, not a
// secret; leave empty until the OAuth client is created.
export const GOOGLE_OAUTH_CLIENT_ID = "";

// Analysis can fetch up to 1,000 comments and run batch inference.
export const REQUEST_TIMEOUT_MS = 60000;
