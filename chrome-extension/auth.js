// Google sign-in for the side panel, using chrome.identity.launchWebAuthFlow.
//
// The ID token is kept in chrome.storage.session: in memory only, cleared when
// the browser closes, and not readable by web pages or content scripts.

import { GOOGLE_OAUTH_CLIENT_ID } from "./config.js";
import {
  AuthError,
  buildAuthUrl,
  isTokenUsable,
  parseAuthRedirect,
  randomNonce,
  tokenEmail,
} from "./auth-utils.js";

const STORAGE_KEY = "googleIdToken";

export async function getStoredToken() {
  const stored = await chrome.storage.session.get(STORAGE_KEY);
  const token = stored[STORAGE_KEY];
  return isTokenUsable(token, Date.now()) ? token : null;
}

export async function signedInEmail() {
  const token = await getStoredToken();
  return token ? tokenEmail(token) : null;
}

export async function signIn({ interactive }) {
  if (!GOOGLE_OAUTH_CLIENT_ID) {
    throw new AuthError("not_configured");
  }
  const nonce = randomNonce();
  const url = buildAuthUrl({
    clientId: GOOGLE_OAUTH_CLIENT_ID,
    redirectUri: chrome.identity.getRedirectURL(),
    nonce,
    interactive,
  });

  let redirectUrl;
  try {
    redirectUrl = await chrome.identity.launchWebAuthFlow({ url, interactive });
  } catch {
    // Closed window, no Google session for a silent attempt, network error...
    throw new AuthError(interactive ? "cancelled" : "interaction_required");
  }
  if (!redirectUrl) {
    throw new AuthError(interactive ? "cancelled" : "interaction_required");
  }

  const { idToken } = parseAuthRedirect(redirectUrl, nonce);
  await chrome.storage.session.set({ [STORAGE_KEY]: idToken });
  return idToken;
}

// A usable token: the stored one, a silent refresh, or (if allowed) a sign-in
// window.
export async function getIdToken({ interactive }) {
  const stored = await getStoredToken();
  if (stored) return stored;
  try {
    return await signIn({ interactive: false });
  } catch (error) {
    if (!interactive || (error instanceof AuthError && error.code === "not_configured")) {
      throw error;
    }
    return signIn({ interactive: true });
  }
}

export async function signOut() {
  await chrome.storage.session.remove(STORAGE_KEY);
}
