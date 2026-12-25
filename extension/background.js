/*
 * ContextBridge service worker (Manifest V3, no build step).
 *
 * Responsibilities:
 *  - hold configuration (API base, token, pause state, per-source switches,
 *    excluded domains, thresholds) in chrome.storage.local
 *  - accept capture payloads from content scripts and the popup, apply the
 *    privacy/redaction policy once more, and POST them to the ContextBridge API
 *  - queue failed captures (offline, server down, missing token) with bounded
 *    exponential backoff and retry via chrome.alarms
 *  - proxy a few read-only API calls for the popup/options pages so the token
 *    never leaves the extension background
 */
importScripts("lib.js");

const CONFIG_KEY = "cb_config";
const QUEUE_KEY = "cb_queue";
const LAST_KEY = "cb_last";
const MAX_QUEUE = CB.MAX_QUEUE || 30;
const MAX_ATTEMPTS = 6;
const RETRY_DELAYS_MS = [30 * 1000, 2 * 60 * 1000, 10 * 60 * 1000, 30 * 60 * 1000, 2 * 60 * 60 * 1000];
const FETCH_TIMEOUT_MS = 20000;

/* ------------------------------------------------------------------ storage */

async function getStored(key, fallback) {
  try {
    const data = await chrome.storage.local.get(key);
    return data && data[key] !== undefined ? data[key] : fallback;
  } catch (err) {
    return fallback;
  }
}

async function setStored(key, value) {
  await chrome.storage.local.set({ [key]: value });
}

async function getConfig() {
  return CB.normalizeConfig(await getStored(CONFIG_KEY, {}));
}

async function saveConfig(raw) {
  const config = CB.normalizeConfig(raw);
  await setStored(CONFIG_KEY, config);
  await updateBadge(config);
  broadcastConfigChanged();
  return config;
}

function broadcastConfigChanged() {
  try {
    chrome.tabs.query({}, (tabs) => {
      for (const tab of tabs || []) {
        if (!tab || !tab.id) continue;
        chrome.tabs.sendMessage(tab.id, { type: "cb:config-changed" }, () => void chrome.runtime.lastError);
      }
    });
  } catch (err) {
    /* non-fatal */
  }
}

function publicConfig(config) {
  return {
    apiBase: config.apiBase,
    paused: config.paused,
    captureWeb: config.captureWeb,
    captureYouTube: config.captureYouTube,
    captureAiChat: config.captureAiChat,
    excludedDomains: config.excludedDomains,
    redactSecrets: config.redactSecrets,
    minDwellMs: config.minDwellMs,
    minScrollPercent: config.minScrollPercent,
    maxContentChars: config.maxContentChars,
  };
}

async function getQueue() {
  const queue = await getStored(QUEUE_KEY, []);
  return Array.isArray(queue) ? queue.filter((entry) => entry && entry.payload) : [];
}

async function setQueue(queue) {
  await setStored(QUEUE_KEY, queue);
}

async function getLast() {
  return await getStored(LAST_KEY, null);
}

async function recordLast(entry) {
  const last = { at: new Date().toISOString(), ...entry };
  await setStored(LAST_KEY, last);
  try {
    await chrome.storage.session.set({ cb_last_session: last });
  } catch (err) {
    /* session storage is optional */
  }
  await updateBadge();
  return last;
}

/* ------------------------------------------------------------------- badges */

async function updateBadge(explicitConfig) {
  try {
    const config = explicitConfig || (await getConfig());
    const queue = await getQueue();
    const last = await getLast();
    let text = "";
    let color = "#4f46e5";
    let title = "ContextBridge";
    if (config.paused) {
      text = "||";
      color = "#b45309";
      title = "ContextBridge — capture paused";
    } else if (last && last.status === "auth") {
      text = "!";
      color = "#b91c1c";
      title = "ContextBridge — API token required or rejected";
    } else if (queue.length > 0) {
      text = queue.length > 99 ? "99+" : String(queue.length);
      color = "#b45309";
      title = `ContextBridge — ${queue.length} capture(s) waiting to send`;
    }
    await chrome.action.setBadgeText({ text });
    await chrome.action.setBadgeBackgroundColor({ color });
    await chrome.action.setTitle({ title });
  } catch (err) {
    /* badge failures must never break captures */
  }
}

