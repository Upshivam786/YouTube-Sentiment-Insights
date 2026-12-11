// Pure helpers for Google sign-in: building the OAuth URL, reading the
// redirect, and checking ID token expiry. No chrome.* APIs, so they can be
// unit-tested with Node.
//
// The extension only *reads* the token payload (email, expiry, nonce) for its
// own UI decisions. The backend verifies the signature; nothing here is a
// security check on its own.

export const GOOGLE_AUTH_ENDPOINT = "https://accounts.google.com/o/oauth2/v2/auth";
export const TOKEN_EXPIRY_MARGIN_MS = 60_000;

export class AuthError extends Error {
  constructor(code, message) {
    super(message || code);
    this.name = "AuthError";
    this.code = code;
  }
}

function base64UrlDecode(segment) {
  const base64 = segment.replace(/-/g, "+").replace(/_/g, "/");
  const padded = base64 + "=".repeat((4 - (base64.length % 4)) % 4);
  const binary = atob(padded);
  const bytes = Uint8Array.from(binary, (ch) => ch.charCodeAt(0));
  return new TextDecoder().decode(bytes);
}

// Return the decoded JWT payload, or null if the token is malformed.
export function decodeJwtPayload(token) {
  if (typeof token !== "string") return null;
  const parts = token.split(".");
  if (parts.length !== 3 || !parts[1]) return null;
  try {
    const payload = JSON.parse(base64UrlDecode(parts[1]));
    return payload && typeof payload === "object" && !Array.isArray(payload) ? payload : null;
  } catch {
    return null;
  }
}

export function tokenEmail(token) {
  const email = decodeJwtPayload(token)?.email;
  return typeof email === "string" ? email : null;
}

// True if the token has an expiry more than `marginMs` in the future.
export function isTokenUsable(token, nowMs, marginMs = TOKEN_EXPIRY_MARGIN_MS) {
  const exp = decodeJwtPayload(token)?.exp;
  return typeof exp === "number" && exp * 1000 - marginMs > nowMs;
}

export function randomNonce(bytes = 16) {
  const values = new Uint8Array(bytes);
  globalThis.crypto.getRandomValues(values);
  return Array.from(values, (b) => b.toString(16).padStart(2, "0")).join("");
}

// OAuth 2.0 implicit flow for an OpenID Connect ID token. `prompt=none` makes
// silent refreshes fail fast instead of showing UI.
export function buildAuthUrl({ clientId, redirectUri, nonce, interactive }) {
  const url = new URL(GOOGLE_AUTH_ENDPOINT);
  url.searchParams.set("client_id", clientId);
  url.searchParams.set("response_type", "id_token");
  url.searchParams.set("redirect_uri", redirectUri);
  url.searchParams.set("scope", "openid email");
  url.searchParams.set("nonce", nonce);
  url.searchParams.set("prompt", interactive ? "select_account" : "none");
  return url.toString();
}

// Extract the ID token from the redirect URL and check the nonce.
export function parseAuthRedirect(redirectUrl, expectedNonce) {
  let url;
  try {
    url = new URL(redirectUrl);
  } catch {
    throw new AuthError("bad_redirect");
  }
  const params = new URLSearchParams(url.hash.replace(/^#/, ""));
  const error = params.get("error");
  if (error) {
    throw new AuthError(error === "access_denied" ? "cancelled" : "sign_in_failed", error);
  }
  const idToken = params.get("id_token");
  const payload = decodeJwtPayload(idToken);
  if (!payload) throw new AuthError("bad_redirect");
  if (payload.nonce !== expectedNonce) throw new AuthError("nonce_mismatch");
  return { idToken, email: typeof payload.email === "string" ? payload.email : null };
}
