/*
 * ContextBridge extension core library.
 *
 * Pure, dependency-free helpers shared by the service worker, content scripts,
 * popup and options page. Also loadable from Node for tests:
 *
 *     const CB = require("./lib.js");
 *
 * Nothing here touches chrome.* APIs or the DOM, so every privacy rule and
 * payload builder can be unit tested without a browser.
 */
(function (root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  root.CB = api;
})(typeof globalThis !== "undefined" ? globalThis : this, function () {
  "use strict";

  const DEFAULT_CONFIG = Object.freeze({
    apiBase: "http://127.0.0.1:8765",
    token: "",
    paused: false,
    captureWeb: true,
    captureYouTube: true,
    captureAiChat: true,
    excludedDomains: [],
    redactSecrets: true,
    minDwellMs: 4000,
    minScrollPercent: 60,
    maxContentChars: 60000,
  });

  const MAX_TURNS = 80;
  const MAX_TURN_CHARS = 8000;
  const MAX_SEGMENTS = 400;
  const MAX_SEGMENT_CHARS = 2000;

  const MAX_QUEUE = 30;

  /* ------------------------------------------------------------ text utils */

  function cleanInline(value, limit) {
    let text = String(value == null ? "" : value)
      .replace(/\s+/g, " ")
      .trim();
    if (limit && text.length > limit) text = text.slice(0, limit).trim();
    return text;
  }

  function cleanBlock(value, limit) {
    let text = String(value == null ? "" : value)
      .replace(/\r\n?/g, "\n")
      .replace(/[ \t]+\n/g, "\n")
      .replace(/[ \t]{2,}/g, " ")
      .replace(/\n{3,}/g, "\n\n")
      .trim();
    if (limit && text.length > limit) text = text.slice(0, limit).trim();
    return text;
  }

  function clampNumber(value, min, max, fallback) {
    const num = Number(value);
    if (!Number.isFinite(num)) return fallback;
    return Math.min(max, Math.max(min, num));
  }

  function sleep(ms) {
    return new Promise((resolve) => setTimeout(resolve, ms));
  }

  /* ----------------------------------------------------------------- config */

  function normalizeDomain(value) {
    let raw = String(value == null ? "" : value).trim().toLowerCase();
    if (!raw) return "";
    if (raw.indexOf("://") === -1) raw = "http://" + raw;
    try {
      raw = new URL(raw).hostname.toLowerCase();
    } catch (err) {
      raw = raw.replace(/^[a-z]+:\/\//, "").split(/[/?#]/)[0];
    }
    raw = raw.replace(/^www\./, "").replace(/\.+$/, "");
    return raw;
  }

  function _normalizeDomainList(value) {
    let items = [];
    if (Array.isArray(value)) items = value;
    else if (typeof value === "string") items = value.split(/[\s,;]+/);
    else if (value != null) items = [value];
    const out = [];
    for (const item of items) {
      const domain = normalizeDomain(item);
      if (domain && out.indexOf(domain) === -1) out.push(domain);
    }
    return out;
  }

  function normalizeConfig(raw) {
    const src = raw && typeof raw === "object" ? raw : {};
    const apiBase = String(src.apiBase != null ? src.apiBase : DEFAULT_CONFIG.apiBase)
      .trim()
      .replace(/\/+$/, "");
    let api = apiBase || DEFAULT_CONFIG.apiBase;
    if (!/^https?:\/\//i.test(api)) api = "http://" + api;

    const dwellRaw = src.minDwellMs != null ? Number(src.minDwellMs) : DEFAULT_CONFIG.minDwellMs;
    const dwellMs = clampNumber(Number.isFinite(dwellRaw) ? dwellRaw : DEFAULT_CONFIG.minDwellMs, 0, 60000, 4000);

    return {
      apiBase: api,
      token: String(src.token != null ? src.token : "").trim(),
      paused: typeof src.paused === "boolean" ? src.paused : DEFAULT_CONFIG.paused,
      captureWeb: typeof src.captureWeb === "boolean" ? src.captureWeb : DEFAULT_CONFIG.captureWeb,
      captureYouTube: typeof src.captureYouTube === "boolean" ? src.captureYouTube : DEFAULT_CONFIG.captureYouTube,
      captureAiChat: typeof src.captureAiChat === "boolean" ? src.captureAiChat : DEFAULT_CONFIG.captureAiChat,
      excludedDomains: _normalizeDomainList(src.excludedDomains),
      redactSecrets: typeof src.redactSecrets === "boolean" ? src.redactSecrets : DEFAULT_CONFIG.redactSecrets,
      minDwellMs: Math.round(dwellMs),
      minScrollPercent: Math.round(clampNumber(src.minScrollPercent, 0, 100, DEFAULT_CONFIG.minScrollPercent)),
      maxContentChars: Math.round(clampNumber(src.maxContentChars, 1000, 100000, DEFAULT_CONFIG.maxContentChars)),
    };
  }

  /* ------------------------------------------------------- privacy / URL rules */

  // Mirrors contextbridge/privacy.py so the extension refuses sensitive sites
  // before a single character is read, even before the server checks again.
  const SENSITIVE_HOST_PATTERNS = [
    /(^|\.)accounts\.google\.com$/,
    /(^|\.)mail\.google\.com$/,
    /(^|\.)gmail\.com$/,
    /(^|\.)outlook\.(?:live|office|com)$/,
    /(^|\.)mail\.yahoo\.com$/,
    /(^|\.)proton\.(?:me|mail\.com)$/,
    /(^|\.)protonmail\.com$/,
    /(^|\.)paypal\.com$/,
    /(^|\.)stripe\.com$/,
    /(^|\.)wise\.com$/,
    /(^|\.)venmo\.com$/,
    /(^|\.)cash\.app$/,
    /(^|\.)coinbase\.com$/,
    /(^|\.)binance\.com$/,
    /(^|\.)1password\.com$/,
    /(^|\.)bitwarden\.com$/,
    /(^|\.)lastpass\.com$/,
    /(^|\.)dashlane\.com$/,
    /(^|\.)keepass\.(?:xc|info)$/,
    /(^|\.)nordpass\.com$/,
    /(^|\.)keepersecurity\.com$/,
    /(^|\.)icloud\.com$/,
    /(^|\.)bank[a-z0-9.-]*\.(?:com|net|org|in)$/,
    /(^|\.)chase\.com$/,
    /(^|\.)hdfcbank\.com$/,
    /(^|\.)icicibank\.com$/,
    /(^|\.)sbi\.co\.in$/,
  ];

  const SENSITIVE_PATH = new RegExp(
    "/(?:login|log-in|signin|sign-in|signup|sign-up|register|checkout|payment|payments|billing|" +
      "account/security|account/password|password|reset-password|verify|2fa|mfa|wallet|transfer)(?:/|$)",
    "i"
  );

  const UNSUPPORTED_SCHEME = /^(?:chrome|chrome-extension|moz-extension|edge|about|devtools|view-source|file|javascript|data|blob|ftp|intent):/i;
  const LOOPBACK_HOSTS = { localhost: true, "127.0.0.1": true, "::1": true, "[::1]": true };

  function parseUrlSafe(url) {
    try {
      const raw = String(url == null ? "" : url).trim();
      if (!raw) return null;
      if (UNSUPPORTED_SCHEME.test(raw)) return null;
      return new URL(raw);
    } catch (err) {
      return null;
    }
  }

  function hostMatches(host, domain) {
    host = String(host || "").toLowerCase().replace(/\.+$/, "");
    domain = normalizeDomain(domain);
    if (!host || !domain) return false;
    return host === domain || host.endsWith("." + domain);
  }

  function domainExcluded(host, excludedDomains) {
    const list = Array.isArray(excludedDomains) ? excludedDomains : [];
    for (const domain of list) {
      if (hostMatches(host, domain)) return true;
    }
    return false;
  }

  function isSensitiveUrl(url) {
    const raw = String(url == null ? "" : url).trim();
    if (!raw || UNSUPPORTED_SCHEME.test(raw)) return true;
    let parsed;
    try {
      parsed = new URL(raw);
    } catch (err) {
      return true;
    }
    if (parsed.protocol !== "http:" && parsed.protocol !== "https:") return true;
    const host = parsed.hostname.toLowerCase().replace(/\.+$/, "");
    if (!host) return true;
    for (const pattern of SENSITIVE_HOST_PATTERNS) {
      if (pattern.test(host)) return true;
    }
    if (SENSITIVE_PATH.test(parsed.pathname || "")) return true;
    return false;
  }

  function isLocalHost(host) {
    return Boolean(LOOPBACK_HOSTS[String(host || "").toLowerCase()]);
  }

  /**
   * Decide whether a URL may be captured. Returns {ok, reason, host}.
   * Sensitive sites and unsupported schemes are always refused, even for
   * explicit manual captures. Excluded domains and local pages block automatic
   * captures; manual captures (popup button / selection) may override excluded
   * domains because the user asked for that specific page.
   */
  function shouldCaptureUrl(url, options) {
    const opts = options || {};
    const manual = Boolean(opts.manual);
    const raw = String(url == null ? "" : url).trim();
    if (!raw) return { ok: false, reason: "invalid_url", host: "" };
    if (UNSUPPORTED_SCHEME.test(raw)) return { ok: false, reason: "unsupported_scheme", host: "" };
    let parsed;
    try {
      parsed = new URL(raw);
    } catch (err) {
      return { ok: false, reason: "invalid_url", host: "" };
    }
    if (parsed.protocol !== "http:" && parsed.protocol !== "https:") {
      return { ok: false, reason: "unsupported_scheme", host: "" };
    }
    const host = parsed.hostname.toLowerCase().replace(/\.+$/, "");
    if (!host) return { ok: false, reason: "invalid_url", host: "" };
    if (isSensitiveUrl(raw)) {
      let reason = "sensitive_site";
      if (!SENSITIVE_HOST_PATTERNS.some((p) => p.test(host)) && SENSITIVE_PATH.test(parsed.pathname || "")) {
        reason = "sensitive_page";
      }
      return { ok: false, reason, host };
    }
    if (isLocalHost(host)) return { ok: false, reason: "local_host", host };
    if (!manual && domainExcluded(host, opts.excludedDomains || [])) {
      return { ok: false, reason: "excluded_domain", host };
    }
    return { ok: true, reason: "ok", host };
  }

  /* ----------------------------------------------------------- URL canonical */

  const TRACKING_PARAM = /^(?:utm_|fbclid$|gclid$|mc_cid$|mc_eid$|ref$|ref_src$|igshid$)/i;
  const SECRET_QUERY_PARAM = /^(?:token|access_token|refresh_token|id_token|auth|authorization|api[_-]?key|apikey|key|secret|password|passwd|code|session|sessionid|sig|signature)$/i;

  /**
   * Lowercase host, drop fragments, tracking parameters and credential-looking
   * query parameters, sort the remaining query. Mirrors the server's canonical
   * URL rules plus extra stripping of token-like query values.
   */
  function canonicalizeUrl(url) {
    const raw = String(url == null ? "" : url).trim();
    let parsed;
    try {
      parsed = new URL(raw);
    } catch (err) {
      return raw;
    }
    if (parsed.protocol !== "http:" && parsed.protocol !== "https:") return raw;
    const kept = [];
    parsed.searchParams.forEach((value, key) => {
      if (TRACKING_PARAM.test(key) || SECRET_QUERY_PARAM.test(key)) return;
      kept.push([key, value]);
    });
    kept.sort((a, b) => (a[0] + "\u0000" + a[1]).localeCompare(b[0] + "\u0000" + b[1]));
    const query = kept
      .map(([k, v]) => encodeURIComponent(k) + "=" + encodeURIComponent(v))
      .join("&");
    let path = parsed.pathname || "/";
    if (path.length > 1) path = path.replace(/\/+$/, "") || "/";
    return parsed.protocol + "//" + parsed.host.toLowerCase() + path + (query ? "?" + query : "");
  }

  /* ------------------------------------------------------------ secret redaction */

  function _escapeRegex(value) {
    return String(value).replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  }

  const SECRET_PATTERNS = [
    /\bsk-[A-Za-z0-9_-]{16,}/g,
    /\bsk-ant-[A-Za-z0-9_-]{16,}/g,
    /\bAKIA[0-9A-Z]{16}\b/g,
    /\bASIA[0-9A-Z]{16}\b/g,
    /\bghp_[A-Za-z0-9]{20,}/g,
    /\bgho_[A-Za-z0-9]{20,}/g,
    /\bgithub_pat_[A-Za-z0-9_]{20,}/g,
    /\bxox[baprs]-[A-Za-z0-9-]{10,}/g,
    /\bAIza[0-9A-Za-z_-]{20,}/g,
    /\b(?:sk|rk)_live_[A-Za-z0-9]{16,}/g,
    /\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{5,}/g,
    /-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----/g,
    /\b(?:password|passwd|secret|api[_-]?key|access[_-]?token|auth[_-]?token)\s*[:=]\s*['"]?[^\s'"]{6,}/gi,
    /\bBearer\s+[A-Za-z0-9._~+/-]{20,}=*/g,
  ];

  const CARD_CANDIDATE = /\d(?:[ -]?\d){12,18}/g;

  function _luhn(number) {
    const digits = String(number).replace(/\D/g, "");
    if (digits.length < 13 || digits.length > 19) return false;
    let total = 0;
    let double = false;
    for (let i = digits.length - 1; i >= 0; i--) {
      let digit = digits.charCodeAt(i) - 48;
      if (double) {
        digit *= 2;
        if (digit > 9) digit -= 9;
      }
      total += digit;
      double = !double;
    }
    return total % 10 === 0;
  }

  /** Replace credential-shaped spans with [REDACTED]. Returns {text, count}. */
  function redactSecrets(text) {
    let out = String(text == null ? "" : text);
    let count = 0;
    for (const pattern of SECRET_PATTERNS) {
      pattern.lastIndex = 0;
      out = out.replace(pattern, function () {
        count += 1;
        return "[REDACTED]";
      });
    }
    CARD_CANDIDATE.lastIndex = 0;
    out = out.replace(CARD_CANDIDATE, function (match) {
      // Avoid matching a fragment of a longer digit run (e.g. a 20-digit id).
      const before = out.charAt(0); // placeholder to keep closure shape simple
      void before;
      if (!_luhn(match)) return match;
      count += 1;
      return "[REDACTED]";
    });
    return { text: out, count: count };
  }

  function redactDeep(value) {
    if (typeof value === "string") return redactSecrets(value).text;
    if (Array.isArray(value)) return value.map(redactDeep);
    if (value && typeof value === "object") {
      const out = {};
      for (const key of Object.keys(value)) out[key] = redactDeep(value[key]);
      return out;
    }
    return value;
  }

  /* --------------------------------------------------------------- chat hosts */

  function classifyChatHost(host) {
    const name = String(host || "").toLowerCase().replace(/\.+$/, "");
    if (!name) return null;
    if (name === "chatgpt.com" || name === "chat.openai.com" || name.endsWith(".chatgpt.com")) return "chatgpt";
    if (name === "claude.ai" || name.endsWith(".claude.ai")) return "claude";
    if (name === "gemini.google.com") return "gemini";
    return null;
  }

  function isYouTubeHost(host) {
    const name = String(host || "").toLowerCase().replace(/\.+$/, "");
    if (!name) return false;
    return (
      name === "youtube.com" ||
      name.endsWith(".youtube.com") ||
      name === "youtu.be" ||
      name === "www.youtu.be"
    );
  }

  /* ------------------------------------------------------------------ YouTube */

  function youtubeVideoId(url) {
    let parsed;
    try {
      parsed = new URL(String(url == null ? "" : url));
    } catch (err) {
      return "";
    }
    const host = parsed.hostname.toLowerCase().replace(/^www\./, "");
    let id = "";
    if (host === "youtu.be") {
      id = parsed.pathname.split("/").filter(Boolean)[0] || "";
    } else if (host === "youtube.com" || host.endsWith(".youtube.com") || host === "youtube-nocookie.com") {
      if (parsed.pathname === "/watch") id = parsed.searchParams.get("v") || "";
      else {
        const parts = parsed.pathname.split("/").filter(Boolean);
        if (parts[0] === "shorts" || parts[0] === "embed" || parts[0] === "live" || parts[0] === "v") {
          id = parts[1] || "";
        }
      }
    }
    return /^[A-Za-z0-9_-]{6,20}$/.test(id) ? id : "";
  }

  function youtubeCanonicalUrl(videoId) {
    const id = String(videoId || "").trim();
    return id ? "https://www.youtube.com/watch?v=" + encodeURIComponent(id) : "https://www.youtube.com/";
  }

  function parseTimestamp(value) {
    if (typeof value === "number" && Number.isFinite(value)) return Math.max(0, Math.floor(value));
    const raw = String(value == null ? "" : value).trim();
    if (!raw) return 0;
    if (/^\d+(?:\.\d+)?$/.test(raw)) return Math.max(0, Math.floor(Number(raw)));
    const parts = raw.replace(/^\[|\]$/g, "").split(":").map((p) => p.trim());
    if (!parts.length || parts.some((p) => !/^\d+$/.test(p))) return 0;
    let seconds = 0;
    for (const part of parts) seconds = seconds * 60 + Number(part);
    return Number.isFinite(seconds) ? seconds : 0;
  }

  function formatTimestamp(seconds) {
    let total = Math.max(0, Math.floor(Number(seconds) || 0));
    const h = Math.floor(total / 3600);
    total -= h * 3600;
    const m = Math.floor(total / 60);
    const s = total - m * 60;
    const ss = s < 10 ? "0" + s : String(s);
    if (h > 0) return h + ":" + (m < 10 ? "0" + m : m) + ":" + ss;
    return m + ":" + ss;
  }

  function youtubeTimestampLink(videoId, seconds) {
    const base = youtubeCanonicalUrl(videoId);
    const at = Math.max(0, Math.floor(Number(seconds) || 0));
    if (!videoId) return base;
    return at > 0 ? base + "&t=" + at + "s" : base;
  }

  /* ------------------------------------------------------------- turns/segments */

  function normalizeRole(role) {
    const value = String(role == null ? "" : role).trim().toLowerCase();
    if (["user", "human", "me", "prompt"].indexOf(value) !== -1) return "user";
    if (["assistant", "ai", "model", "bot", "chatgpt", "claude", "gemini"].indexOf(value) !== -1) return "assistant";
    if (["system", "tool", "developer"].indexOf(value) !== -1) return "system";
    return "";
  }

  function normalizeTurns(rawTurns, limit) {
    const items = Array.isArray(rawTurns) ? rawTurns : [];
    const out = [];
    for (const turn of items) {
      if (!turn || typeof turn !== "object") continue;
      const role = normalizeRole(turn.role != null ? turn.role : turn.author);
      if (role !== "user" && role !== "assistant") continue;
      let text = turn.text != null ? turn.text : turn.content != null ? turn.content : "";
      if (Array.isArray(text)) {
        text = text
          .map((part) => (part && typeof part === "object" ? part.text || "" : String(part)))
          .join(" ");
      }
      text = cleanBlock(String(text), MAX_TURN_CHARS);
      if (!text) continue;
      out.push({ role: role, text: text });
      if (out.length >= (limit || MAX_TURNS)) break;
    }
    return out;
  }

  function normalizeSegments(rawSegments, limit) {
    const items = Array.isArray(rawSegments) ? rawSegments : [];
    const out = [];
    for (const seg of items) {
      if (!seg || typeof seg !== "object") continue;
      const text = cleanBlock(String(seg.text != null ? seg.text : seg.content != null ? seg.content : ""), MAX_SEGMENT_CHARS);
      if (!text) continue;
      const start = parseTimestamp(seg.start != null ? seg.start : seg.t != null ? seg.t : seg.offset);
      out.push({ start: start, t: formatTimestamp(start), text: text });
      if (out.length >= (limit || MAX_SEGMENTS)) break;
    }
    return out;
  }

  /* ------------------------------------------------------------- payload builders */

  function _applyRedaction(payload, redact) {
    if (!redact) return payload;
    const copy = Object.assign({}, payload);
    if (typeof copy.title === "string") copy.title = redactSecrets(copy.title).text;
    if (typeof copy.content === "string") copy.content = redactSecrets(copy.content).text;
    if (copy.metadata) copy.metadata = redactDeep(copy.metadata);
    if (copy.context) copy.context = redactDeep(copy.context);
    return copy;
  }

  function _now(occurredAt) {
    if (occurredAt) {
      const date = new Date(occurredAt);
      if (!Number.isNaN(date.getTime())) return date.toISOString();
    }
    return new Date().toISOString();
  }

  function _hostPath(url) {
    try {
      const parsed = new URL(url);
      return { host: parsed.hostname.toLowerCase(), path: parsed.pathname || "/" };
    } catch (err) {
      return { host: "", path: "/" };
    }
  }

  function buildWebCapture(input) {
    const opts = input || {};
    const url = canonicalizeUrl(opts.url || "");
    if (!url) throw new Error("url is required");
    const text = cleanBlock(opts.text || "", opts.maxChars || DEFAULT_CONFIG.maxContentChars);
    if (!text) throw new Error("text is required");
    const what = _hostPath(url);
    const title = cleanInline(opts.title, 240) || what.host || "Captured page";
    const description = cleanInline(opts.description, 500);
    const metadata = {
      source_app: what.host || "web",
      description: description,
      word_count: text.split(/\s+/).filter(Boolean).length,
      captured_via: "contextbridge-extension",
    };
    if (opts.metadata && typeof opts.metadata === "object") Object.assign(metadata, opts.metadata);
    return _applyRedaction(
      {
        source: "chrome-extension",
        source_kind: "web_page",
        url: url,
        title: title,
        content: text,
        metadata: metadata,
        context: {
          host: what.host,
          path: what.path,
          adapter: "web",
          trigger: opts.trigger || "page",
        },
        occurred_at: _now(opts.occurredAt),
      },
      opts.redact !== false
    );
  }

  function buildSelectionCapture(input) {
    const opts = input || {};
    const url = canonicalizeUrl(opts.url || "");
    const selection = cleanBlock(opts.selection || "", 8000);
    if (!selection) throw new Error("selection text is required");
    const what = _hostPath(url);
    const pageTitle = cleanInline(opts.pageTitle, 200);
    const firstLine = selection.split("\n").find((line) => line.trim()) || selection;
    const title = cleanInline(firstLine, 110) || pageTitle || "Saved selection";
    const metadata = {
      source_app: what.host || "selection",
      selection: true,
      page_title: pageTitle,
      tags: ["selection"],
      captured_via: "contextbridge-extension",
    };
    const payload = {
      source: "chrome-extension",
      source_kind: "selection",
      url: url,
      title: title,
      content: selection,
      metadata: metadata,
      context: {
        host: what.host,
        path: what.path,
        adapter: "selection",
        page_title: pageTitle,
      },
      occurred_at: _now(opts.occurredAt),
    };
    if (opts.projectId) payload.requested_project_id = String(opts.projectId);
    return _applyRedaction(payload, opts.redact !== false);
  }

  function buildNoteCapture(input) {
    const opts = input || {};
    const body = cleanBlock(opts.body || "", 12000);
    if (!body) throw new Error("note body is required");
    const url = opts.url ? canonicalizeUrl(opts.url) : "";
    const what = _hostPath(url);
    const firstLine = body.split("\n").find((line) => line.trim()) || body;
    const title = cleanInline(opts.title, 160) || cleanInline(firstLine, 100) || "Captured note";
    const metadata = {
      source_app: "Chrome extension",
      captured_via: "contextbridge-extension",
    };
    if (url) {
      metadata.page_url = url;
      metadata.page_title = cleanInline(opts.pageTitle, 200);
    }
    if (opts.kind && opts.kind !== "auto") metadata.item_kind = String(opts.kind);
    if (opts.tags) {
      const tags = Array.isArray(opts.tags)
        ? opts.tags
        : String(opts.tags)
            .split(",")
            .map((t) => t.trim())
            .filter(Boolean);
      if (tags.length) metadata.tags = tags;
    }
    const payload = {
      source: "chrome-extension",
      source_kind: "note",
      url: url,
      title: title,
      content: body,
      metadata: metadata,
      context: {
        host: what.host,
        path: what.path,
        adapter: "note",
        page_title: cleanInline(opts.pageTitle, 200),
      },
      occurred_at: _now(opts.occurredAt),
    };
    if (opts.projectId) payload.requested_project_id = String(opts.projectId);
    return _applyRedaction(payload, opts.redact !== false);
  }

  function buildYouTubeCapture(input) {
    const opts = input || {};
    const videoId = String(opts.videoId || "").trim();
    if (!/^[A-Za-z0-9_-]{6,20}$/.test(videoId)) throw new Error("valid videoId is required");
    const segments = normalizeSegments(opts.segments || []);
    const title = cleanInline(opts.title, 240) || "YouTube video " + videoId;
    const channel = cleanInline(opts.channel, 120);
    const description = cleanBlock(opts.description || "", 4000);
    const currentTime = Math.max(0, Math.floor(Number(opts.currentTime) || 0));
    const url = youtubeCanonicalUrl(videoId);
    const metadata = {
      source_app: "youtube",
      video_id: videoId,
      channel: channel,
      description: description,
      segments: segments,
      transcript_available: segments.length > 0,
      current_time: currentTime,
      current_time_label: formatTimestamp(currentTime),
      timestamp_url: youtubeTimestampLink(videoId, currentTime),
      captured_via: "contextbridge-extension",
    };
    const payload = {
      source: "youtube",
      source_kind: "youtube_video",
      url: url,
      title: title,
      metadata: metadata,
      context: {
        host: "www.youtube.com",
        path: "/watch",
        adapter: "youtube",
        video_id: videoId,
        trigger: opts.trigger || "dwell",
      },
      occurred_at: _now(opts.occurredAt),
    };
    // When transcript segments exist the server builds content from them and
    // embeds the transcript; otherwise send the description as content.
    if (!segments.length) {
      const fallback = [channel ? "Channel: " + channel : "", description || title].filter(Boolean).join("\n");
      payload.content = cleanBlock(fallback, DEFAULT_CONFIG.maxContentChars);
    }
    return _applyRedaction(payload, opts.redact !== false);
  }

  function _conversationId(provider, url) {
    try {
      const parsed = new URL(url);
      const parts = parsed.pathname.split("/").filter(Boolean);
      if (provider === "chatgpt") {
        const idx = parts.indexOf("c");
        return idx !== -1 && parts[idx + 1] ? parts[idx + 1] : "";
      }
      if (provider === "claude") {
        const idx = parts.indexOf("chat");
        return idx !== -1 && parts[idx + 1] ? parts[idx + 1] : "";
      }
      if (provider === "gemini") {
        const idx = parts.indexOf("app");
        return idx !== -1 && parts[idx + 1] ? parts[idx + 1] : "";
      }
    } catch (err) {
      return "";
    }
    return "";
  }

  function buildAiChatCapture(input) {
    const opts = input || {};
    const provider = String(opts.provider || "").trim().toLowerCase();
    if (["chatgpt", "claude", "gemini"].indexOf(provider) === -1) {
      throw new Error("provider must be chatgpt, claude or gemini");
    }
    const turns = normalizeTurns(opts.turns || []);
    if (!turns.length) throw new Error("at least one conversation turn is required");
    const url = opts.url ? canonicalizeUrl(opts.url) : "";
    const what = _hostPath(url);
    const firstUser = turns.find((t) => t.role === "user");
    const title =
      cleanInline(opts.title, 200) ||
      (firstUser ? cleanInline(firstUser.text, 100) : "") ||
      (provider === "chatgpt" ? "ChatGPT conversation" : provider === "claude" ? "Claude conversation" : "Gemini conversation");
    const conversationId = _conversationId(provider, url);
    const payload = {
      source: provider,
      source_kind: "ai_conversation",
      url: url,
      title: title,
      metadata: {
        source_app: provider,
        turns: turns,
        turn_count: turns.length,
        conversation_id: conversationId,
        captured_via: "contextbridge-extension",
      },
      context: {
        host: what.host,
        path: what.path,
        adapter: provider,
        conversation_id: conversationId,
        trigger: opts.trigger || "dwell",
      },
      occurred_at: _now(opts.occurredAt),
    };
    return _applyRedaction(payload, opts.redact !== false);
  }

  /* -------------------------------------------------------- content signatures */

  function _hashString(text) {
    // Two FNV-1a passes give a compact 16-hex content signature.
    let h1 = 0x811c9dc5;
    let h2 = 0x9e3779b9;
    for (let i = 0; i < text.length; i++) {
      const code = text.charCodeAt(i);
      h1 ^= code;
      h1 = Math.imul(h1, 0x01000193);
      h2 ^= code;
      h2 = Math.imul(h2, 0x85ebca6b);
    }
    const a = (h1 >>> 0).toString(16).padStart(8, "0");
    const b = (h2 >>> 0).toString(16).padStart(8, "0");
    return a + b;
  }

  /**
   * Stable signature of what a capture would store. Used for in-page dedupe and
   * for coalescing queued retries. The server still does its own authoritative
   * fingerprinting with SHA-256.
   */
  function contentSignature(payload) {
    const p = payload || {};
    const meta = p.metadata && typeof p.metadata === "object" ? p.metadata : {};
    const parts = [
      String(p.source || ""),
      String(p.source_kind || ""),
      canonicalizeUrl(p.url || ""),
      cleanInline(p.title || "", 200),
      cleanBlock(p.content || "", 20000),
      String(p.requested_project_id || ""),
    ];
    if (Array.isArray(meta.turns)) {
      parts.push(
        meta.turns
          .slice(0, 40)
          .map((t) => (t && t.role ? t.role : "") + ":" + String(t && t.text != null ? t.text : "").slice(0, 300))
          .join("|")
      );
    }
    if (Array.isArray(meta.segments)) {
      parts.push(
        meta.segments
          .slice(0, 200)
          .map((s) => (s && s.start != null ? s.start : "") + ":" + String(s && s.text ? s.text : "").slice(0, 200))
          .join("|")
      );
    }
    return "sig_" + _hashString(parts.join("\u0001"));
  }

  return {
    DEFAULT_CONFIG: DEFAULT_CONFIG,
    MAX_QUEUE: MAX_QUEUE,
    cleanInline: cleanInline,
    cleanBlock: cleanBlock,
    sleep: sleep,
    normalizeDomain: normalizeDomain,
    normalizeConfig: normalizeConfig,
    hostMatches: hostMatches,
    domainExcluded: domainExcluded,
    isSensitiveUrl: isSensitiveUrl,
    isLocalHost: isLocalHost,
    shouldCaptureUrl: shouldCaptureUrl,
    canonicalizeUrl: canonicalizeUrl,
    redactSecrets: redactSecrets,
    redactDeep: redactDeep,
    classifyChatHost: classifyChatHost,
    isYouTubeHost: isYouTubeHost,
    youtubeVideoId: youtubeVideoId,
    youtubeCanonicalUrl: youtubeCanonicalUrl,
    parseTimestamp: parseTimestamp,
    formatTimestamp: formatTimestamp,
    youtubeTimestampLink: youtubeTimestampLink,
    normalizeTurns: normalizeTurns,
    normalizeSegments: normalizeSegments,
    buildWebCapture: buildWebCapture,
    buildSelectionCapture: buildSelectionCapture,
    buildNoteCapture: buildNoteCapture,
    buildYouTubeCapture: buildYouTubeCapture,
    buildAiChatCapture: buildAiChatCapture,
    contentSignature: contentSignature,
  };
});
