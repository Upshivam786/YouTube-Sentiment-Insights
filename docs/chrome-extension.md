# Chrome extension

The extension in `chrome-extension/` is a Manifest V3 side panel. It analyzes the comments on the YouTube video in the active tab by calling the backend's `POST /analyze-video`. It replaces the legacy `yt-chrome-plugin-frontend/`, which stays in the repository unchanged.

## Files

| File | Role |
|---|---|
| `manifest.json` | MV3 manifest: version 2.1.0, Chrome 116 or later, module service worker, side panel, fixed public `key` |
| `background.js` | Service worker. Opens the panel when the toolbar icon is clicked, and sends a `tab-video-changed` message on URL changes, tab switches and window focus changes |
| `video-id.js` | Extracts the 11-character video ID from a URL |
| `sidepanel.html` / `.css` / `.js` | Panel UI: controls, loading and error states, results |
| `view-model.js` | DOM-free helpers (number formatting, error-to-message mapping), unit-tested with Node |
| `config.js` | `BACKEND` (`local` or `production`), each backend's URL and whether it needs sign-in, `GOOGLE_OAUTH_CLIENT_ID`, `REQUEST_TIMEOUT_MS` (120 s) |
| `auth.js` | Google sign-in with `chrome.identity.launchWebAuthFlow`; token kept in `chrome.storage.session` |
| `auth-utils.js` | Pure helpers: OAuth URL, redirect parsing with nonce check, token expiry; unit-tested with Node |
| `vendor/chartjs/` | Chart.js 4, vendored with its license |

## Video detection

YouTube is a single-page app: moving between videos changes the URL through the History API, without loading a new page. The service worker listens to `chrome.tabs.onUpdated` (`changeInfo.url`), so no content script is needed.

Supported URLs (HTTPS only; hosts `www.youtube.com`, `youtube.com` and `m.youtube.com`):

| Pattern | Example |
|---|---|
| `/watch?v=<id>` | `https://www.youtube.com/watch?v=dQw4w9WgXcQ` |
| `/shorts/<id>` | `https://www.youtube.com/shorts/dQw4w9WgXcQ` |
| `/live/<id>` | `https://www.youtube.com/live/dQw4w9WgXcQ` |

On any other page, such as the home page, search results, channels or playlists, the panel shows a hint and keeps **Analyze comments** disabled.

## Panel behaviour

1. The panel shows the detected video ID. The sort order (**Top (relevance)** or **Newest (time)**) is saved in `chrome.storage.local`.
2. **Analyze comments** sends `{video_id, order}` and shows a loading message until the response arrives or the 120 s timeout passes. The timeout is kept above the 90 s backend/load-balancer timeout so a slow but valid response is not aborted client-side first.
3. The results are shown as:
   - badges for sort order, comment count, and "Cached result"
   - notices for truncation (more than 1,000 comments) and unscored comments
   - the net sentiment score and scored/unscored counts
   - a breakdown bar with a hover/focus tooltip and a table view
   - a stacked column chart of comments by sentiment per day or month, with a table view
   - engagement figures
   - the top 10 comments by likes, with "Show more" for long text and a link to each comment on YouTube
4. Comments disabled and zero comments each get their own message instead of the results.
5. Backend errors are mapped to readable messages in `view-model.js` (`describeApiError`, `describeNetworkError`).

Race handling: switching video cancels any request in flight and clears the results. Each request gets a sequence number, so a late response cannot overwrite a newer one. A response is also rejected if its `video_id` doesn't match the current video.

## Sign-in (Phase 3)

When the selected backend has `requiresAuth: true`, the panel shows **Sign in with Google**:

1. `launchWebAuthFlow` opens Google's sign-in page for an OpenID Connect **ID token** (`response_type=id_token`, scope `openid email`, a random `nonce`). It redirects to `https://<extension-id>.chromiumapp.org/`.
2. The panel checks the nonce and stores the token in `chrome.storage.session`. That storage is memory only and cleared when the browser closes.
3. Each analysis sends `Authorization: Bearer <token>`. Shortly before the token expires (after about an hour), the panel refreshes it silently (`prompt=none`); if that fails, it shows the sign-in window again.
4. On `401` the stored token is discarded. `403` means the account isn't on the backend's allowlist; **Sign out** lets you switch accounts.

The request timeout starts only after sign-in finishes. The extension decodes the token only to show the email and to know when it expires; **the backend does all verification**.

### Fixed extension ID

The OAuth client's redirect URI contains the extension ID, so the ID must be the same everywhere. The public `key` in `manifest.json` fixes it: anyone who loads this folder unpacked gets the same ID. The matching private key is kept outside the repository, and `*.pem` files are git-ignored. It is needed only to package a `.crx`.

