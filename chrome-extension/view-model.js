// Pure, DOM-free helpers for the side panel: formatting, error mapping and
// safe link construction. Kept separate so they can be unit-tested in Node.

import { isValidVideoId } from "./video-id.js";

// Display order follows the polarity scale: negative -> neutral -> positive.
export const SENTIMENT_ORDER = ["Negative", "Neutral", "Positive"];

const MAX_MESSAGE_LENGTH = 300;
const COMMENT_ID_PATTERN = /^[A-Za-z0-9_.-]{1,128}$/;

const numberFormat = new Intl.NumberFormat("en-US");
const decimalFormat = new Intl.NumberFormat("en-US", { maximumFractionDigits: 1 });
const compactFormat = new Intl.NumberFormat("en-US", {
  notation: "compact",
  maximumFractionDigits: 1,
});

export function toNumber(value) {
  const n = Number(value);
  return Number.isFinite(n) ? n : 0;
}

export function formatCount(value) {
  const n = toNumber(value);
  return Math.abs(n) >= 10000 ? compactFormat.format(n) : numberFormat.format(n);
}

export function formatDecimal(value) {
  return decimalFormat.format(toNumber(value));
}

export function formatPercent(value) {
  return `${decimalFormat.format(toNumber(value))}%`;
}

export function formatNetScore(value) {
  const n = Math.round(toNumber(value) * 10) / 10;
  if (n > 0) return `+${decimalFormat.format(n)}`;
  if (n < 0) return `−${decimalFormat.format(Math.abs(n))}`;
  return "0";
}

// "2026-03-01" -> "Mar 1, 2026" (day) and "2026-03" -> "Mar 2026" (month).
export function formatPeriod(period, granularity) {
  const text = typeof period === "string" ? period : String(period ?? "");
  const match = /^(\d{4})-(\d{2})(?:-(\d{2}))?$/.exec(text);
  if (!match) return text;
  const [, year, month, day] = match;
  const date = new Date(Date.UTC(Number(year), Number(month) - 1, Number(day ?? 1)));
  if (Number.isNaN(date.getTime())) return text;
  const options = granularity === "month" || !day
    ? { month: "short", year: "numeric", timeZone: "UTC" }
    : { month: "short", day: "numeric", year: "numeric", timeZone: "UTC" };
  return date.toLocaleDateString("en-US", options);
}

// Rows for the breakdown bar and its table, in display order.
export function breakdownRows(sentiment) {
  const counts = (sentiment && sentiment.counts) || {};
  const total = SENTIMENT_ORDER.reduce((sum, name) => sum + toNumber(counts[name]), 0);
  return SENTIMENT_ORDER.map((name) => {
    const count = toNumber(counts[name]);
    return { name, count, share: total > 0 ? (100 * count) / total : 0 };
  });
}

// Link to a specific comment on YouTube, or null if the IDs look wrong.
export function commentUrl(videoId, commentId) {
  if (!isValidVideoId(videoId) || typeof commentId !== "string"
      || !COMMENT_ID_PATTERN.test(commentId)) {
    return null;
  }
  const url = new URL("https://www.youtube.com/watch");
  url.searchParams.set("v", videoId);
  url.searchParams.set("lc", commentId);
  return url.toString();
}

const ERROR_COPY = {
  video_not_found: {
    title: "Video not found",
    body: "YouTube couldn't find this video, or it is private.",
  },
  youtube_quota_exceeded: {
    title: "YouTube quota reached",
    body: "The backend's YouTube API quota is used up. Try again later.",
  },
  youtube_api_not_configured: {
    title: "Backend isn't configured",
    body: "The backend has no YouTube API key. Set YOUTUBE_API_KEY on the server and restart it.",
  },
  youtube_access_denied: {
    title: "YouTube denied access",
    body: "YouTube refused to return comments for this video.",
  },
  youtube_unavailable: {
    title: "YouTube is unavailable",
    body: "The YouTube API is temporarily unavailable. Try again shortly.",
  },
  youtube_timeout: {
    title: "YouTube timed out",
    body: "The YouTube API took too long to respond. Try again.",
  },
  youtube_upstream_error: {
    title: "YouTube returned an error",
    body: "The YouTube API returned an unexpected error.",
  },
  unauthenticated: {
    title: "Sign in required",
    body: "Sign in with an allowed Google account, then try again.",
  },
  forbidden: {
    title: "Account not allowed",
    body: "This Google account isn't on the backend's allowlist. Sign out and use an allowed account.",
  },
  rate_limited: {
    title: "Hourly limit reached",
    body: "You've started too many new analyses this hour. Cached results still work; try a new video later.",
  },
};

const AUTH_ERROR_COPY = {
  not_configured: {
    title: "Sign-in isn't set up",
    body: "Set GOOGLE_OAUTH_CLIENT_ID in config.js and reload the extension.",
  },
  cancelled: {
    title: "Sign-in cancelled",
    body: "Sign in with Google to analyze comments.",
  },
  interaction_required: {
    title: "Sign in required",
    body: "Click \"Sign in with Google\" to continue.",
  },
};

function shortText(value) {
  if (typeof value !== "string") return null;
  const text = value.trim();
  if (!text) return null;
  return text.length > MAX_MESSAGE_LENGTH ? `${text.slice(0, MAX_MESSAGE_LENGTH)}…` : text;
}

// Map an HTTP error from the backend to a { title, body } message.
export function describeApiError(status, payload) {
  const detail = payload && typeof payload === "object" ? payload.detail : undefined;

  if (detail && typeof detail === "object" && !Array.isArray(detail)) {
    const copy = ERROR_COPY[detail.error];
    if (copy) return { ...copy };
    return {
      title: "Analysis failed",
      body: shortText(detail.message) || `The backend returned HTTP ${status}.`,
    };
  }

  if (status === 401) {
    return { ...ERROR_COPY.unauthenticated };
  }
  if (status === 403) {
    return { ...ERROR_COPY.forbidden };
  }
  if (status === 429) {
    return { ...ERROR_COPY.rate_limited };
  }
  if (status === 422) {
    return {
      title: "Invalid request",
      body: "The backend rejected the video ID or sort order.",
    };
  }
  if (status === 503) {
    return {
      title: "Backend not ready",
      body: shortText(detail) || "The sentiment model is not loaded yet.",
    };
  }
  return {
    title: "Analysis failed",
    body: shortText(detail) || `The backend returned HTTP ${status}.`,
  };
}

// Map an AuthError (by code) from the sign-in flow to a { title, body } message.
export function describeAuthError(error) {
  const copy = AUTH_ERROR_COPY[error?.code];
  if (copy) return { ...copy };
  return {
    title: "Sign-in failed",
    body: "Google sign-in didn't complete. Try again.",
  };
}

export function describeNetworkError(error, baseUrl) {
  if (error && error.name === "AbortError") {
    return {
      title: "Request timed out",
      body: "The backend took too long to respond. Try again.",
    };
  }
  return {
    title: "Can't reach the backend",
    body: `Is the API running at ${baseUrl}?`,
  };
}
