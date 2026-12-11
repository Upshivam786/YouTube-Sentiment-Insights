// Side panel: detects the video in the active tab, calls the backend's
// POST /analyze-video, and renders the results.
//
// Security: every value from the API (comment text especially) is rendered
// with textContent or created elements. Never use innerHTML here.

import { API_BASE_URL, REQUEST_TIMEOUT_MS, REQUIRES_AUTH } from "./config.js";
import { AuthError } from "./auth-utils.js";
import { getIdToken, signIn, signOut, signedInEmail } from "./auth.js";
import { extractVideoId, isValidVideoId, isYouTubeUrl } from "./video-id.js";
import {
  SENTIMENT_ORDER,
  breakdownRows,
  commentUrl,
  describeApiError,
  describeAuthError,
  describeNetworkError,
  formatCount,
  formatDecimal,
  formatNetScore,
  formatPercent,
  formatPeriod,
  toNumber,
} from "./view-model.js";

const ORDERS = { relevance: "Top (relevance)", time: "Newest (time)" };
const SEGMENT_LABEL_MIN_SHARE = 12; // print a share inside a block only if it fits
const COMMENT_CLAMP_CHARS = 280;

const els = {
  videoStatus: document.getElementById("video-status"),
  authBar: document.getElementById("auth-bar"),
  authStatus: document.getElementById("auth-status"),
  signInButton: document.getElementById("sign-in-button"),
  signOutButton: document.getElementById("sign-out-button"),
  form: document.getElementById("analyze-form"),
  orderSelect: document.getElementById("order-select"),
  analyzeButton: document.getElementById("analyze-button"),
  message: document.getElementById("message"),
  results: document.getElementById("results"),
  badges: document.getElementById("badges"),
  notices: document.getElementById("notices"),
  netScore: document.getElementById("net-score"),
  summaryTiles: document.getElementById("summary-tiles"),
  breakdownBar: document.getElementById("breakdown-bar"),
  breakdownLegend: document.getElementById("breakdown-legend"),
  breakdownTable: document.getElementById("breakdown-table"),
  trendCaption: document.getElementById("trend-caption"),
  trendEmpty: document.getElementById("trend-empty"),
  trendWrap: document.getElementById("trend-chart-wrap"),
  trendCanvas: document.getElementById("trend-chart"),
  trendTable: document.getElementById("trend-table"),
  engagementTiles: document.getElementById("engagement-tiles"),
  topComments: document.getElementById("top-comments"),
  meta: document.getElementById("meta"),
  tooltip: document.getElementById("tooltip"),
};

const state = {
  windowId: null,
  tabId: null,
  videoId: null,
  isYouTube: false,
  requestSeq: 0,
  controller: null,
  result: null,
  trendChart: null,
};

// --- Safe DOM helpers -------------------------------------------------------

function el(tag, options = {}, children = []) {
  const node = document.createElement(tag);
  if (options.className) node.className = options.className;
  if (options.text !== undefined && options.text !== null) {
    node.textContent = String(options.text);
  }
  if (options.attrs) {
    for (const [name, value] of Object.entries(options.attrs)) {
      node.setAttribute(name, String(value));
    }
  }
  for (const child of children) {
    if (child) node.append(child);
  }
  return node;
}

function setChildren(node, ...children) {
  node.replaceChildren(...children.filter((child) => child !== null && child !== undefined && child !== false));
}

function tile(label, value) {
  return el("div", { className: "tile" }, [
    el("span", { className: "tile-label", text: label }),
    el("span", { className: "tile-value", text: value }),
  ]);
}

function swatch(sentiment) {
  return el("span", {
    className: "swatch",
    attrs: { "data-sentiment": sentiment, "aria-hidden": "true" },
  });
}

