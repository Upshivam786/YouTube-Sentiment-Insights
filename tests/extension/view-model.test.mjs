// Run with: node --test tests/extension/*.test.mjs
import assert from "node:assert/strict";
import { test } from "node:test";

import {
  breakdownRows,
  commentUrl,
  describeApiError,
  describeAuthError,
  describeNetworkError,
  formatCount,
  formatNetScore,
  formatPercent,
  formatPeriod,
} from "../../chrome-extension/view-model.js";

test("breakdownRows orders negative, neutral, positive and computes shares", () => {
  const rows = breakdownRows({ counts: { Positive: 2, Negative: 1, Neutral: 1 } });
  assert.deepEqual(rows.map((r) => r.name), ["Negative", "Neutral", "Positive"]);
  assert.deepEqual(rows.map((r) => r.count), [1, 1, 2]);
  assert.deepEqual(rows.map((r) => r.share), [25, 25, 50]);
});

test("breakdownRows handles missing or empty data", () => {
  assert.deepEqual(breakdownRows(undefined).map((r) => r.share), [0, 0, 0]);
  assert.deepEqual(breakdownRows({ counts: { Positive: "x" } }).map((r) => r.count), [0, 0, 0]);
});

test("number formatting", () => {
  assert.equal(formatNetScore(25), "+25");
  assert.equal(formatNetScore(-12.46), "−12.5");
  assert.equal(formatNetScore(0), "0");
  assert.equal(formatNetScore("junk"), "0");
  assert.equal(formatPercent(33.333), "33.3%");
  assert.equal(formatCount(1234), "1,234");
  assert.equal(formatCount(15300), "15.3K");
});

test("formatPeriod formats day and month buckets", () => {
  assert.equal(formatPeriod("2026-03-01", "day"), "Mar 1, 2026");
  assert.equal(formatPeriod("2026-03", "month"), "Mar 2026");
  assert.equal(formatPeriod("weird", "day"), "weird");
});

test("commentUrl builds a YouTube link only from valid IDs", () => {
  assert.equal(
    commentUrl("dQw4w9WgXcQ", "Ugw123_abc-XYZ.1"),
    "https://www.youtube.com/watch?v=dQw4w9WgXcQ&lc=Ugw123_abc-XYZ.1",
  );
  assert.equal(commentUrl("bad", "Ugw123"), null);
  assert.equal(commentUrl("dQw4w9WgXcQ", "javascript:alert(1)"), null);
  assert.equal(commentUrl("dQw4w9WgXcQ", "a\"><img src=x>"), null);
  assert.equal(commentUrl("dQw4w9WgXcQ", undefined), null);
});

test("describeApiError maps backend error codes to friendly copy", () => {
  const quota = describeApiError(503, {
    detail: { error: "youtube_quota_exceeded", message: "server text" },
  });
  assert.equal(quota.title, "YouTube quota reached");

  const notFound = describeApiError(404, { detail: { error: "video_not_found", message: "x" } });
  assert.equal(notFound.title, "Video not found");

  const unknown = describeApiError(502, { detail: { error: "new_code", message: "Readable." } });
  assert.deepEqual(unknown, { title: "Analysis failed", body: "Readable." });

  assert.equal(describeApiError(422, { detail: [{ loc: ["body"] }] }).title, "Invalid request");
  assert.equal(describeApiError(503, { detail: "Model is not loaded." }).body, "Model is not loaded.");
  assert.equal(describeApiError(500, null).body, "The backend returned HTTP 500.");

  const long = describeApiError(500, { detail: "x".repeat(1000) });
  assert.ok(long.body.length <= 301);
});

test("describeNetworkError distinguishes timeouts", () => {
  assert.equal(describeNetworkError({ name: "AbortError" }, "http://localhost:8000").title,
    "Request timed out");
  assert.match(describeNetworkError(new TypeError("Failed to fetch"), "http://localhost:8000").body,
    /localhost:8000/);
});

test("describeApiError covers auth and rate-limit responses", () => {
  const unauth = describeApiError(401, { detail: { error: "unauthenticated", message: "x" } });
  assert.equal(unauth.title, "Sign in required");
  const forbidden = describeApiError(403, { detail: { error: "forbidden", message: "x" } });
  assert.equal(forbidden.title, "Account not allowed");
  const limited = describeApiError(429, { detail: { error: "rate_limited", message: "x" } });
  assert.equal(limited.title, "Hourly limit reached");

  // Status-only fallbacks (e.g. a load balancer or Cloud Armor response without our JSON).
  assert.equal(describeApiError(401, null).title, "Sign in required");
  assert.equal(describeApiError(403, null).title, "Account not allowed");
  assert.equal(describeApiError(429, null).title, "Hourly limit reached");
});

test("describeAuthError maps sign-in failures", () => {
  assert.equal(describeAuthError({ code: "not_configured" }).title, "Sign-in isn't set up");
  assert.equal(describeAuthError({ code: "cancelled" }).title, "Sign-in cancelled");
  assert.equal(describeAuthError({ code: "nonce_mismatch" }).title, "Sign-in failed");
  assert.equal(describeAuthError(undefined).title, "Sign-in failed");
});
