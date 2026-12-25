/*
 * Content script bridge between page adapters and the service worker.
 * Runs in the extension's isolated world; page JavaScript cannot read or call
 * these objects or the extension token.
 */
(function () {
  "use strict";
  if (window.__cbContentLoaded) return;
  window.__cbContentLoaded = true;
  if (!window.CB || !window.CBAdapters) return;

  let adapter = null;
  let toastTimer = null;

  function selectionText() {
    try {
      const sel = window.getSelection();
      return sel ? String(sel).slice(0, 12000).trim() : "";
    } catch (err) {
      return "";
    }
  }

  function showToast(message, isError) {
    let el = document.getElementById("cb-ext-toast");
    if (!el) {
      el = document.createElement("div");
      el.id = "cb-ext-toast";
      el.setAttribute("role", "status");
      Object.assign(el.style, {
        position: "fixed",
        right: "20px",
        bottom: "20px",
        zIndex: "2147483647",
        maxWidth: "380px",
        padding: "10px 14px",
        borderRadius: "8px",
        background: "#111827",
        color: "#ffffff",
        font: "13px/1.4 system-ui, -apple-system, Segoe UI, sans-serif",
        boxShadow: "0 8px 24px rgba(0,0,0,0.25)",
        pointerEvents: "none",
        transition: "opacity 0.2s ease",
      });
      (document.body || document.documentElement).appendChild(el);
    }
    el.style.background = isError ? "#b91c1c" : "#111827";
    el.textContent = String(message || "");
    el.style.opacity = "1";
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => {
      if (el) el.style.opacity = "0";
      setTimeout(() => {
        if (el && el.parentNode) el.parentNode.removeChild(el);
      }, 250);
    }, 3200);
  }

  const ctx = {
    configCache: {},
    async getConfig() {
      try {
        const res = await chrome.runtime.sendMessage({ type: "cb:get-public-config" });
        if (res && res.ok && res.config) {
          ctx.configCache = res.config;
          return res.config;
        }
      } catch (err) {
        /* extension reloaded or background asleep; use last known config */
      }
      return ctx.configCache || CB.normalizeConfig({});
    },
    async submit(payload, manual) {
      try {
        const res = await chrome.runtime.sendMessage({ type: "cb:capture", payload, manual: Boolean(manual) });
        return res || { ok: false, reason: "no response from extension background" };
      } catch (err) {
        return { ok: false, reason: String((err && err.message) || err) };
      }
    },
    toast: showToast,
  };

  function pageInfo() {
    return {
      ok: true,
      url: location.href,
      title: document.title || "",
      host: location.hostname || "",
      selection: selectionText(),
    };
  }

  chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
    if (!message || typeof message.type !== "string") return false;
    const type = message.type;

    if (type === "cb:get-selection") {
      sendResponse(pageInfo());
      return false;
    }
    if (type === "cb:show-toast") {
      showToast(message.message || "", Boolean(message.error));
      sendResponse({ ok: true });
      return false;
    }
    if (type === "cb:config-changed") {
      if (adapter && typeof adapter.onConfigChanged === "function") {
        Promise.resolve(adapter.onConfigChanged()).catch(() => {});
      }
      sendResponse({ ok: true });
      return false;
    }
    if (type === "cb:capture-now") {
      (async () => {
        if (!adapter) return { ok: false, reason: "page_not_ready" };
        const built = await adapter.buildCapture({
          manual: true,
          wantTranscript: Boolean(message.wantTranscript),
          projectId: message.projectId || "",
        });
        return built;
      })().then(
        (result) => sendResponse(result),
        (err) => sendResponse({ ok: false, reason: String((err && err.message) || err) })
      );
      return true;
    }
    return false;
  });

  try {
    adapter = window.CBAdapters.create(ctx);
    if (adapter) adapter.start();
  } catch (err) {
    console.warn("[ContextBridge] adapter failed to start:", err && err.message ? err.message : err);
  }
})();