/* --------------------------------------------------------------------- HTTP */

async function fetchWithTimeout(url, options, timeoutMs) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs || FETCH_TIMEOUT_MS);
  try {
    return await fetch(url, { ...options, signal: controller.signal });
  } finally {
    clearTimeout(timer);
  }
}

function authHeaders(config) {
  const headers = { "Content-Type": "application/json" };
  if (config.token) {
    headers["Authorization"] = "Bearer " + config.token;
    headers["X-ContextBridge-Token"] = config.token;
  }
  return headers;
}

/**
 * POST one payload. Never throws: returns
 *   {kind: "ok"|"rejected"|"auth"|"retry"|"error", reason, result}
 */
async function postCapture(config, payload) {
  let res;
  try {
    res = await fetchWithTimeout(
      config.apiBase + "/api/capture/events",
      {
        method: "POST",
        headers: authHeaders(config),
        body: JSON.stringify(payload),
      },
      FETCH_TIMEOUT_MS
    );
  } catch (err) {
    const reason = err && err.name === "AbortError" ? "Request to ContextBridge timed out" : "Cannot reach ContextBridge at " + config.apiBase;
    return { kind: "retry", reason };
  }
  let data = {};
  try {
    data = await res.json();
  } catch (err) {
    data = {};
  }
  if (res.status === 401 || res.status === 403) {
    return { kind: "auth", reason: data.error || "API token required or rejected" };
  }
  if (res.ok) {
    if (data && data.accepted === false) {
      return { kind: "rejected", reason: data.reason || "rejected by ContextBridge", result: data };
    }
    return { kind: "ok", result: data || {} };
  }
  if (res.status === 429 || res.status >= 500) {
    return { kind: "retry", reason: data.error || `ContextBridge returned ${res.status}` };
  }
  return { kind: "error", reason: data.error || `ContextBridge returned ${res.status}` };
}

/* -------------------------------------------------------------- queue/retry */

function retryDelayFor(attempts) {
  const index = Math.max(0, Math.min(RETRY_DELAYS_MS.length - 1, attempts - 1));
  return RETRY_DELAYS_MS[index];
}

function enqueue(queue, entry) {
  if (queue.some((existing) => existing.signature === entry.signature)) return false;
  queue.push(entry);
  while (queue.length > MAX_QUEUE) queue.shift();
  return true;
}

function outcomeMessage(outcome) {
  if (outcome.kind === "ok") {
    const result = outcome.result || {};
    if (result.duplicate) return "Already captured (duplicate skipped)";
    const status = result.status || (result.event && result.event.status) || "processed";
    const items = Array.isArray(result.items) ? result.items.length : 0;
    if (status === "needs_review") return "Saved to the Inbox for review";
    if (status === "filtered") return "Stored in Activity (filtered as low relevance)";
    return `Saved${items ? ` · ${items} item(s)` : ""}${status ? ` · ${String(status).replace(/_/g, " ")}` : ""}`;
  }
  return outcome.reason || "Capture failed";
}

function shapeResult(outcome, extra) {
  const base = { ...(extra || {}) };
  if (outcome.kind === "ok") {
    const result = outcome.result || {};
    return {
      ...base,
      ok: true,
      duplicate: Boolean(result.duplicate),
      status: result.status || (result.event && result.event.status) || "processed",
      accepted: true,
      items: Array.isArray(result.items) ? result.items.length : 0,
      eventId: result.event && result.event.id,
      projectId: result.event && result.event.project_id,
      reason: result.reason || "",
      message: outcomeMessage(outcome),
    };
  }
  if (outcome.kind === "rejected") {
    return { ...base, ok: false, rejected: true, accepted: false, reason: outcome.reason, message: "Rejected: " + outcome.reason };
  }
  if (outcome.kind === "auth") {
    return { ...base, ok: false, auth: true, accepted: false, reason: outcome.reason, message: "API token required or rejected — set it in extension Settings" };
  }
  if (outcome.kind === "retry") {
    return { ...base, ok: false, queued: true, accepted: false, reason: outcome.reason, message: "Queued to retry: " + outcome.reason };
  }
  return { ...base, ok: false, accepted: false, reason: outcome.reason, message: "Failed: " + outcome.reason };
}

