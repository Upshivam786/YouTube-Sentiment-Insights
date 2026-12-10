// Extract an 11-character YouTube video ID from a YouTube page URL.
//
// Supported:  https://www.youtube.com/watch?v=<id>
//             https://www.youtube.com/shorts/<id>
//             https://www.youtube.com/live/<id>
// Anything else (home, search, channel, playlist pages, other sites)
// returns null.

export const VIDEO_ID_PATTERN = /^[A-Za-z0-9_-]{11}$/;

const YOUTUBE_HOSTS = new Set(["www.youtube.com", "youtube.com", "m.youtube.com"]);
const PATH_ID_PREFIXES = ["shorts", "live"];

export function isValidVideoId(value) {
  return typeof value === "string" && VIDEO_ID_PATTERN.test(value);
}

export function isYouTubeUrl(url) {
  const parsed = safeParse(url);
  return parsed !== null && parsed.protocol === "https:" && YOUTUBE_HOSTS.has(parsed.hostname);
}

export function extractVideoId(url) {
  const parsed = safeParse(url);
  if (!parsed || parsed.protocol !== "https:" || !YOUTUBE_HOSTS.has(parsed.hostname)) {
    return null;
  }

  const segments = parsed.pathname.split("/").filter(Boolean);

  if (segments.length === 1 && segments[0] === "watch") {
    const id = parsed.searchParams.get("v");
    return isValidVideoId(id) ? id : null;
  }

  if (segments.length >= 2 && PATH_ID_PREFIXES.includes(segments[0])) {
    return isValidVideoId(segments[1]) ? segments[1] : null;
  }

  return null;
}

function safeParse(url) {
  if (typeof url !== "string" || url === "") {
    return null;
  }
  try {
    return new URL(url);
  } catch {
    return null;
  }
}