### Switching to production

`config.js` and `manifest.json` already target the production host `https://sentiment-api.vipani.ai`, and `GOOGLE_OAUTH_CLIENT_ID` is set. The public endpoint is **live**, and authorized users have signed in and successfully analyzed videos through the production extension. To build the production extension:

1. In `config.js`, set `BACKEND = "production"` (it ships as `"local"` for development).
2. Reload the extension in `chrome://extensions`.

The signed-in account must be both a Google OAuth **test user** and on the backend's `AUTH_ALLOWED_EMAILS` allowlist; see [user-onboarding.md](user-onboarding.md).

To produce a shippable copy without editing the tracked source, copy `chrome-extension/` to a build directory under `dist/` (git-ignored) and set `BACKEND = "production"` in the copy only, leaving the committed `config.js` as `"local"`. Keep extension signing keys (`*.pem`) and packaged archives (`*.zip`, `*.crx`) out of source control.

## Permissions

| Permission | Why |
|---|---|
| `sidePanel` | Show the side panel |
| `tabs` | Read the active tab's URL to detect the video |
| `storage` | Remember the selected sort order (local) and the ID token (session only) |
| `identity` | `launchWebAuthFlow` for Google sign-in |
| `host_permissions: https://www.youtube.com/*` | YouTube pages |
| `host_permissions: http://localhost:8000/*` | Call the local backend without needing CORS |
| `host_permissions: https://sentiment-api.vipani.ai/*` | Call the production backend |

There are no content scripts, no remote code and no credentials. Every `baseUrl` in `config.js` must be listed in `host_permissions`; a test checks this.

## Security

- All API data is rendered with `textContent` or created elements, never `innerHTML`. `tests/test_chrome_extension.py` enforces this.
- Comment links are built only from validated IDs (`commentUrl`) and open with `rel="noopener noreferrer"`.
- Error messages from the backend are shortened before they are shown.

## Loading and testing

Steps for loading the unpacked extension are in the [README](../README.md#chrome-extension). Automated tests:

```bash
node --test tests/extension/*.test.mjs     # video-id.js and view-model.js
python -m pytest tests/test_chrome_extension.py -q
```

## Manual test checklist

Record these for each test: video type, sort order, the backend response (for example with `curl` against `/analyze-video`), what the panel showed, and any errors in the panel console (right-click the panel → **Inspect**).

| # | Scenario | What to check | Status |
|---|---|---|---|
| 1 | Public video, Newest | End-to-end flow, summary, breakdown, monthly trend | ✅ Passed |
| 2 | Video from own channel | Video ID, numbers match the API response | ✅ Passed (Test 2) |
| 3 | Video from another channel, Top | Relevance ordering, top comments | ✅ Passed (Test 3) |
| 4 | Short (`/shorts/<id>`) | Video ID detection | ⏳ Pending |
| 5 | Live stream (`/live/<id>`) | Video ID detection, comments | ⏳ Pending |
| 6 | Comments disabled | "Comments are turned off" message | ⏳ Pending |
| 7 | Very few or zero comments | Daily trend buckets, "No comments yet" | ⏳ |
| 8 | More than 1,000 comments | "Partial analysis" notice, response time | ✅ Passed (Test 3) |
| 9 | Same video and order again within 15 min | "Cached result" badge | ✅ Passed (Tests 2, 3) |
| 10 | Switch sort order | New request, different results | ✅ Passed (Test 3) |
| 11 | Navigate to another video with the panel open | Panel resets, new video ID | ⏳ |
| 12 | Backend stopped | "Can't reach the backend" message | ⏳ |

### Recorded results

| Test | Video | Type | Order | Result |
|---|---|---|---|---|
| 1 | `w71RHxAWxaM` | Public `/watch` video | `time` | 132 comments, 132 scored, net +28.8 (35% positive, 59% neutral, 6% negative), monthly trend rendered |
| 2 | `GToyQTGDOS4` | Own channel, `/watch` | `time` | 288 comments (283 scored, 5 unscored), not truncated, net +44.52 (47.35% / 49.82% / 2.83% positive / neutral / negative), monthly trend with 20 points, repeat request returned `cached: true` |
| 3 | `dQw4w9WgXcQ` | External channel, high comment volume | `relevance` and `time` | Capped at 1,000 comments with `truncated: true` and the "Partial analysis" notice; the two orders are cached separately and each returned its own result |

Still to run: Tests 4–6 (Short, live stream, comments disabled), then items 7, 11 and 12 above.