async function recordOutcome(outcome, payload, extra) {
  const shaped = shapeResult(outcome, extra);
  let status = "error";
  if (outcome.kind === "ok") {
    const result = outcome.result || {};
    status = result.duplicate ? "duplicate" : (result.status === "needs_review" ? "inbox" : "saved");
  } else if (outcome.kind === "rejected") status = "rejected";
  else if (outcome.kind === "auth") status = "auth";
  else if (outcome.kind === "retry") status = "queued";
  await recordLast({
    status,
    title: (payload && payload.title) || "",
    sourceKind: (payload && payload.source_kind) || "",
    message: shaped.message,
    reason: shaped.reason || "",
    projectId: shaped.projectId || null,
    items: shaped.items || 0,
  });
  return shaped;
}

let flushInFlight = null;

async function flushQueue(options) {
  const force = Boolean(options && options.force);
  if (flushInFlight) return flushInFlight;
  flushInFlight = (async () => {
    const config = await getConfig();
    let queue = await getQueue();
    if (!queue.length) return { ok: true, flushed: 0, remaining: 0 };
    const now = Date.now();
    const keep = [];
    let flushed = 0;
    let lastOutcome = null;
    for (const entry of queue) {
      if (!force && entry.nextAt > now) {
        keep.push(entry);
        continue;
      }
      const outcome = await postCapture(config, entry.payload);
      if (outcome.kind === "ok" || outcome.kind === "rejected" || outcome.kind === "error") {
        lastOutcome = outcome;
        flushed += 1;
        await recordLast({
          status: outcome.kind === "ok" ? (outcome.result && outcome.result.duplicate ? "duplicate" : "saved") : outcome.kind === "rejected" ? "rejected" : "error",
          title: entry.payload.title || "",
          sourceKind: entry.payload.source_kind || "",
          message: outcome.kind === "ok" ? outcomeMessage(outcome) + " (from retry queue)" : "Dropped queued capture: " + (outcome.reason || "failed"),
          reason: outcome.reason || "",
          projectId: (outcome.result && outcome.result.event && outcome.result.event.project_id) || null,
        });
        continue;
      }
      entry.attempts = (entry.attempts || 0) + 1;
      entry.lastError = outcome.reason || "failed";
      if (entry.attempts >= MAX_ATTEMPTS) {
        await recordLast({
          status: "error",
          title: entry.payload.title || "",
          sourceKind: entry.payload.source_kind || "",
          message: `Gave up on queued capture after ${entry.attempts} attempts: ${entry.lastError}`,
          reason: entry.lastError,
        });
        continue;
      }
      entry.nextAt = Date.now() + retryDelayFor(entry.attempts);
      keep.push(entry);
      lastOutcome = outcome;
    }
    await setQueue(keep);
    await updateBadge(config);
    return {
      ok: true,
      flushed,
      remaining: keep.length,
      lastError: lastOutcome && lastOutcome.kind !== "ok" ? lastOutcome.reason : "",
      nextAt: keep.length ? keep[0].nextAt : null,
    };
  })();
  try {
    return await flushInFlight;
  } finally {
    flushInFlight = null;
  }
}

/* ------------------------------------------------------------------ capture */

function kindCategory(payload) {
  const kind = String((payload && payload.source_kind) || "").toLowerCase();
  const source = String((payload && payload.source) || "").toLowerCase();
  if (kind === "selection" || kind === "note" || kind === "manual" || source === "manual") return "manual";
  if (kind === "youtube_video") return "youtube";
  if (kind === "ai_conversation") return "ai_chat";
  return "web";
}

function reRedact(payload, config) {
  if (!config.redactSecrets) return payload;
  const out = { ...payload };
  if (typeof out.title === "string") out.title = CB.redactSecrets(out.title).text;
  if (typeof out.content === "string") out.content = CB.redactSecrets(out.content).text;
  if (out.metadata) out.metadata = CB.redactDeep(out.metadata);
  if (out.context) out.context = CB.redactDeep(out.context);
  return out;
}