function table(headers, rows) {
  const thead = el("thead", {}, [
    el("tr", {}, headers.map((h) => el("th", { text: h, attrs: { scope: "col" } }))),
  ]);
  const tbody = el("tbody", {}, rows.map((row) =>
    el("tr", {}, row.map((cell, i) =>
      el(i === 0 ? "th" : "td", { text: cell, attrs: i === 0 ? { scope: "row" } : {} })))));
  return el("table", {}, [thead, tbody]);
}

// --- Messages ---------------------------------------------------------------

function showMessage(kind, title, body) {
  els.message.className = `message ${kind}`;
  setChildren(
    els.message,
    el("p", { className: "message-title", text: title }),
    body ? el("p", { className: "message-body", text: body }) : null,
  );
  els.message.hidden = false;
}

function hideMessage() {
  els.message.hidden = true;
  els.message.replaceChildren();
}

function showError({ title, body }) {
  showMessage("error", title, body);
}

// --- Sign-in ------------------------------------------------------------------

async function refreshAuth() {
  if (!REQUIRES_AUTH) return;
  let email = null;
  try {
    email = await signedInEmail();
  } catch (error) {
    console.warn("Could not read the sign-in state:", error);
  }
  els.authStatus.textContent = email ? `Signed in as ${email}` : "Not signed in";
  els.signInButton.hidden = Boolean(email);
  els.signOutButton.hidden = !email;
}

async function onSignIn() {
  els.signInButton.disabled = true;
  try {
    await signIn({ interactive: true });
    hideMessage();
  } catch (error) {
    showError(describeAuthError(error));
  } finally {
    els.signInButton.disabled = false;
    await refreshAuth();
  }
}

async function onSignOut() {
  await signOut().catch(() => {});
  await refreshAuth();
}

// --- Video detection ----------------------------------------------------------

function renderVideoStatus() {
  if (state.videoId) {
    els.videoStatus.replaceChildren(
      "Video ",
      el("code", { text: state.videoId }),
    );
  } else if (state.isYouTube) {
    els.videoStatus.textContent =
      "This YouTube page isn't a video. Open a video, Short or live stream to analyze its comments.";
  } else {
    els.videoStatus.textContent = "Open a YouTube video in this window to get started.";
  }
  els.analyzeButton.disabled = !state.videoId;
}

function cancelInFlight() {
  state.requestSeq += 1;
  if (state.controller) {
    state.controller.abort();
    state.controller = null;
  }
  setBusy(false);
}

function applyTab({ tabId, isYouTube, videoId }) {
  const nextVideo = isValidVideoId(videoId) ? videoId : null;
  const videoChanged = nextVideo !== state.videoId;

  state.tabId = tabId ?? null;
  state.isYouTube = Boolean(isYouTube);
  state.videoId = nextVideo;

  if (videoChanged) {
    cancelInFlight();
    clearResults();
    hideMessage();
  }
  renderVideoStatus();
}

async function refreshActiveTab() {
  try {
    const [tab] = await chrome.tabs.query({ active: true, windowId: state.windowId });
    const url = tab?.url ?? "";
    applyTab({ tabId: tab?.id, isYouTube: isYouTubeUrl(url), videoId: extractVideoId(url) });
  } catch (error) {
    console.warn("Could not read the active tab:", error);
    applyTab({ tabId: null, isYouTube: false, videoId: null });
  }
}

function onRuntimeMessage(message) {
  if (!message || message.type !== "tab-video-changed") return;
  if (message.windowId !== state.windowId || !message.active) return;
  applyTab(message);
}

// --- Analysis -----------------------------------------------------------------

function setBusy(busy) {
  els.analyzeButton.disabled = busy || !state.videoId;
  els.analyzeButton.textContent = busy ? "Analyzing…" : "Analyze comments";
  els.form.setAttribute("aria-busy", String(busy));
}

