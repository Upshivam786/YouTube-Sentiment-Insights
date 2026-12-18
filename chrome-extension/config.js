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
    baseUrl: "https://sentiment-api.vipani.ai",
    requiresAuth: true,
  },
};

export const API_BASE_URL = BACKENDS[BACKEND].baseUrl;
export const REQUIRES_AUTH = BACKENDS[BACKEND].requiresAuth;

// OAuth 2.0 Web application client ID. Its authorized redirect URI is
// https://<extension-id>.chromiumapp.org/. This client ID is public, not a secret.
export const GOOGLE_OAUTH_CLIENT_ID = "134023873000-3gsi6nnrrnen7boqekr0isi7qi7g5on0.apps.googleusercontent.com";

// Analysis can fetch up to 1,000 comments and run batch inference. Kept above
// the backend/load-balancer timeout (90 s) so a slow-but-valid response is not
// aborted client-side first.
export const REQUEST_TIMEOUT_MS = 120000;