/**
 * Main capture entry point. `manual` captures (explicit popup/selection/note)
 * bypass pause and per-source switches; sensitive sites are still refused for
 * page-content captures. A manual marker is attached so the server enforces
 * the same policy (pause/sources/domain exclusions bypassed, sensitive URLs
 * still refused).
 */
async function capture(payload, options) {
  const manual = Boolean(options && options.manual);
  const config = await getConfig();
  if (!payload || typeof payload !== "object") {
    return { ok: false, accepted: false, reason: "Invalid capture payload", message: "Failed: invalid capture payload" };
  }
  if (options && options.projectId) payload = { ...payload, requested_project_id: String(options.projectId) };
  if (manual) {
    // Tell the server this was an explicit action by the user. Manual captures
    // bypass pause/source/exclusion policy there too, while sensitive URLs are
    // still refused.
    payload = {
      ...payload,
      metadata: { ...(payload.metadata || {}), manual_capture: true },
      context: { ...(payload.context || {}), manual: true },
    };
  }
  payload = reRedact(payload, config);

  const kind = String(payload.source_kind || "").toLowerCase();
  const source = String(payload.source || "").toLowerCase();
  const isNote = kind === "note" || source === "manual-note";

  if (!manual) {
    if (config.paused) {
      return await recordOutcome({ kind: "rejected", reason: "capture is paused in the extension" }, payload);
    }
    const category = kindCategory(payload);
    if (category === "web" && !config.captureWeb) return { ok: false, rejected: true, reason: "web capture is disabled", message: "Rejected: web capture is disabled" };
    if (category === "youtube" && !config.captureYouTube) return { ok: false, rejected: true, reason: "YouTube capture is disabled", message: "Rejected: YouTube capture is disabled" };
    if (category === "ai_chat" && !config.captureAiChat) return { ok: false, rejected: true, reason: "AI chat capture is disabled", message: "Rejected: AI chat capture is disabled" };
    if (payload.url) {
      const check = CB.shouldCaptureUrl(payload.url, { manual: false, excludedDomains: config.excludedDomains });
      if (!check.ok) {
        return await recordOutcome({ kind: "rejected", reason: check.reason }, payload);
      }
    } else if (category !== "manual") {
      return { ok: false, rejected: true, reason: "missing_url", message: "Rejected: missing URL" };
    }
  } else if (payload.url && !isNote) {
    // Explicit capture of page content: never allow login/payment/password sites.
    const check = CB.shouldCaptureUrl(payload.url, { manual: true, excludedDomains: [] });
    if (!check.ok) {
      return await recordOutcome({ kind: "rejected", reason: check.reason }, payload);
    }
  }

  const signature = CB.contentSignature(payload);
  const queue = await getQueue();
  if (!manual && queue.some((entry) => entry.signature === signature)) {
    return { ok: false, queued: true, reason: "already queued", message: "Already waiting in the retry queue" };
  }
  const outcome = await postCapture(config, payload);
  if (outcome.kind === "retry" || outcome.kind === "auth") {
    const entry = {
      id: "q_" + Date.now().toString(36) + "_" + Math.random().toString(36).slice(2, 8),
      signature,
      payload,
      manual,
      enqueuedAt: new Date().toISOString(),
      attempts: 1,
      nextAt: Date.now() + (outcome.kind === "auth" ? 60 * 1000 : retryDelayFor(1)),
      lastError: outcome.reason || "",
    };
    enqueue(queue, entry);
    await setQueue(queue);
    return await recordOutcome(outcome, payload);
  }
  if (outcome.kind === "ok") {
    // Drop a stale queued copy of the same capture, if any.
    const filtered = queue.filter((entry) => entry.signature !== signature);
    if (filtered.length !== queue.length) await setQueue(filtered);
  }
  return await recordOutcome(outcome, payload);
}

/* ----------------------------------------------------------- API proxying */

async function apiFetch(config, path, options) {
  const response = await fetchWithTimeout(
    config.apiBase + path,
    { method: (options && options.method) || "GET", headers: authHeaders(config), body: options && options.body },
    FETCH_TIMEOUT_MS
  );
  let data = {};
  try {
    data = await response.json();
  } catch (err) {
    data = {};
  }
  return { response, data };
}