async function analyze(event) {
  event.preventDefault();
  const videoId = state.videoId;
  if (!isValidVideoId(videoId)) return;
  const order = els.orderSelect.value === "time" ? "time" : "relevance";

  cancelInFlight();
  const seq = state.requestSeq;
  const controller = new AbortController();
  state.controller = controller;
  let timer = null;

  clearResults();
  setBusy(true);
  showMessage(
    "loading",
    "Analyzing comments…",
    "Fetching up to 1,000 comments and scoring them. This can take a few seconds.",
  );

  try {
    const headers = { "Content-Type": "application/json" };
    if (REQUIRES_AUTH) {
      // May open the Google sign-in window, so the request timeout starts after it.
      const token = await getIdToken({ interactive: true });
      if (seq !== state.requestSeq) return;
      headers.Authorization = `Bearer ${token}`;
      refreshAuth();
    }
    timer = setTimeout(() => controller.abort(), REQUEST_TIMEOUT_MS);

    const response = await fetch(`${API_BASE_URL}/analyze-video`, {
      method: "POST",
      headers,
      body: JSON.stringify({ video_id: videoId, order }),
      signal: controller.signal,
    });

    let payload = null;
    try {
      payload = await response.json();
    } catch {
      payload = null;
    }

    if (seq !== state.requestSeq) return; // superseded by navigation or a new request

    if (!response.ok) {
      if (response.status === 401 && REQUIRES_AUTH) {
        // The stored token was rejected (expired or revoked): forget it.
        await signOut().catch(() => {});
        refreshAuth();
      }
      showError(describeApiError(response.status, payload));
    } else if (!payload || payload.video_id !== videoId) {
      showError({ title: "Unexpected response", body: "The backend returned data for a different video." });
    } else {
      renderResult(payload);
    }
  } catch (error) {
    if (seq !== state.requestSeq) return;
    showError(error instanceof AuthError
      ? describeAuthError(error)
      : describeNetworkError(error, API_BASE_URL));
  } finally {
    if (timer !== null) clearTimeout(timer);
    if (seq === state.requestSeq) {
      state.controller = null;
      setBusy(false);
    }
  }
}

// --- Rendering ------------------------------------------------------------------

function clearResults() {
  state.result = null;
  if (state.trendChart) {
    state.trendChart.destroy();
    state.trendChart = null;
  }
  hideTooltip();
  els.results.hidden = true;
  for (const node of [els.badges, els.notices, els.summaryTiles, els.breakdownBar,
    els.breakdownLegend, els.breakdownTable, els.trendTable, els.engagementTiles,
    els.topComments]) {
    node.replaceChildren();
  }
  els.netScore.textContent = "";
  els.trendCaption.textContent = "";
  els.meta.textContent = "";
}

function renderResult(data) {
  if (data.status === "comments_disabled") {
    showMessage(
      "info",
      "Comments are turned off",
      "This video has comments disabled, so there's nothing to analyze.",
    );
    return;
  }

  if (toNumber(data.total_comments) === 0) {
    showMessage("info", "No comments yet", "This video doesn't have any top-level comments to analyze.");
    return;
  }

  hideMessage();
  state.result = data;
  // Unhide first: Chart.js sizes the canvas from its (visible) container.
  els.results.hidden = false;

  renderBadges(data);
  renderNotices(data);
  renderSummary(data.sentiment || {});
  renderBreakdown(data.sentiment || {});
  renderTrend(data.trends);
  renderEngagement(data.engagement || {});
  renderTopComments(data);

  const version = data.model_version ? ` v${data.model_version}` : "";
  els.meta.textContent =
    `Model: ${data.model_name ?? "unknown"}${version}. Only top-level comments are analyzed; replies are not.`;
}

function renderBadges(data) {
  setChildren(
    els.badges,
    el("span", { className: "badge", text: `Sorted by ${Object.hasOwn(ORDERS, data.order) ? ORDERS[data.order] : "relevance"}` }),
    el("span", { className: "badge", text: `${formatCount(data.total_comments)} comments` }),
    data.cached ? el("span", { className: "badge", text: "Cached result" }) : null,
  );
}

