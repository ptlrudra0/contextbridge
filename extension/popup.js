/* ContextBridge popup: explicit captures, project selector, status and pause. */
(function () {
  "use strict";

  const $ = (id) => document.getElementById(id);
  const els = {
    conn: $("conn"),
    mode: $("mode"),
    modeDetail: $("mode-detail"),
    togglePause: $("toggle-pause"),
    queueBanner: $("queue-banner"),
    project: $("project"),
    pageTitle: $("page-title"),
    pageHost: $("page-host"),
    btnCapture: $("btn-capture"),
    btnTranscript: $("btn-transcript"),
    btnSelection: $("btn-selection"),
    selectionHint: $("selection-hint"),
    noteKind: $("note-kind"),
    noteTitle: $("note-title"),
    noteBody: $("note-body"),
    btnNote: $("btn-note"),
    btnClearNote: $("btn-clear-note"),
    result: $("result"),
    last: $("last"),
    openDashboard: $("open-dashboard"),
    retryQueue: $("retry-queue"),
    openOptions: $("open-options"),
  };

  let state = {
    config: null,
    queue: [],
    last: null,
    api: { ok: false, projects: [], offline: true },
    tab: null,
    selection: "",
    busy: false,
  };

  async function send(message) {
    try {
      return (await chrome.runtime.sendMessage(message)) || { ok: false, reason: "no response" };
    } catch (err) {
      return { ok: false, reason: String((err && err.message) || err) };
    }
  }

  function showResult(message, kind) {
    if (!message) {
      els.result.hidden = true;
      return;
    }
    els.result.textContent = message;
    els.result.className = "result " + (kind || "info");
    els.result.hidden = false;
  }

  function setBusy(busy) {
    state.busy = busy;
    renderPageCard();
    renderNoteButtons();
  }

  function renderConnection() {
    const api = state.api || {};
    els.conn.className = "pill";
    if (api.ok) {
      els.conn.textContent = "Connected";
      els.conn.classList.add("ok");
    } else if (api.auth) {
      els.conn.textContent = "Locked";
      els.conn.classList.add("warn");
      els.conn.title = "The API token is missing or wrong. Open Settings to set it.";
    } else if (api.offline) {
      els.conn.textContent = "Offline";
      els.conn.classList.add("err");
      els.conn.title = "Start the ContextBridge dashboard with: contextbridge serve";
    } else {
      els.conn.textContent = "Unavailable";
      els.conn.classList.add("err");
    }
  }

  function renderProjectOptions() {
    const current = els.project.value;
    const projects = (state.api && state.api.projects) || [];
    els.project.textContent = "";
    const auto = document.createElement("option");
    auto.value = "";
    auto.textContent = projects.length ? "Auto-detect project" : "Auto-detect (no projects yet)";
    els.project.appendChild(auto);
    for (const project of projects) {
      const opt = document.createElement("option");
      opt.value = project.id;
      opt.textContent = `${project.name} (${project.item_count ?? 0})`;
      els.project.appendChild(opt);
    }
    if (current && Array.from(els.project.options).some((o) => o.value === current)) {
      els.project.value = current;
    }
  }

  function renderMode() {
    const config = state.config;
    if (!config) return;
    if (config.paused) {
      els.mode.textContent = "Capture paused";
      els.modeDetail.textContent = "Automatic captures are ignored; manual saves still work.";
      els.togglePause.textContent = "Resume";
    } else {
      els.mode.textContent = "Auto-capture on";
      const parts = [];
      if (config.captureWeb) parts.push("web");
      if (config.captureYouTube) parts.push("YouTube");
      if (config.captureAiChat) parts.push("AI chats");
      els.modeDetail.textContent = parts.length ? "Watching: " + parts.join(" · ") : "All automatic sources are off.";
      els.togglePause.textContent = "Pause";
    }
    if (state.api && state.api.ok && state.api.serverPaused) {
      els.modeDetail.textContent += " Server capture is paused too.";
    }
  }

  function renderQueue() {
    const queue = state.queue || [];
    const api = state.api || {};
    if (api.auth) {
      els.queueBanner.hidden = false;
      els.queueBanner.className = "banner err";
      els.queueBanner.textContent = "API token missing or rejected. Set it in Settings — captures are queued meanwhile.";
    } else if (queue.length) {
      els.queueBanner.hidden = false;
      els.queueBanner.className = "banner warn";
      const detail = queue[0].lastError ? ` Last error: ${queue[0].lastError}` : "";
      els.queueBanner.textContent = `${queue.length} capture(s) waiting to send.${detail}`;
    } else {
      els.queueBanner.hidden = true;
    }
    els.retryQueue.hidden = !(queue.length > 0);
  }

  function renderLast() {
    const last = state.last;
    if (!last) {
      els.last.hidden = true;
      return;
    }
    els.last.hidden = false;
    const when = new Date(last.at);
    const time = Number.isNaN(when.getTime()) ? "" : when.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
    els.last.textContent = `Last capture${time ? " (" + time + ")" : ""}: ${last.message || last.status || ""}`;
    els.last.title = last.message || "";
  }

  function renderPageCard() {
    const tab = state.tab;
    if (!tab) {
      els.pageTitle.textContent = "No active page";
      els.pageHost.textContent = "";
      els.btnCapture.disabled = true;
      els.btnTranscript.hidden = true;
      els.btnSelection.disabled = true;
      return;
    }
    if (!tab.capturable) {
      els.pageTitle.textContent = "This page cannot be captured";
      els.pageHost.textContent = "ContextBridge only reads http(s) web pages.";
      els.btnCapture.disabled = true;
      els.btnTranscript.hidden = true;
      els.btnSelection.disabled = true;
      els.selectionHint.textContent = "";
      return;
    }
    els.pageTitle.textContent = tab.title || tab.url;
    els.pageHost.textContent = tab.host || tab.url;
    if (tab.chatProvider) {
      els.btnCapture.textContent = "Capture conversation";
    } else if (tab.isYouTube) {
      els.btnCapture.textContent = "Capture video";
    } else {
      els.btnCapture.textContent = "Capture page";
    }
    els.btnTranscript.hidden = !tab.isYouTube;
    els.btnCapture.disabled = state.busy;
    els.btnTranscript.disabled = state.busy;
    const hasSelection = Boolean(state.selection && state.selection.trim());
    els.btnSelection.disabled = state.busy || !hasSelection;
    if (hasSelection) {
      const preview = state.selection.replace(/\s+/g, " ").trim().slice(0, 90);
      els.btnSelection.textContent = "Save selection";
      els.selectionHint.textContent = `Selected: “${preview}${state.selection.length > 90 ? "…" : ""}”`;
    } else {
      els.btnSelection.textContent = "Save selection";
      els.selectionHint.textContent = "Select text on the page to save a quote.";
    }
  }

  function renderNoteButtons() {
    els.btnNote.disabled = state.busy;
    els.btnClearNote.disabled = state.busy;
  }

  function renderAll() {
    renderConnection();
    renderProjectOptions();
    renderMode();
    renderQueue();
    renderLast();
    renderPageCard();
    renderNoteButtons();
  }

  async function refresh(preserveResult) {
    const [cfgRes, apiRes, tabRes, selRes] = await Promise.all([
      send({ type: "cb:get-config" }),
      send({ type: "cb:api-state" }),
      send({ type: "cb:active-tab" }),
      send({ type: "cb:get-selection" }),
    ]);
    if (cfgRes && cfgRes.ok) {
      state.config = cfgRes.config;
      state.queue = cfgRes.queue || [];
      state.last = cfgRes.last || null;
    }
    state.api = apiRes || { ok: false, projects: [] };
    state.tab = tabRes && tabRes.ok ? tabRes.tab : null;
    state.selection = selRes && selRes.ok ? selRes.selection || "" : "";
    if (!preserveResult) {
      /* keep any visible result until the user acts again */
    }
    renderAll();
  }

  async function withBusy(fn) {
    if (state.busy) return;
    setBusy(true);
    try {
      await fn();
    } finally {
      setBusy(false);
    }
  }

  els.togglePause.addEventListener("click", () =>
    withBusy(async () => {
      const next = !(state.config && state.config.paused);
      const res = await send({ type: "cb:set-paused", paused: next });
      if (res && res.ok) {
        state.config = res.config;
        renderMode();
        showResult(next ? "Capture paused. Manual saves still work." : "Capture resumed.", "info");
      } else {
        showResult((res && res.reason) || "Could not change pause state.", "error");
      }
    })
  );

  els.project.addEventListener("change", () => {
    /* selection is read freshly when saving */
  });

  els.btnCapture.addEventListener("click", () =>
    withBusy(async () => {
      const res = await send({
        type: "cb:capture-active",
        wantTranscript: false,
        projectId: els.project.value || "",
      });
      showResult(res.message || res.reason || "Capture finished", res.ok ? "ok" : "error");
      await refresh(true);
    })
  );

  els.btnTranscript.addEventListener("click", () =>
    withBusy(async () => {
      showResult("Opening the YouTube transcript panel if available…", "info");
      const res = await send({
        type: "cb:capture-active",
        wantTranscript: true,
        projectId: els.project.value || "",
      });
      showResult(res.message || res.reason || "Capture finished", res.ok ? "ok" : "error");
      await refresh(true);
    })
  );

  els.btnSelection.addEventListener("click", () =>
    withBusy(async () => {
      const res = await send({ type: "cb:save-selection", projectId: els.project.value || "" });
      showResult(res.message || res.reason || "Selection saved", res.ok ? "ok" : "error");
      await refresh(true);
    })
  );

  els.btnNote.addEventListener("click", () =>
    withBusy(async () => {
      const body = els.noteBody.value.trim();
      if (!body) {
        showResult("Write a note first.", "error");
        return;
      }
      const res = await send({
        type: "cb:save-note",
        body,
        title: els.noteTitle.value.trim(),
        kind: els.noteKind.value,
        projectId: els.project.value || "",
      });
      showResult(res.message || res.reason || "Note saved", res.ok ? "ok" : "error");
      if (res.ok) {
        els.noteBody.value = "";
        els.noteTitle.value = "";
      }
      await refresh(true);
    })
  );

  els.btnClearNote.addEventListener("click", () => {
    els.noteBody.value = "";
    els.noteTitle.value = "";
    els.noteBody.focus();
  });

  els.retryQueue.addEventListener("click", () =>
    withBusy(async () => {
      const res = await send({ type: "cb:flush-queue" });
      const remaining = res.remaining ?? 0;
      if (res.flushed > 0 && remaining === 0) {
        showResult(`Sent ${res.flushed} queued capture(s).`, "ok");
      } else if (res.lastError) {
        showResult(`${remaining} still queued — ${res.lastError}`, "error");
      } else {
        showResult(`Queue checked; ${remaining} waiting.`, "info");
      }
      await refresh(true);
    })
  );

  els.openDashboard.addEventListener("click", async () => {
    await send({ type: "cb:open-dashboard" });
    window.close();
  });

  els.openOptions.addEventListener("click", async () => {
    await send({ type: "cb:open-options" });
    window.close();
  });

  refresh(false).catch((err) => {
    showResult(String((err && err.message) || err), "error");
  });
})();