async function apiState() {
  const config = await getConfig();
  try {
    const { response, data } = await apiFetch(config, "/api/state");
    if (response.status === 401 || response.status === 403) {
      return { ok: false, auth: true, status: response.status, error: "API token required or rejected", projects: [] };
    }
    if (!response.ok) {
      return { ok: false, status: response.status, error: data.error || `HTTP ${response.status}`, projects: [] };
    }
    const settings = data.settings || {};
    return {
      ok: true,
      status: response.status,
      projects: Array.isArray(data.projects) ? data.projects.map((p) => ({ id: p.id, name: p.name, item_count: p.item_count })) : [],
      stats: data.stats || {},
      serverPaused: Boolean(settings.capture_paused),
      inbox: Array.isArray(data.inbox) ? data.inbox.length : 0,
      apiBase: config.apiBase,
    };
  } catch (err) {
    return { ok: false, status: 0, offline: true, error: "Cannot reach " + config.apiBase, projects: [] };
  }
}

async function testConnection() {
  const config = await getConfig();
  try {
    const health = await apiFetch(config, "/api/health");
    if (!health.response.ok) {
      return { ok: false, step: "health", error: health.data.error || `Health check returned ${health.response.status}` };
    }
    const state = await apiFetch(config, "/api/state");
    if (state.response.status === 401 || state.response.status === 403) {
      return { ok: false, step: "auth", error: "Server reachable, but the API token is missing or wrong." };
    }
    if (!state.response.ok) {
      return { ok: false, step: "state", error: state.data.error || `State request returned ${state.response.status}` };
    }
    return {
      ok: true,
      message: `Connected to ${config.apiBase} — ${(state.data.projects || []).length} project(s).`,
      projects: (state.data.projects || []).length,
    };
  } catch (err) {
    return { ok: false, step: "network", error: `Cannot reach ${config.apiBase}. Is the ContextBridge dashboard running?` };
  }
}

async function activeTab() {
  try {
    const tabs = await chrome.tabs.query({ active: true, currentWindow: true });
    const tab = tabs && tabs[0];
    if (!tab) return null;
    return { id: tab.id, url: tab.url || "", title: tab.title || "", windowId: tab.windowId };
  } catch (err) {
    return null;
  }
}

async function sendToTab(tabId, message) {
  try {
    return await chrome.tabs.sendMessage(tabId, message);
  } catch (err) {
    return { ok: false, reason: "This page does not allow the ContextBridge helper. Try reloading the page." };
  }
}

async function captureActiveTab(options) {
  const opts = options || {};
  const tab = await activeTab();
  if (!tab || !/^https?:\/\//i.test(tab.url || "")) {
    return { ok: false, reason: "ContextBridge can only capture http(s) web pages.", message: "Only http(s) pages can be captured." };
  }
  const built = await sendToTab(tab.id, {
    type: "cb:capture-now",
    wantTranscript: Boolean(opts.wantTranscript),
  });
  if (!built || !built.ok || !built.payload) {
    const reason = (built && built.reason) || "Could not read this page";
    return { ok: false, reason, message: "Could not capture: " + reason };
  }
  if (opts.projectId) built.payload.requested_project_id = String(opts.projectId);
  return await capture(built.payload, { manual: true });
}

async function saveSelectionFromActiveTab(options) {
  const opts = options || {};
  const tab = await activeTab();
  if (!tab || !/^https?:\/\//i.test(tab.url || "")) {
    return { ok: false, reason: "Select text on an http(s) page first.", message: "Select text on an http(s) page first." };
  }
  const info = await sendToTab(tab.id, { type: "cb:get-selection" });
  if (!info || !info.selection || !String(info.selection).trim()) {
    return { ok: false, reason: "No text is selected on the page.", message: "Select some text on the page first." };
  }
  const config = await getConfig();
  let payload;
  try {
    payload = CB.buildSelectionCapture({
      url: info.url || tab.url,
      pageTitle: info.title || tab.title,
      selection: info.selection,
      projectId: opts.projectId || "",
      redact: config.redactSecrets !== false,
    });
  } catch (err) {
    return { ok: false, reason: err.message || "Invalid selection", message: "Failed: " + (err.message || "invalid selection") };
  }
  return await capture(payload, { manual: true });
}