function renderNotices(data) {
  const notices = [];
  if (data.truncated) {
    notices.push(el("p", { className: "notice" }, [
      el("strong", { text: "Partial analysis. " }),
      `Only the first ${formatCount(data.comment_cap)} top-level comments were analyzed; this video has more.`,
    ]));
  }
  const unscored = toNumber(data.sentiment?.unscored_comments);
  if (unscored > 0) {
    notices.push(el("p", { className: "notice" }, [
      el("strong", { text: `${formatCount(unscored)} unscored. ` }),
      "These comments were empty after text cleanup (for example emoji-only or non-English text) and are left out of the percentages.",
    ]));
  }
  els.notices.replaceChildren(...notices);
}

function renderSummary(sentiment) {
  els.netScore.textContent = formatNetScore(sentiment.net_score);
  els.summaryTiles.replaceChildren(
    tile("Scored comments", formatCount(sentiment.scored_comments)),
    tile("Unscored comments", formatCount(sentiment.unscored_comments)),
  );
}

function renderBreakdown(sentiment) {
  const rows = breakdownRows(sentiment);
  const total = rows.reduce((sum, row) => sum + row.count, 0);

  els.breakdownBar.setAttribute("role", "group");
  els.breakdownBar.setAttribute(
    "aria-label",
    total > 0
      ? `Sentiment breakdown: ${rows.map((r) => `${r.name} ${formatPercent(r.share)}`).join(", ")}`
      : "Sentiment breakdown: no scored comments",
  );

  const segments = rows.filter((row) => row.count > 0).map((row) => {
    const label = `${row.name}: ${formatCount(row.count)} comments (${formatPercent(row.share)})`;
    const segment = el("div", {
      className: "segment",
      text: row.share >= SEGMENT_LABEL_MIN_SHARE ? `${Math.round(row.share)}%` : "",
      attrs: { "data-sentiment": row.name, tabindex: "0", role: "img", "aria-label": label },
    });
    segment.style.flex = `${row.count} 1 0`;
    const lines = [row.name, `${formatCount(row.count)} comments`, `${formatPercent(row.share)} of scored`];
    segment.addEventListener("mouseenter", () => showTooltip(segment, lines));
    segment.addEventListener("focus", () => showTooltip(segment, lines));
    segment.addEventListener("mouseleave", hideTooltip);
    segment.addEventListener("blur", hideTooltip);
    return segment;
  });
  els.breakdownBar.replaceChildren(...segments);

  els.breakdownLegend.replaceChildren(...rows.map((row) =>
    el("li", {}, [swatch(row.name), row.name])));

  els.breakdownTable.replaceChildren(table(
    ["Sentiment", "Comments", "Share"],
    rows.map((row) => [row.name, formatCount(row.count), formatPercent(row.share)]),
  ));
}

function cssVar(name) {
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
}

