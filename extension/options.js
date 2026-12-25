/* ContextBridge extension options page. */
(function () {
  "use strict";

  const $ = (id) => document.getElementById(id);
  const els = {
    apiBase: $("apiBase"),
    token: $("token"),
    paused: $("paused"),
    captureWeb: $("captureWeb"),
    captureYouTube: $("captureYouTube"),
    captureAiChat: $("captureAiChat"),
    redactSecrets: $("redactSecrets"),
    excludedDomains: $("excludedDomains"),
    minDwellMs: $("minDwellMs"),
    minScrollPercent: $("minScrollPercent"),
    maxContentChars: $("maxContentChars"),
    save: $("save"),
    test: $("test"),
    connStatus: $("conn-status"),
    openDashboard: $("open-dashboard"),
    toast: $("toast"),
    statusBox: $("status-box"),
    retry: $("retry"),
    retryStatus: $("retry-status"),
  };

  let loadedConfig = {};

  async function send(message) {
    try {
      return (await chrome.runtime.sendMessage(message)) || { ok: false, reason: "no response" };
    } catch (err) {
      return { ok: false, reason: String((err && err.message) || err) };
    }
  }

  let toastTimer = null;
  function toast(message, isError) {
    els.toast.textContent = message;
    els.toast.className = "toast" + (isError ? " err" : "");
    els.toast.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => {
      els.toast.hidden = true;
    }, 3600);
  }

  function fill(config) {
    loadedConfig = config || {};
    els.apiBase.value = config.apiBase || "";
    els.token.value = config.token || "";
    els.paused.checked = Boolean(config.paused);
    els.captureWeb.checked = config.captureWeb !== false;
    els.captureYouTube.checked = config.captureYouTube !== false;
    els.captureAiChat.checked = config.captureAiChat !== false;
    els.redactSecrets.checked = config.redactSecrets !== false;
    els.excludedDomains.value = (config.excludedDomains || []).join("\n");
    els.minDwellMs.value = config.minDwellMs ?? 4000;
    els.minScrollPercent.value = config.minScrollPercent ?? 60;
    els.maxContentChars.value = config.maxContentChars ?? 60000;
  }

  function collect() {
    return {
      ...loadedConfig,
      apiBase: els.apiBase.value.trim(),
      token: els.token.value.trim(),
      paused: els.paused.checked,
      captureWeb: els.captureWeb.checked,
      captureYouTube: els.captureYouTube.checked,
      captureAiChat: els.captureAiChat.checked,
      redactSecrets: els.redactSecrets.checked,
      excludedDomains: els.excludedDomains.value,
      minDwellMs: Number(els.minDwellMs.value),
      minScrollPercent: Number(els.minScrollPercent.value),
      maxContentChars: Number(els.maxContentChars.value),
    };
  }

  function describeStatus(res) {
    const config = res.config || {};
    const queue = res.queue || [];
    const last = res.last;
    const lines = [];
    lines.push(`API base: ${config.apiBase || "(none)"}`);
    lines.push(`Token: ${config.token ? "saved in this browser" : "none"}`);
    lines.push(`Automatic capture: ${config.paused ? "paused" : "on"}`);
    lines.push(`Retry queue: ${queue.length ? queue.length + " waiting" : "empty"}`);
    if (queue.length) {
      for (const entry of queue.slice(0, 3)) {
        lines.push(`  · ${entry.title || "(untitled)"} — attempt ${entry.attempts}${entry.lastError ? ", " + entry.lastError : ""}`);
      }
    }
    if (last) {
      const when = new Date(last.at);
      lines.push(`Last capture: ${Number.isNaN(when.getTime()) ? "" : when.toLocaleString()} — ${last.message || last.status || ""}`);
    } else {
      lines.push("Last capture: nothing captured yet");
    }
    return lines.join("\n");
  }

  async function load() {
    const res = await send({ type: "cb:get-config" });
    if (res && res.ok) {
      fill(res.config || {});
      els.statusBox.textContent = describeStatus(res);
    } else {
      els.statusBox.textContent = "Could not load settings: " + ((res && res.reason) || "unknown error");
    }
  }

  async function save() {
    const res = await send({ type: "cb:save-config", config: collect() });
    if (res && res.ok) {
      loadedConfig = res.config || {};
      return res.config;
    }
    throw new Error((res && res.reason) || "Could not save settings");
  }

  els.save.addEventListener("click", async () => {
    try {
      await save();
      toast("Settings saved");
      await load();
    } catch (err) {
      toast(String((err && err.message) || err), true);
    }
  });

  els.test.addEventListener("click", async () => {
    els.test.disabled = true;
    els.connStatus.textContent = "Testing…";
    els.connStatus.className = "status";
    try {
      await save();
      const res = await send({ type: "cb:test-connection" });
      if (res && res.ok) {
        els.connStatus.textContent = res.message || "Connected";
        els.connStatus.className = "status ok";
      } else {
        els.connStatus.textContent = (res && res.error) || "Connection failed";
        els.connStatus.className = "status err";
      }
      await load();
    } catch (err) {
      els.connStatus.textContent = String((err && err.message) || err);
      els.connStatus.className = "status err";
    } finally {
      els.test.disabled = false;
    }
  });

  els.retry.addEventListener("click", async () => {
    els.retry.disabled = true;
    els.retryStatus.textContent = "Trying queued captures…";
    els.retryStatus.className = "status";
    try {
      const res = await send({ type: "cb:flush-queue" });
      if (res.flushed > 0) {
        els.retryStatus.textContent = `Sent ${res.flushed}; ${res.remaining} remaining.`;
        els.retryStatus.className = "status ok";
      } else if (res.lastError) {
        els.retryStatus.textContent = `${res.remaining} remaining — ${res.lastError}`;
        els.retryStatus.className = "status err";
      } else {
        els.retryStatus.textContent = res.remaining ? `${res.remaining} waiting for their retry time.` : "Queue is empty.";
      }
      await load();
    } catch (err) {
      els.retryStatus.textContent = String((err && err.message) || err);
      els.retryStatus.className = "status err";
    } finally {
      els.retry.disabled = false;
    }
  });

  els.openDashboard.addEventListener("click", async () => {
    await send({ type: "cb:open-dashboard" });
  });

  load().catch((err) => {
    els.statusBox.textContent = String((err && err.message) || err);
  });
})();