async function saveNote(options) {
  const opts = options || {};
  const body = String(opts.body || "").trim();
  if (!body) return { ok: false, reason: "Write a note first.", message: "Write a note first." };
  const config = await getConfig();
  const tab = await activeTab();
  let url = "";
  let pageTitle = "";
  if (tab && /^https?:\/\//i.test(tab.url || "")) {
    const check = CB.shouldCaptureUrl(tab.url, { manual: true, excludedDomains: [] });
    if (check.ok) {
      url = tab.url;
      pageTitle = tab.title || "";
    }
  }
  let payload;
  try {
    payload = CB.buildNoteCapture({
      body,
      title: opts.title || "",
      kind: opts.kind || "auto",
      tags: opts.tags || "",
      url,
      pageTitle,
      projectId: opts.projectId || "",
      redact: config.redactSecrets !== false,
    });
  } catch (err) {
    return { ok: false, reason: err.message || "Invalid note", message: "Failed: " + (err.message || "invalid note") };
  }
  return await capture(payload, { manual: true });
}

async function saveContextSelection(info) {
  const config = await getConfig();
  let payload;
  try {
    payload = CB.buildSelectionCapture({
      url: info.pageUrl || "",
      pageTitle: info.pageTitle || "",
      selection: info.selectionText || "",
      redact: config.redactSecrets !== false,
    });
  } catch (err) {
    return { ok: false, reason: (err && err.message) || "Invalid selection" };
  }
  return await capture(payload, { manual: true });
}

/* --------------------------------------------------------------- messages */

function isExtensionPage(sender) {
  return Boolean(sender) && !sender.tab && typeof sender.url === "string" && sender.url.startsWith(chrome.runtime.getURL(""));
}

function jsonSafe(value) {
  try {
    return JSON.parse(JSON.stringify(value));
  } catch (err) {
    return null;
  }
}

async function handleMessage(message, sender) {
  const type = message && message.type;
  if (!type) return { ok: false, reason: "unknown message" };

  // -------------------- content script messages
  if (type === "cb:get-public-config") {
    const config = await getConfig();
    return { ok: true, config: publicConfig(config) };
  }
  if (type === "cb:capture") {
    if (!sender || !sender.tab) return { ok: false, reason: "capture messages must come from a page" };
    return await capture(message.payload, { manual: Boolean(message.manual), projectId: message.projectId });
  }

  // -------------------- privileged extension page messages
  if (!isExtensionPage(sender)) return { ok: false, reason: "forbidden" };

  if (type === "cb:get-config") {
    const config = await getConfig();
    const queue = await getQueue();
    const last = await getLast();
    return { ok: true, config, queue: queue.map((q) => ({ title: q.payload.title || "", attempts: q.attempts || 0, lastError: q.lastError || "", nextAt: q.nextAt || 0 })), last };
  }
  if (type === "cb:save-config") {
    const saved = await saveConfig(message.config || {});
    return { ok: true, config: saved };
  }
  if (type === "cb:set-paused") {
    const config = await getConfig();
    config.paused = Boolean(message.paused);
    await saveConfig(config);
    return { ok: true, config };
  }
  if (type === "cb:api-state") {
    return await apiState();
  }
  if (type === "cb:test-connection") {
    return await testConnection();
  }
  if (type === "cb:active-tab") {
    const tab = await activeTab();
    if (!tab) return { ok: false };
    let host = "";
    try {
      host = new URL(tab.url).hostname.toLowerCase();
    } catch (err) {
      host = "";
    }
    return {
      ok: true,
      tab: {
        id: tab.id,
        url: tab.url,
        title: tab.title,
        host,
        capturable: /^https?:\/\//i.test(tab.url || ""),
        isYouTube: Boolean(host && CB.isYouTubeHost(host) && CB.youtubeVideoId(tab.url)),
        chatProvider: host ? CB.classifyChatHost(host) : null,
      },
    };
  }
  if (type === "cb:get-selection") {
    const tab = await activeTab();
    if (!tab || !/^https?:\/\//i.test(tab.url || "")) return { ok: false, selection: "", reason: "not a web page" };
    const info = await sendToTab(tab.id, { type: "cb:get-selection" });
    return info || { ok: false, selection: "" };
  }
  if (type === "cb:capture-active") {
    return await captureActiveTab({ wantTranscript: Boolean(message.wantTranscript), projectId: message.projectId || "" });
  }
  if (type === "cb:save-selection") {
    return await saveSelectionFromActiveTab({ projectId: message.projectId || "" });
  }
  if (type === "cb:save-note") {
    return await saveNote({
      body: message.body || "",
      title: message.title || "",
      kind: message.kind || "auto",
      tags: message.tags || "",
      projectId: message.projectId || "",
    });
  }
  if (type === "cb:flush-queue") {
    const result = await flushQueue({ force: true });
    const queue = await getQueue();
    return { ...result, queue: queue.map((q) => ({ title: q.payload.title || "", attempts: q.attempts || 0, lastError: q.lastError || "", nextAt: q.nextAt || 0 })) };
  }
  if (type === "cb:open-dashboard") {
    const config = await getConfig();
    await chrome.tabs.create({ url: config.apiBase + "/" });
    return { ok: true };
  }
  if (type === "cb:open-options") {
    await chrome.runtime.openOptionsPage();
    return { ok: true };
  }
  return { ok: false, reason: "unknown message type" };
}

chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  if (!message || typeof message.type !== "string" || !message.type.startsWith("cb:")) return false;
  (async () => {
    try {
      return await handleMessage(message, sender);
    } catch (err) {
      return { ok: false, reason: String((err && err.message) || err) };
    }
  })().then(
    (result) => sendResponse(jsonSafe(result) || { ok: false, reason: "serialization error" }),
    (err) => sendResponse({ ok: false, reason: String(err && err.message ? err.message : err) })
  );
  return true;
});