function renderTrend(trends) {
  if (state.trendChart) {
    state.trendChart.destroy();
    state.trendChart = null;
  }

  const granularity = trends?.granularity === "month" ? "month" : "day";
  const points = Array.isArray(trends?.points) ? trends.points : [];
  els.trendCaption.textContent =
    `Scored comments per ${granularity}, by posting date. Hover a column for details.`;

  els.trendTable.replaceChildren(table(
    ["Period", ...SENTIMENT_ORDER, "Net score"],
    points.map((p) => [
      formatPeriod(p.period, granularity),
      ...SENTIMENT_ORDER.map((name) => formatCount(p.counts?.[name])),
      formatNetScore(p.net_score),
    ]),
  ));

  const chartAvailable = typeof window.Chart === "function";
  els.trendEmpty.hidden = points.length > 0 && chartAvailable;
  els.trendWrap.hidden = !els.trendEmpty.hidden;
  if (!chartAvailable && points.length > 0) {
    els.trendEmpty.textContent = "The chart library failed to load. Use the table view below.";
  }
  if (els.trendWrap.hidden) return;

  const colors = {
    Negative: cssVar("--negative"),
    Neutral: cssVar("--neutral"),
    Positive: cssVar("--positive"),
  };
  const surface = cssVar("--surface");
  const textSecondary = cssVar("--text-secondary");
  const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  // Round only the top end of the topmost non-zero segment in each column.
  const topDatasetIndex = points.map((p) => {
    for (let i = SENTIMENT_ORDER.length - 1; i >= 0; i -= 1) {
      if (toNumber(p.counts?.[SENTIMENT_ORDER[i]]) > 0) return i;
    }
    return -1;
  });

  const datasets = SENTIMENT_ORDER.map((name, datasetIndex) => ({
    label: name,
    data: points.map((p) => toNumber(p.counts?.[name])),
    backgroundColor: colors[name],
    borderColor: surface,
    borderWidth: { top: 2, right: 0, bottom: 0, left: 0 },
    borderSkipped: false,
    borderRadius: (ctx) => (topDatasetIndex[ctx.dataIndex] === datasetIndex
      ? { topLeft: 4, topRight: 4, bottomLeft: 0, bottomRight: 0 }
      : 0),
    maxBarThickness: 24,
  }));

  els.trendCanvas.setAttribute(
    "aria-label",
    `Stacked columns of scored comments per ${granularity} by sentiment across ${points.length} periods. The table view below lists every value.`,
  );

  window.Chart.defaults.font.family = 'system-ui, -apple-system, "Segoe UI", sans-serif';
  state.trendChart = new window.Chart(els.trendCanvas, {
    type: "bar",
    data: {
      labels: points.map((p) => formatPeriod(p.period, granularity)),
      datasets,
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      animation: reducedMotion ? false : { duration: 250 },
      interaction: { mode: "index", intersect: false },
      plugins: {
        legend: {
          position: "top",
          align: "start",
          labels: { boxWidth: 10, boxHeight: 10, color: textSecondary, font: { size: 12 } },
        },
        tooltip: {
          backgroundColor: cssVar("--tooltip-bg"),
          titleColor: cssVar("--tooltip-text"),
          bodyColor: cssVar("--tooltip-text"),
          footerColor: cssVar("--tooltip-text"),
          padding: 8,
          boxPadding: 4,
          callbacks: {
            label: (item) => ` ${item.dataset.label}: ${formatCount(item.raw)}`,
            footer: (items) => {
              const p = points[items[0]?.dataIndex];
              return p ? [`Total: ${formatCount(p.total)}`, `Net score: ${formatNetScore(p.net_score)}`] : [];
            },
          },
        },
      },
      scales: {
        x: {
          stacked: true,
          grid: { display: false },
          border: { color: cssVar("--axis") },
          ticks: { color: textSecondary, maxRotation: 0, autoSkip: true, autoSkipPadding: 8 },
        },
        y: {
          stacked: true,
          beginAtZero: true,
          border: { display: false },
          grid: { color: cssVar("--grid") },
          ticks: { color: textSecondary, precision: 0, maxTicksLimit: 5 },
        },
      },
    },
  });
}

function renderEngagement(engagement) {
  els.engagementTiles.replaceChildren(
    tile("Total likes", formatCount(engagement.total_likes)),
    tile("Avg likes / comment", formatDecimal(engagement.avg_likes_per_comment)),
    tile("Total replies", formatCount(engagement.total_replies)),
    tile("Avg replies / comment", formatDecimal(engagement.avg_replies_per_comment)),
    tile("Comments with replies", formatCount(engagement.comments_with_replies)),
  );
}

function formatDate(value) {
  if (typeof value !== "string") return null;
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return null;
  return date.toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric" });
}

