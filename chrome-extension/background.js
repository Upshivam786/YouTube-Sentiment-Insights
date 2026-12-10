// Service worker: opens the side panel from the toolbar button and tells an
// open side panel when the video in a tab changes.
//
// YouTube is a single-page app: moving between videos changes the URL via
// the History API without a page load. tabs.onUpdated reports those URL
// changes (changeInfo.url), so no content script is needed.

import { extractVideoId, isYouTubeUrl } from "./video-id.js";

chrome.sidePanel
  .setPanelBehavior({ openPanelOnActionClick: true })
  .catch((error) => console.warn("Could not set side panel behavior:", error));

function describeTab(tab) {
  const url = tab && typeof tab.url === "string" ? tab.url : "";
  return {
    type: "tab-video-changed",
    tabId: tab?.id ?? null,
    windowId: tab?.windowId ?? null,
    active: Boolean(tab?.active),
    isYouTube: isYouTubeUrl(url),
    videoId: extractVideoId(url),
  };
}

function notifySidePanel(tab) {
  // Rejects with "Receiving end does not exist" when no panel is open; that
  // is expected and safe to ignore.
  chrome.runtime.sendMessage(describeTab(tab)).catch(() => {});
}

chrome.tabs.onUpdated.addListener((tabId, changeInfo, tab) => {
  if (changeInfo.url !== undefined || changeInfo.status === "complete") {
    notifySidePanel(tab);
  }
});

chrome.tabs.onActivated.addListener(({ tabId }) => {
  chrome.tabs
    .get(tabId)
    .then(notifySidePanel)
    .catch(() => {});
});

chrome.windows.onFocusChanged.addListener((windowId) => {
  if (windowId === chrome.windows.WINDOW_ID_NONE) {
    return;
  }
  chrome.tabs
    .query({ active: true, windowId })
    .then(([tab]) => tab && notifySidePanel(tab))
    .catch(() => {});
});
