// Backend configuration for the side panel.
//
// The extension only talks to this backend; it never calls the YouTube API
// directly and never holds a YouTube API key. The key lives on the backend.
//
// If you change API_BASE_URL, also update "host_permissions" in
// manifest.json so the extension is allowed to reach the new origin.
export const API_BASE_URL = "http://localhost:8000";

// Analysis can fetch up to 1,000 comments and run batch inference.
export const REQUEST_TIMEOUT_MS = 60000;
