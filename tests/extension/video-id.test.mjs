// Run with: node --test tests/extension/*.test.mjs
import assert from "node:assert/strict";
import { test } from "node:test";

import {
  extractVideoId,
  isValidVideoId,
  isYouTubeUrl,
} from "../../chrome-extension/video-id.js";

const ID = "dQw4w9WgXcQ";

test("extracts IDs from watch, shorts and live URLs", () => {
  const cases = [
    `https://www.youtube.com/watch?v=${ID}`,
    `https://www.youtube.com/watch?v=${ID}&t=42s&list=PL123`,
    `https://www.youtube.com/watch?feature=share&v=${ID}`,
    `https://youtube.com/watch?v=${ID}`,
    `https://m.youtube.com/watch?v=${ID}`,
    `https://www.youtube.com/shorts/${ID}`,
    `https://www.youtube.com/shorts/${ID}?feature=share`,
    `https://www.youtube.com/live/${ID}`,
    `https://www.youtube.com/live/${ID}?si=abc`,
    `https://www.youtube.com/watch?v=a_b-C1d2E3f#comments`,
  ];
  for (const url of cases) {
    const expected = url.includes("a_b-C1d2E3f") ? "a_b-C1d2E3f" : ID;
    assert.equal(extractVideoId(url), expected, url);
  }
});

test("returns null for non-video YouTube pages", () => {
  for (const url of [
    "https://www.youtube.com/",
    "https://www.youtube.com/results?search_query=cats",
    "https://www.youtube.com/@somechannel",
    "https://www.youtube.com/@somechannel/videos",
    "https://www.youtube.com/channel/UC1234567890",
    "https://www.youtube.com/playlist?list=PL123",
    "https://www.youtube.com/feed/subscriptions",
    "https://www.youtube.com/shorts/",
    "https://www.youtube.com/watch",
  ]) {
    assert.equal(extractVideoId(url), null, url);
  }
});

test("rejects malformed IDs and lookalike hosts", () => {
  for (const url of [
    "https://www.youtube.com/watch?v=short",
    "https://www.youtube.com/watch?v=dQw4w9WgXcQX",
    "https://www.youtube.com/watch?v=dQw4w9WgX%3Cs",
    "https://www.youtube.com/shorts/bad$id12345",
    `http://www.youtube.com/watch?v=${ID}`,
    `https://www.youtube.com.evil.example/watch?v=${ID}`,
    `https://evil.example/watch?v=${ID}`,
    `https://youtu.be/${ID}`,
    `https://www.youtube.com/embed/${ID}`,
    "chrome://extensions/",
    "",
    "not a url",
    undefined,
    null,
  ]) {
    assert.equal(extractVideoId(url), null, String(url));
  }
});

test("isYouTubeUrl distinguishes YouTube from other pages", () => {
  assert.equal(isYouTubeUrl("https://www.youtube.com/"), true);
  assert.equal(isYouTubeUrl("https://www.youtube.com/@channel"), true);
  assert.equal(isYouTubeUrl("https://example.com/"), false);
  assert.equal(isYouTubeUrl("chrome://newtab/"), false);
  assert.equal(isYouTubeUrl(undefined), false);
});

test("isValidVideoId matches the backend pattern", () => {
  assert.equal(isValidVideoId(ID), true);
  assert.equal(isValidVideoId("a_b-C1d2E3f"), true);
  assert.equal(isValidVideoId("abc"), false);
  assert.equal(isValidVideoId("abc defghij"), false);
  assert.equal(isValidVideoId(12345678901), false);
});