function renderTopComments(data) {
  const comments = Array.isArray(data.top_comments) ? data.top_comments : [];
  els.topComments.replaceChildren(...comments.map((comment) => {
    const sentiment = SENTIMENT_ORDER.includes(comment.sentiment) ? comment.sentiment : "unscored";
    const likes = toNumber(comment.like_count);
    const replies = toNumber(comment.reply_count);
    const date = formatDate(comment.published_at);

    const header = el("div", { className: "comment-header" }, [
      el("span", { className: "comment-sentiment" }, [
        swatch(sentiment),
        sentiment === "unscored" ? "Unscored" : sentiment,
      ]),
      el("span", { text: `${formatCount(likes)} ${likes === 1 ? "like" : "likes"}` }),
      el("span", { text: `${formatCount(replies)} ${replies === 1 ? "reply" : "replies"}` }),
      date ? el("span", { text: date }) : null,
    ]);

    const text = typeof comment.text === "string" ? comment.text : "";
    const body = el("p", { className: "comment-text", text });

    const actions = el("div", { className: "comment-actions" });
    if (text.length > COMMENT_CLAMP_CHARS || text.split("\n").length > 5) {
      body.classList.add("clamped");
      const toggle = el("button", {
        className: "link-button",
        text: "Show more",
        attrs: { type: "button", "aria-expanded": "false" },
      });
      toggle.addEventListener("click", () => {
        const expanded = body.classList.toggle("clamped") === false;
        toggle.textContent = expanded ? "Show less" : "Show more";
        toggle.setAttribute("aria-expanded", String(expanded));
      });
      actions.append(toggle);
    }
    const href = commentUrl(data.video_id, comment.comment_id);
    if (href) {
      const link = el("a", {
        text: "Open on YouTube",
        attrs: { target: "_blank", rel: "noopener noreferrer" },
      });
      link.href = href;
      actions.append(link);
    }

    return el("li", { className: "comment" }, [
      header,
      body,
      actions.childElementCount ? actions : null,
    ]);
  }));
}

// --- Tooltip for the segmented bar -------------------------------------------

function showTooltip(anchor, lines) {
  els.tooltip.replaceChildren(...lines.map((line, i) =>
    el("div", { text: line, attrs: i === 0 ? { style: "font-weight:600" } : {} })));
  els.tooltip.hidden = false;
  const rect = anchor.getBoundingClientRect();
  const tip = els.tooltip.getBoundingClientRect();
  const left = Math.min(
    Math.max(4, rect.left + rect.width / 2 - tip.width / 2),
    window.innerWidth - tip.width - 4,
  );
  const above = rect.top - tip.height - 6;
  els.tooltip.style.left = `${left}px`;
  els.tooltip.style.top = `${above >= 4 ? above : rect.bottom + 6}px`;
}

function hideTooltip() {
  els.tooltip.hidden = true;
}

// --- Startup --------------------------------------------------------------------

async function init() {
  els.form.addEventListener("submit", analyze);

  if (REQUIRES_AUTH) {
    els.authBar.hidden = false;
    els.signInButton.addEventListener("click", onSignIn);
    els.signOutButton.addEventListener("click", onSignOut);
    await refreshAuth();
  }

  els.orderSelect.addEventListener("change", () => {
    const order = els.orderSelect.value;
    if (Object.hasOwn(ORDERS, order)) {
      chrome.storage.local.set({ order }).catch(() => {});
    }
  });

  window.matchMedia("(prefers-color-scheme: dark)").addEventListener("change", () => {
    if (state.result) renderTrend(state.result.trends);
  });

  try {
    const { order } = await chrome.storage.local.get("order");
    if (typeof order === "string" && Object.hasOwn(ORDERS, order)) els.orderSelect.value = order;
  } catch {
    // Storage is optional; keep the default order.
  }

  const currentWindow = await chrome.windows.getCurrent();
  state.windowId = currentWindow.id;

  chrome.runtime.onMessage.addListener(onRuntimeMessage);
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible") refreshActiveTab();
  });

  await refreshActiveTab();
}

init().catch((error) => {
  console.error("Side panel failed to start:", error);
  showError({ title: "Something went wrong", body: "Reload the side panel and try again." });
});