/* ------------------------------------------------------------- lifecycle */

function setupContextMenu() {
  try {
    chrome.contextMenus.removeAll(() => {
      chrome.contextMenus.create(
        {
          id: "cb-save-selection",
          title: "Save selection to ContextBridge",
          contexts: ["selection"],
        },
        () => void chrome.runtime.lastError
      );
    });
  } catch (err) {
    /* non-fatal */
  }
}

function setupAlarm() {
  try {
    chrome.alarms.create("cb-retry", { periodInMinutes: 1 });
  } catch (err) {
    /* non-fatal */
  }
}

chrome.runtime.onInstalled.addListener(async () => {
  const existing = await getStored(CONFIG_KEY, null);
  if (!existing) await setStored(CONFIG_KEY, CB.normalizeConfig({}));
  setupContextMenu();
  setupAlarm();
  await updateBadge();
});

chrome.runtime.onStartup.addListener(async () => {
  setupContextMenu();
  setupAlarm();
  await updateBadge();
});

chrome.alarms.onAlarm.addListener((alarm) => {
  if (alarm && alarm.name === "cb-retry") {
    flushQueue().catch(() => {});
  }
});

chrome.contextMenus.onClicked.addListener((info, tab) => {
  if (!info || info.menuItemId !== "cb-save-selection") return;
  (async () => {
    let payloadInfo = { selectionText: info.selectionText || "", pageUrl: info.pageUrl || (tab && tab.url) || "", pageTitle: (tab && tab.title) || "" };
    if (!payloadInfo.selectionText && tab && tab.id) {
      const got = await sendToTab(tab.id, { type: "cb:get-selection" });
      if (got && got.selection) {
        payloadInfo.selectionText = got.selection;
        payloadInfo.pageUrl = got.url || payloadInfo.pageUrl;
        payloadInfo.pageTitle = got.title || payloadInfo.pageTitle;
      }
    }
    if (!payloadInfo.selectionText) return;
    const result = await saveContextSelection(payloadInfo);
    if (tab && tab.id) {
      sendToTab(tab.id, { type: "cb:show-toast", message: result.message || "Saved selection", error: !result.ok });
    }
  })().catch(() => {});
});

chrome.tabs.onUpdated.addListener((tabId, changeInfo) => {
  if (changeInfo && changeInfo.status === "complete") {
    updateBadge().catch(() => {});
  }
});
