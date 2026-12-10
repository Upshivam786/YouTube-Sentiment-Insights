# Chrome extension

The extension in `chrome-extension/` is a Manifest V3 side panel. It analyzes the comments on the YouTube video in the active tab by calling the backend's `POST /analyze-video`. It replaces the legacy `yt-chrome-plugin-frontend/`, which stays in the repository unchanged.

## Files

| File | Role |
|---|---|
| `manifest.json` | MV3 manifest: version 2.0.0, Chrome 116 or later, module service worker, side panel |
| `background.js` | Service worker. Opens the panel when the toolbar icon is clicked, and sends a `tab-video-changed` message on URL changes, tab switches and window focus changes |
| `video-id.js` | Extracts the 11-character video ID from a URL |
| `sidepanel.html` / `.css` / `.js` | Panel UI: controls, loading and error states, results |
| `view-model.js` | DOM-free helpers (number formatting, error-to-message mapping), unit-tested with Node |
| `config.js` | `API_BASE_URL` (`http://localhost:8000`) and `REQUEST_TIMEOUT_MS` (60 s) |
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
2. **Analyze comments** sends `{video_id, order}` and shows a loading message until the response arrives or the 60 s timeout passes.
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

## Permissions

| Permission | Why |
|---|---|
| `sidePanel` | Show the side panel |
| `tabs` | Read the active tab's URL to detect the video |
| `storage` | Remember the selected sort order |
| `host_permissions: https://www.youtube.com/*` | YouTube pages |
| `host_permissions: http://localhost:8000/*` | Call the local backend without needing CORS |

There are no content scripts, no remote code and no credentials. If `API_BASE_URL` changes (for example to the Phase 3 HTTPS backend), update `host_permissions` to match.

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
