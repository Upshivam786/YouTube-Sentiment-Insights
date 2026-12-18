// Run with: node --test tests/extension/*.test.mjs
import assert from "node:assert/strict";
import { test } from "node:test";

import {
  AuthError,
  buildAuthUrl,
  decodeJwtPayload,
  isTokenUsable,
  parseAuthRedirect,
  randomNonce,
  tokenEmail,
} from "../../chrome-extension/auth-utils.js";

function b64url(value) {
  return Buffer.from(JSON.stringify(value)).toString("base64url");
}

// Unsigned test token: the extension never verifies signatures (the backend does).
function fakeToken(payload) {
  return `${b64url({ alg: "RS256" })}.${b64url(payload)}.signature`;
}

const REDIRECT = "https://abcdefghijklmnopabcdefghijklmnop.chromiumapp.org/";

test("decodeJwtPayload reads base64url payloads, including non-ASCII", () => {
  const token = fakeToken({ email: "user@example.com", name: "Zoë", exp: 10 });
  assert.deepEqual(decodeJwtPayload(token), { email: "user@example.com", name: "Zoë", exp: 10 });
  assert.equal(tokenEmail(token), "user@example.com");
});

test("decodeJwtPayload rejects malformed tokens", () => {
  for (const bad of [undefined, null, "", "a.b", "a..c", "a.!!!.c", `x.${b64url([1])}.y`, 42]) {
    assert.equal(decodeJwtPayload(bad), null, String(bad));
  }
  assert.equal(tokenEmail("not-a-token"), null);
});

test("isTokenUsable needs an expiry beyond the safety margin", () => {
  const now = 1_000_000;
  assert.equal(isTokenUsable(fakeToken({ exp: now / 1000 + 3600 }), now), true);
  assert.equal(isTokenUsable(fakeToken({ exp: now / 1000 + 30 }), now), false);
  assert.equal(isTokenUsable(fakeToken({ exp: now / 1000 - 1 }), now), false);
  assert.equal(isTokenUsable(fakeToken({}), now), false);
  assert.equal(isTokenUsable(undefined, now), false);
});

test("randomNonce is hex and unique", () => {
  const a = randomNonce();
  assert.match(a, /^[0-9a-f]{32}$/);
  assert.notEqual(a, randomNonce());
});

test("buildAuthUrl requests an ID token with the right parameters", () => {
  const url = new URL(buildAuthUrl({
    clientId: "client-id", redirectUri: REDIRECT, nonce: "n1", interactive: true,
  }));
  assert.equal(url.origin + url.pathname, "https://accounts.google.com/o/oauth2/v2/auth");
  assert.equal(url.searchParams.get("client_id"), "client-id");
  assert.equal(url.searchParams.get("response_type"), "id_token");
  assert.equal(url.searchParams.get("redirect_uri"), REDIRECT);
  assert.equal(url.searchParams.get("scope"), "openid email");
  assert.equal(url.searchParams.get("nonce"), "n1");
  assert.equal(url.searchParams.get("prompt"), "select_account");

  const silent = new URL(buildAuthUrl({
    clientId: "client-id", redirectUri: REDIRECT, nonce: "n1", interactive: false,
  }));
  assert.equal(silent.searchParams.get("prompt"), "none");
});

test("parseAuthRedirect returns the token when the nonce matches", () => {
  const token = fakeToken({ email: "user@example.com", nonce: "n1", exp: 1 });
  const result = parseAuthRedirect(`${REDIRECT}#id_token=${token}&authuser=0`, "n1");
  assert.deepEqual(result, { idToken: token, email: "user@example.com" });
});

test("parseAuthRedirect rejects a nonce mismatch, errors and garbage", () => {
  const token = fakeToken({ email: "user@example.com", nonce: "other" });
  const cases = [
    [`${REDIRECT}#id_token=${token}`, "nonce_mismatch"],
    [`${REDIRECT}#error=access_denied`, "cancelled"],
    [`${REDIRECT}#error=interaction_required`, "sign_in_failed"],
    [`${REDIRECT}#state=x`, "bad_redirect"],
    ["not a url", "bad_redirect"],
  ];
  for (const [url, code] of cases) {
    assert.throws(() => parseAuthRedirect(url, "n1"),
      (error) => error instanceof AuthError && error.code === code, url);
  }
});
