/*
 * DOM adapters for the ContextBridge content script.
 *
 * Three adapters share one contract with content.js:
 *   buildCapture({manual, wantTranscript, projectId}) -> {ok, payload?, reason?}
 *   start() / onConfigChanged()
 *
 * Privacy notes:
 *  - Page text is collected from visible text nodes only, skipping forms,
 *    inputs, textareas, selects, buttons, contenteditable blocks, scripts and
 *    hidden elements. Input values and passwords are never read.
 *  - URL rules are checked before anything is extracted, and again in the
 *    service worker and on the server.
 *  - Adapters never upload anything by themselves: they hand a payload to the
 *    service worker via ctx.submit() / return it to the popup.
 */
(function () {
  "use strict";

  if (typeof window === "undefined" || !window.CB) return;
  const CB = window.CB;

  const q = (root, sel) => (root && root.querySelector ? root.querySelector(sel) : null);
  const qa = (root, sel) => (root && root.querySelectorAll ? Array.from(root.querySelectorAll(sel)) : []);
  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
  const cleanInline = (value, limit) => CB.cleanInline(value, limit);

  /* ------------------------------------------------------------ page text */

  const SKIP_TAGS = new Set([
    "SCRIPT", "STYLE", "NOSCRIPT", "TEMPLATE", "IFRAME", "FRAME", "OBJECT", "EMBED",
    "SVG", "CANVAS", "FORM", "INPUT", "TEXTAREA", "SELECT", "OPTION", "OPTGROUP",
    "DATALIST", "BUTTON", "NAV", "FOOTER", "HEADER", "ASIDE", "DIALOG", "MENU",
  ]);
  const SKIP_ROLES = new Set([
    "navigation", "banner", "contentinfo", "complementary", "dialog", "search",
    "menu", "menubar", "toolbar", "tablist", "alertdialog",
  ]);
  const BLOCK_DISPLAY = /^(block|flex|grid|list-item|table|table-row|table-cell|flow-root)$/i;

  function isHiddenElement(el, cache) {
    if (!el || el.nodeType !== 1 || el === document.documentElement) return false;
    if (cache && cache.has(el)) return cache.get(el);
    let result = false;
    const tag = el.tagName;
    const role = String(el.getAttribute("role") || "").toLowerCase();
    if (SKIP_TAGS.has(tag) || SKIP_ROLES.has(role)) result = true;
    else if (el.hidden || el.getAttribute("aria-hidden") === "true" || el.isContentEditable) result = true;
    else if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || tag === "BUTTON") result = true;
    else {
      try {
        const style = window.getComputedStyle(el);
        if (style && (style.display === "none" || style.visibility === "hidden" || style.visibility === "collapse" || style.opacity === "0")) {
          result = true;
        }
      } catch (err) {
        result = false;
      }
    }
    if (cache) cache.set(el, result);
    return result;
  }

  /**
   * Collect visible, non-form text from `root`. Walks text nodes so hidden
   * subtrees and form controls are skipped reliably even when CSS hides them.
   */
  function collectVisibleText(root, maxChars) {
    if (!root) return "";
    const limit = Math.max(500, Math.min(120000, Number(maxChars) || 60000));
    const styleCache = new Map();
    const parts = [];
    let length = 0;
    let lastBlock = null;
    let visited = 0;

    let walker;
    try {
      walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT, {
        acceptNode(node) {
          const text = node.nodeValue;
          if (!text || !text.trim()) return NodeFilter.FILTER_REJECT;
          let el = node.parentElement;
          while (el && el !== document.documentElement) {
            if (isHiddenElement(el, styleCache)) return NodeFilter.FILTER_REJECT;
            if (el === root) break;
            el = el.parentElement;
          }
          return NodeFilter.FILTER_ACCEPT;
        },
      });
    } catch (err) {
      return "";
    }

    let node;
    while ((node = walker.nextNode())) {
      visited += 1;
      if (visited > 30000) break;
      const text = node.nodeValue.replace(/\s+/g, " ").trim();
      if (!text) continue;
      const parent = node.parentElement;
      let block = parent;
      while (block && block !== root && block !== document.body) {
        let display = "";
        try {
          display = window.getComputedStyle(block).display || "";
        } catch (err) {
          display = "";
        }
        if (BLOCK_DISPLAY.test(display)) break;
        block = block.parentElement;
      }
      if (block !== lastBlock && parts.length) parts.push("\n");
      parts.push(text);
      lastBlock = block;
      length += text.length + 2;
      if (length >= limit) break;
    }
    return parts
      .join(" ")
      .replace(/ *\n */g, "\n")
      .replace(/[ \t]+/g, " ")
      .replace(/\n{3,}/g, "\n\n")
      .trim()
      .slice(0, limit)
      .trim();
  }

  function scrollPercent() {
    const doc = document.documentElement;
    const scrollable = Math.max(0, (doc.scrollHeight || 0) - window.innerHeight);
    if (scrollable <= 0) return 100;
    return Math.min(100, Math.max(0, ((window.scrollY || doc.scrollTop || 0) / scrollable) * 100));
  }

  /* ------------------------------------------------------- generic web pages */

  function createGenericWebAdapter(ctx) {
    let dwellTimer = null;
    let maxTimer = null;
    let pollTimer = null;
    let currentUrl = location.href;
    let dwellElapsed = false;
    let captured = false;
    let lastAutoSignature = "";
    let armed = false;
    let lastReason = "";

    function pickRoot() {
      const selectors = [
        "article", "main", "[role='main']", "#content", ".post-content",
        ".entry-content", ".article-content", ".markdown-body", "[itemprop='articleBody']",
      ];
      for (const sel of selectors) {
        let best = null;
        let bestLen = 0;
        for (const node of qa(document, sel).slice(0, 6)) {
          const len = (node.innerText || "").length;
          if (len > bestLen) {
            best = node;
            bestLen = len;
          }
        }
        if (best && bestLen >= 250) return best;
      }
      return document.body;
    }

    function extract() {
      const root = pickRoot();
      const maxChars = Math.min(60000, Math.max(1000, Number(ctx.configCache.maxContentChars) || 60000));
      const text = collectVisibleText(root, maxChars);
      const metaDesc = q(document, 'meta[name="description"]');
      const ogDesc = q(document, 'meta[property="og:description"]');
      const description = cleanInline((metaDesc && metaDesc.content) || (ogDesc && ogDesc.content) || "", 500);
      const ogTitle = q(document, 'meta[property="og:title"]');
      const h1 = q(document, "h1");
      const title = cleanInline((ogTitle && ogTitle.content) || document.title || (h1 && h1.innerText) || location.hostname, 240);
      return { url: location.href, title, description, text };
    }

    async function buildCapture(options) {
      const opts = options || {};
      const manual = Boolean(opts.manual);
      const config = await ctx.getConfig();
      ctx.configCache = config;
      const check = CB.shouldCaptureUrl(location.href, { manual, excludedDomains: config.excludedDomains || [] });
      if (!check.ok) return { ok: false, reason: check.reason };
      const info = extract();
      if (!info.text || info.text.length < (manual ? 20 : 120)) return { ok: false, reason: "not_enough_text" };
      let payload;
      try {
        payload = CB.buildWebCapture({
          url: info.url,
          title: info.title,
          text: info.text,
          description: info.description,
          trigger: manual ? "manual" : "dwell",
          redact: config.redactSecrets !== false,
        });
      } catch (err) {
        return { ok: false, reason: (err && err.message) || "could not build capture" };
      }
      if (opts.projectId) payload.requested_project_id = String(opts.projectId);
      if (manual) captured = true;
      return { ok: true, payload };
    }

    async function maybeAuto(trigger) {
      if (captured) return;
      const config = await ctx.getConfig();
      ctx.configCache = config;
      if (!config || config.paused || !config.captureWeb) return;
      const check = CB.shouldCaptureUrl(currentUrl, { manual: false, excludedDomains: config.excludedDomains || [] });
      if (!check.ok) {
        lastReason = check.reason;
        return;
      }
      if (trigger === "dwell" || trigger === "scroll") {
        const pct = scrollPercent();
        const doc = document.documentElement;
        const shortPage = (doc.scrollHeight || 0) <= window.innerHeight * 1.25 + 100;
        if (!(pct >= (Number(config.minScrollPercent) || 0) || shortPage)) return;
      }
      if (trigger === "max_dwell") {
        if (!document.body || (document.body.innerText || "").length < 600) return;
      }
      const built = await buildCapture({ manual: false });
      if (!built.ok) {
        lastReason = built.reason;
        return;
      }
      const sig = CB.contentSignature(built.payload);
      if (sig === lastAutoSignature && currentUrl === built.payload.url) return;
      captured = true;
      lastAutoSignature = sig;
      await ctx.submit(built.payload, false);
    }

    function clearTimers() {
      clearTimeout(dwellTimer);
      clearTimeout(maxTimer);
      dwellTimer = null;
      maxTimer = null;
    }

    async function arm() {
      clearTimers();
      armed = false;
      dwellElapsed = false;
      captured = false;
      lastAutoSignature = "";
      lastReason = "";
      const config = await ctx.getConfig();
      ctx.configCache = config;
      if (!config || config.paused || !config.captureWeb) {
        lastReason = config && config.paused ? "paused" : "web_capture_disabled";
        return;
      }
      const check = CB.shouldCaptureUrl(currentUrl, { manual: false, excludedDomains: config.excludedDomains || [] });
      if (!check.ok) {
        lastReason = check.reason;
        return;
      }
      armed = true;
      const dwell = Math.max(0, Number(config.minDwellMs) || 0);
      dwellTimer = setTimeout(() => {
        dwellElapsed = true;
        maybeAuto("dwell").catch(() => {});
      }, dwell);
      maxTimer = setTimeout(() => {
        maybeAuto("max_dwell").catch(() => {});
      }, Math.max(dwell * 3, 15000));
    }

    function onUrlMaybeChanged() {
      if (location.href === currentUrl) return;
      currentUrl = location.href;
      arm().catch(() => {});
    }

    function onScroll() {
      if (dwellElapsed && armed) maybeAuto("scroll").catch(() => {});
    }

    function start() {
      window.addEventListener("scroll", onScroll, { passive: true, capture: true });
      window.addEventListener("popstate", onUrlMaybeChanged);
      window.addEventListener("hashchange", onUrlMaybeChanged);
      pollTimer = setInterval(onUrlMaybeChanged, 1000);
      arm().catch(() => {});
    }

    function onConfigChanged() {
      arm().catch(() => {});
    }

    return {
      kind: "web",
      buildCapture,
      start,
      onConfigChanged,
      getInfo() {
        return { url: location.href, host: location.hostname, paused: !armed && lastReason === "paused", lastReason };
      },
    };
  }

  /* --------------------------------------------------------------- YouTube */

  function createYouTubeAdapter(ctx) {
    let timer = null;
    let pollTimer = null;
    let currentUrl = location.href;
    let autoCapturedFor = "";
    let building = false;

    function readMeta() {
      const videoId = CB.youtubeVideoId(location.href);
      const titleEl = q(document, "h1.ytd-watch-metadata yt-formatted-string, h1.title yt-formatted-string, ytd-video-primary-info-renderer h1, h1 yt-formatted-string");
      const ogTitle = q(document, 'meta[property="og:title"]') || q(document, 'meta[name="title"]');
      let title = cleanInline((titleEl && titleEl.innerText) || (ogTitle && ogTitle.content) || document.title.replace(/\s*-\s*YouTube\s*$/i, ""), 240);
      title = title || "YouTube video " + videoId;
      const channelEl = q(document, "ytd-video-owner-renderer #channel-name a, ytd-channel-name a, #owner #channel-name yt-formatted-string, ytd-channel-name yt-formatted-string, ytd-channel-name #text");
      const channel = cleanInline((channelEl && channelEl.innerText) || "", 120);
      const descEl = q(document, "#description-inline-expander, ytd-text-inline-expander, #description ytd-text-inline-expander, #description");
      const metaDesc = q(document, 'meta[name="description"]');
      let description = ((descEl && descEl.innerText) || (metaDesc && metaDesc.content) || "").replace(/\r\n?/g, "\n");
      description = description
        .split("\n")
        .map((line) => line.replace(/[ \t]+/g, " ").trim())
        .filter((line) => line && !/^\.\.\.(more|less)$/i.test(line))
        .join("\n")
        .replace(/\n{3,}/g, "\n\n")
        .trim()
        .slice(0, 4000);
      return { videoId, title, channel, description };
    }

    function scrapeTranscript() {
      let nodes = qa(document, "ytd-transcript-segment-renderer");
      if (!nodes.length) nodes = qa(document, "ytm-transcript-segment-renderer, [class*='transcript-segment-renderer']");
      const segments = [];
      for (const node of nodes) {
        const timeEl = q(node, ".segment-timestamp, #timestamp, [class*='timestamp']");
        const textEl = q(node, ".segment-text, #segment-text, yt-formatted-string.segment-text, [class*='segment-text']");
        const time = cleanInline((timeEl && (timeEl.innerText || timeEl.textContent)) || "", 20);
        const text = cleanInline((textEl && (textEl.innerText || textEl.textContent)) || "", 2000);
        if (!text) continue;
        segments.push({ t: time, text });
      }
      return CB.normalizeSegments(segments);
    }

    async function openTranscriptPanel(maxWaitMs) {
      if (qa(document, "ytd-transcript-segment-renderer").length) return true;
      const expand = q(document, "#description-inline-expander #expand, ytd-text-inline-expander #expand, tp-yt-paper-button#expand, #expand");
      if (expand && expand.offsetParent !== null) {
        try {
          expand.click();
          await sleep(400);
        } catch (err) {
          /* ignore */
        }
      }
      const buttons = qa(document, "button, tp-yt-paper-button, yt-button-shape button, ytd-button-renderer button").filter((btn) => {
        const label = [btn.getAttribute("aria-label") || "", btn.getAttribute("title") || "", btn.innerText || ""].join(" ");
        return /transcript/i.test(label);
      });
      const button = buttons.find((b) => b.offsetParent !== null) || buttons[0];
      if (!button) return false;
      try {
        button.click();
      } catch (err) {
        return false;
      }
      const deadline = Date.now() + Math.max(800, Number(maxWaitMs) || 3500);
      while (Date.now() < deadline) {
        await sleep(200);
        if (qa(document, "ytd-transcript-segment-renderer").length) {
          await sleep(250);
          return true;
        }
      }
      return false;
    }

    async function buildCapture(options) {
      const opts = options || {};
      if (building) return { ok: false, reason: "capture_in_progress" };
      building = true;
      try {
        const manual = Boolean(opts.manual);
        const config = await ctx.getConfig();
        ctx.configCache = config;
        const videoId = CB.youtubeVideoId(location.href);
        if (!videoId) return { ok: false, reason: "not_a_video" };
        const check = CB.shouldCaptureUrl(location.href, { manual, excludedDomains: config.excludedDomains || [] });
        if (!check.ok) return { ok: false, reason: check.reason };
        let transcriptOpened = false;
        if (opts.wantTranscript) transcriptOpened = await openTranscriptPanel(3500);
        const meta = readMeta();
        const segments = scrapeTranscript();
        const video = q(document, "video");
        const currentTime = video && Number.isFinite(video.currentTime) ? video.currentTime : 0;
        let payload;
        try {
          payload = CB.buildYouTubeCapture({
            videoId: meta.videoId || videoId,
            title: meta.title,
            channel: meta.channel,
            description: meta.description,
            segments,
            currentTime,
            trigger: manual ? "manual" : "dwell",
            redact: config.redactSecrets !== false,
          });
        } catch (err) {
          return { ok: false, reason: (err && err.message) || "could not build capture" };
        }
        payload.metadata.transcript_state = segments.length
          ? opts.wantTranscript
            ? "visible_segments_captured"
            : "visible_segments_captured"
          : opts.wantTranscript
            ? "transcript_unavailable"
            : "transcript_not_opened";
        if (opts.wantTranscript) {
          payload.metadata.transcript_panel_opened = transcriptOpened;
          payload.metadata.transcript_note = segments.length
            ? "Captured the transcript segments currently visible in the YouTube transcript panel; long videos may be virtualized."
            : "No transcript panel or segments were found. The video description was captured instead.";
        }
        if (opts.projectId) payload.requested_project_id = String(opts.projectId);
        if (manual) autoCapturedFor = videoId;
        return { ok: true, payload };
      } finally {
        building = false;
      }
    }

    async function arm() {
      clearTimeout(timer);
      const config = await ctx.getConfig();
      ctx.configCache = config;
      if (!config || config.paused || !config.captureYouTube) return;
      const videoId = CB.youtubeVideoId(location.href);
      if (!videoId) return;
      const check = CB.shouldCaptureUrl(location.href, { manual: false, excludedDomains: config.excludedDomains || [] });
      if (!check.ok) return;
      const wait = Math.max(1500, Number(config.minDwellMs) || 0);
      timer = setTimeout(() => {
        (async () => {
          if (autoCapturedFor === videoId) return;
          if (CB.youtubeVideoId(location.href) !== videoId) return;
          const built = await buildCapture({ manual: false, wantTranscript: false });
          if (!built.ok) return;
          autoCapturedFor = videoId;
          await ctx.submit(built.payload, false);
        })().catch(() => {});
      }, wait);
    }

    function onNav() {
      const videoId = CB.youtubeVideoId(location.href);
      const href = location.href;
      if (href === currentUrl && videoId === CB.youtubeVideoId(currentUrl)) return;
      const previousVideo = CB.youtubeVideoId(currentUrl);
      currentUrl = href;
      if (previousVideo === videoId && videoId) return; // only query/hash changed on same video
      arm().catch(() => {});
    }

    function start() {
      window.addEventListener("yt-navigate-finish", onNav);
      window.addEventListener("popstate", onNav);
      document.addEventListener("yt-page-data-updated", onNav);
      pollTimer = setInterval(onNav, 1000);
      arm().catch(() => {});
    }

    function onConfigChanged() {
      arm().catch(() => {});
    }

    return {
      kind: "youtube",
      buildCapture,
      start,
      onConfigChanged,
    };
  }

  /* ------------------------------------------------------------- AI chats */

  const UI_NOISE_LINES = /^(copy|copy code|copied|edit|share|retry|regenerate|read aloud|listen|good response|bad response|thumbs up|thumbs down|report|show more|show less|you said|chatgpt said|claude said|gemini said|you|assistant|save & submit|cancel|stop generating|continue generating|new chat|temporary chat|branch in new chat|delete|rename)$/i;

  function cleanMessageText(el) {
    if (!el) return "";
    let raw = "";
    try {
      raw = el.innerText || el.textContent || "";
    } catch (err) {
      raw = "";
    }
    const lines = raw.replace(/\r\n?/g, "\n").split("\n").map((line) => line.replace(/[ \t]+/g, " ").trim());
    const kept = [];
    for (const line of lines) {
      if (!line) {
        if (kept.length && kept[kept.length - 1] !== "") kept.push("");
        continue;
      }
      if (UI_NOISE_LINES.test(line)) continue;
      kept.push(line);
    }
    return kept.join("\n").replace(/\n{3,}/g, "\n\n").trim();
  }

  function createChatAdapter(ctx, provider) {
    const providerName = { chatgpt: "ChatGPT", claude: "Claude", gemini: "Gemini" }[provider] || "AI";
    let timer = null;
    let pollTimer = null;
    let observer = null;
    let currentUrl = location.href;
    let lastAutoSignature = "";
    let lastAutoTurns = 0;
    let lastAutoAt = 0;
    let autoCaptures = 0;
    let building = false;

    function pageTitle(turns) {
      let raw = cleanInline(document.title || "", 200).replace(/\s*[-|–—]\s*(ChatGPT|Claude|Gemini)\s*$/i, "").trim();
      if (raw && !new RegExp("^" + providerName + "$", "i").test(raw)) return raw;
      const firstUser = turns.find((t) => t.role === "user");
      return firstUser ? cleanInline(firstUser.text, 100) : providerName + " conversation";
    }

    function extractTurns() {
      let nodes = [];
      if (provider === "chatgpt") {
        const roleNodes = qa(document, "[data-message-author-role]").filter((el) => el.offsetParent !== null);
        if (roleNodes.length) {
          nodes = roleNodes.map((el) => {
            const inner = q(el, ".markdown, .whitespace-pre-wrap") || el;
            return { role: el.getAttribute("data-message-author-role") || "", text: cleanMessageText(inner) };
          });
        } else {
          for (const article of qa(document, 'article[data-testid^="conversation-turn"]')) {
            const roleNode = q(article, "[data-message-author-role]");
            let role = roleNode ? roleNode.getAttribute("data-message-author-role") || "" : "";
            if (!role) {
              const heading = q(article, "h5, h6");
              role = /you|user/i.test((heading && heading.innerText) || "") ? "user" : "assistant";
            }
            const body = q(article, ".markdown, .whitespace-pre-wrap") || article;
            nodes.push({ role, text: cleanMessageText(body) });
          }
        }
      } else if (provider === "claude") {
        const selector = '[data-testid="user-message"], [data-testid="assistant-message"], .font-claude-response, .font-claude-message, .font-user-message';
        const all = qa(document, selector).filter((el) => el.offsetParent !== null);
        const top = all.filter((el) => !all.some((other) => other !== el && other.contains(el)));
        nodes = top.map((el) => {
          const cls = typeof el.className === "string" ? el.className : "";
          const isUser =
            el.matches('[data-testid="user-message"]') ||
            el.matches(".font-user-message") ||
            /font-user-message/.test(cls) ||
            Boolean(el.closest('[data-testid="user-message"]'));
          const inner = !isUser ? q(el, ".font-claude-message, .markdown, .prose") || el : el;
          return { role: isUser ? "user" : "assistant", text: cleanMessageText(inner) };
        });
      } else if (provider === "gemini") {
        const els = qa(document, "user-query, model-response").filter((el) => el.offsetParent !== null);
        nodes = els.map((el) => {
          const isUser = el.tagName.toLowerCase() === "user-query";
          const inner = q(el, ".query-text, .markdown, .response-content, message-content") || el;
          return { role: isUser ? "user" : "assistant", text: cleanMessageText(inner) };
        });
      }
      return CB.normalizeTurns(nodes);
    }

    async function buildCapture(options) {
      const opts = options || {};
      if (building) return { ok: false, reason: "capture_in_progress" };
      building = true;
      try {
        const manual = Boolean(opts.manual);
        const config = await ctx.getConfig();
        ctx.configCache = config;
        const check = CB.shouldCaptureUrl(location.href, { manual, excludedDomains: config.excludedDomains || [] });
        if (!check.ok) return { ok: false, reason: check.reason };
        const turns = extractTurns();
        if (!turns.length) return { ok: false, reason: "no_conversation_turns_found" };
        if (!manual) {
          if (turns.length < 2) return { ok: false, reason: "not_enough_turns" };
          if (!turns.some((t) => t.role === "assistant")) return { ok: false, reason: "no_assistant_turn" };
        }
        let payload;
        try {
          payload = CB.buildAiChatCapture({
            provider,
            url: location.href,
            title: pageTitle(turns),
            turns,
            trigger: manual ? "manual" : "auto",
            redact: config.redactSecrets !== false,
          });
        } catch (err) {
          return { ok: false, reason: (err && err.message) || "could not build capture" };
        }
        if (opts.projectId) payload.requested_project_id = String(opts.projectId);
        return { ok: true, payload };
      } finally {
        building = false;
      }
    }

    async function maybeAuto() {
      const config = await ctx.getConfig();
      ctx.configCache = config;
      if (!config || config.paused || !config.captureAiChat) return;
      const check = CB.shouldCaptureUrl(location.href, { manual: false, excludedDomains: config.excludedDomains || [] });
      if (!check.ok) return;
      const turns = extractTurns();
      if (turns.length < 2 || !turns.some((t) => t.role === "assistant")) return;
      let payload;
      try {
        payload = CB.buildAiChatCapture({
          provider,
          url: location.href,
          title: pageTitle(turns),
          turns,
          trigger: "auto",
          redact: config.redactSecrets !== false,
        });
      } catch (err) {
        return;
      }
      const signature = CB.contentSignature(payload);
      const now = Date.now();
      if (signature === lastAutoSignature) return;
      if (autoCaptures >= 10) return;
      if (now - lastAutoAt < 15000) {
        settle(4000);
        return;
      }
      lastAutoSignature = signature;
      lastAutoTurns = turns.length;
      lastAutoAt = now;
      autoCaptures += 1;
      await ctx.submit(payload, false);
    }

    function settle(ms) {
      clearTimeout(timer);
      timer = setTimeout(() => {
        maybeAuto().catch(() => {});
      }, ms || 3000);
    }

    function onUrlChangeIfAny() {
      if (location.href === currentUrl) return;
      currentUrl = location.href;
      lastAutoSignature = "";
      lastAutoTurns = 0;
      lastAutoAt = 0;
      autoCaptures = 0;
      settle(2500);
    }

    function start() {
      try {
        observer = new MutationObserver(() => {
          onUrlChangeIfAny();
          settle(3000);
        });
        observer.observe(document.body || document.documentElement, {
          childList: true,
          subtree: true,
          characterData: true,
        });
      } catch (err) {
        /* fall back to polling only */
      }
      pollTimer = setInterval(onUrlChangeIfAny, 1000);
      window.addEventListener("popstate", onUrlChangeIfAny);
      settle(3000);
    }

    function onConfigChanged() {
      settle(1200);
    }

    return {
      kind: "chat",
      provider,
      buildCapture,
      start,
      onConfigChanged,
    };
  }

  window.CBAdapters = {
    create(ctx) {
      const host = (location.hostname || "").toLowerCase();
      const provider = CB.classifyChatHost(host);
      if (provider) return createChatAdapter(ctx, provider);
      if (CB.isYouTubeHost(host)) return createYouTubeAdapter(ctx);
      return createGenericWebAdapter(ctx);
    },
    collectVisibleText,
    cleanMessageText,
    scrollPercent,
  };
})();
