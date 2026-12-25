const view = document.getElementById("view");
const toastEl = document.getElementById("toast");
const TOKEN_KEY = "cb_token";

const KINDS = [
  "decision",
  "constraint",
  "requirement",
  "finding",
  "question",
  "implementation",
  "idea",
  "note",
  "activity",
];
const STATUSES = [
  "confirmed_decision",
  "possible_idea",
  "ai_suggestion",
  "sourced_finding",
  "verified_discovery",
  "completed_implementation",
  "unresolved_question",
  "constraint",
  "requirement",
  "user_note",
  "activity",
];
const SOURCES = ["web", "youtube", "ai_chat", "manual"];

let state = { projects: [], shares: [], stats: {}, recent: [], inbox: [], settings: {}, has_token: false };
let lastRotatedToken = "";

const esc = (s) =>
  String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

const pretty = (s) => String(s ?? "").replace(/_/g, " ");

function getToken() {
  try {
    return localStorage.getItem(TOKEN_KEY) || "";
  } catch {
    return "";
  }
}

function setToken(value) {
  try {
    if (value) localStorage.setItem(TOKEN_KEY, value);
    else localStorage.removeItem(TOKEN_KEY);
  } catch {
    /* storage can be unavailable in private modes; ignore */
  }
}

async function api(path, opts = {}) {
  const headers = {};
  const token = getToken();
  if (token) headers["Authorization"] = `Bearer ${token}`;
  let body;
  if (opts.body !== undefined && opts.body !== null) {
    body = typeof opts.body === "string" ? opts.body : JSON.stringify(opts.body);
    headers["Content-Type"] = "application/json";
  }
  const res = await fetch(path, { method: opts.method || "GET", headers, body });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const err = new Error(data.error || `request failed (${res.status})`);
    err.status = res.status;
    throw err;
  }
  return data;
}

let toastTimer;
function toast(message, isError = false) {
  toastEl.textContent = message;
  toastEl.className = "toast" + (isError ? " err" : "");
  toastEl.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => (toastEl.hidden = true), 3200);
}

async function refresh() {
  state = await api("/api/state");
  const paused = Boolean(state.settings && state.settings.capture_paused);
  document.getElementById("status").textContent =
    `${state.stats.projects} projects · ${state.stats.items} items · ${paused ? "paused" : "local"}`;
  const badge = document.getElementById("inbox-badge");
  if (badge) {
    const count = state.stats.inbox ?? (state.inbox || []).length ?? 0;
    badge.hidden = !count;
    badge.textContent = count > 99 ? "99+" : String(count);
  }
}

function projectById(id) {
  return state.projects.find((p) => p.id === id || p.name.toLowerCase() === String(id).toLowerCase());
}

function setNav(active) {
  document.querySelectorAll("nav a").forEach((a) => {
    a.classList.toggle("active", a.dataset.nav === active);
  });
}

function projectOptions(selectedId = "") {
  if (!state.projects.length) return `<option value="">No projects yet</option>`;
  return state.projects
    .map(
      (p) =>
        `<option value="${esc(p.id)}" ${p.id === selectedId ? "selected" : ""}>${esc(p.name)} (${p.item_count})</option>`
    )
    .join("");
}

function statusChip(status) {
  const value = status || "user_note";
  return `<span class="chip status-${esc(value)}">${esc(pretty(value))}</span>`;
}

function sourceLabel(e) {
  const kind = e.source_kind || e.source || "capture";
  const app = e.metadata && e.metadata.source_app ? ` · ${e.metadata.source_app}` : "";
  return `${kind}${app}`;
}

/* ------------------------------------------------------------------ screens */

function renderProjects() {
  setNav("projects");
  const paused = Boolean(state.settings && state.settings.capture_paused);
  const rows = state.projects.length
    ? state.projects
        .map(
          (p) => `
      <div class="row">
        <a class="row-name" href="#/p/${esc(p.id)}">${esc(p.name)}</a>
        <span class="row-desc">${esc(p.description || "")}</span>
        <span class="meta">${p.item_count} items${p.shared_in ? ` · ${p.shared_in} shared in` : ""}${
            p.auto_capture === false ? " · auto-capture off" : ""
          }</span>
      </div>`
        )
        .join("")
    : `<div class="empty">No projects yet. Create the first one below.</div>`;

  view.innerHTML = `
    <h1>Projects</h1>
    <p class="lede">Each project keeps its own memory. Nothing crosses between projects unless you share it explicitly.</p>
    ${paused ? `<div class="notice warn">Capture is paused. Automatic captures are being rejected; manual saves still work.</div>` : ""}
    <div class="rows">${rows}</div>
    <h2>New project</h2>
    <form class="stack" id="new-project">
      <label class="field"><span>Name</span>
        <input type="text" name="name" placeholder="ContextBridge" required></label>
      <label class="field"><span>Description</span>
        <input type="text" name="description" placeholder="What this project is, in one line"></label>
      <label class="field"><span>Keywords (optional, comma separated)</span>
        <input type="text" name="keywords" placeholder="postgres, fastapi, connection pool"></label>
      <div class="actions"><button type="submit">Create project</button></div>
    </form>`;

  document.getElementById("new-project").addEventListener("submit", async (e) => {
    e.preventDefault();
    const form = new FormData(e.target);
    try {
      const project = await api("/api/projects", {
        method: "POST",
        body: {
          name: form.get("name"),
          description: form.get("description"),
          keywords: form.get("keywords"),
        },
      });
      await refresh();
      toast(`Created ${project.name}`);
      location.hash = `#/p/${project.id}`;
    } catch (err) {
      toast(err.message, true);
    }
  });
}

async function renderProject(id) {
  setNav("projects");
  const project = projectById(id);
  if (!project) {
    view.innerHTML = `<h1>Not found</h1><p class="lede">No project with that id.</p>`;
    return;
  }
  const [items, status, relations] = await Promise.all([
    api(`/api/projects/${encodeURIComponent(project.id)}`),
    api(`/api/projects/${encodeURIComponent(project.id)}/status`),
    api(`/api/projects/${encodeURIComponent(project.id)}/relations`),
  ]);
  const counts = status.counts || {};
  const briefItem = (it) =>
    `<li>${esc(it.title)} <span class="muted">· ${esc(pretty(it.status || ""))}</span></li>`;
  const briefBox = (title, list, empty) => `
    <div class="brief">
      <h3>${esc(title)}</h3>
      ${list && list.length ? `<ul>${list.map(briefItem).join("")}</ul>` : `<div class="none">${esc(empty)}</div>`}
    </div>`;
  const conflicts = status.conflicts || [];
  const conflictBox = conflicts.length
    ? `<div class="brief">
        <h3>Contradictions</h3>
        <ul>${conflicts
          .map(
            (r) =>
              `<li><strong>${esc(r.from_title)}</strong> <span class="chip danger">contradicts</span> <strong>${esc(
                r.to_title
              )}</strong>${r.note ? ` <span class="muted">(${esc(r.note)})</span>` : ""}</li>`
          )
          .join("")}</ul>
      </div>`
    : "";
  const projectSources = project.allowed_sources || [];
  const projectEdit = `
    <div class="edit-form" data-role="project-edit" hidden>
      <label class="field"><span>Description</span>
        <input type="text" data-field="description" value="${esc(project.description || "")}"></label>
      <label class="field"><span>Keywords (comma separated)</span>
        <input type="text" data-field="keywords" value="${esc((project.keywords || []).join(", "))}"></label>
      <label class="check"><input type="checkbox" data-field="auto_capture" ${
        project.auto_capture ? "checked" : ""
      }><span>Auto-capture events into this project</span></label>
      <div>
        <span class="muted small">Allowed sources (none checked means all sources)</span>
        <div class="actions" style="margin-top:6px">
          ${SOURCES.map(
            (s) => `<label class="check"><input type="checkbox" data-source="${s}" ${
              projectSources.includes(s) ? "checked" : ""
            }><span>${esc(pretty(s))}</span></label>`
          ).join("")}
        </div>
      </div>
      ${
        status.keywords_suggestion && status.keywords_suggestion.length
          ? `<p class="muted small">Keyword ideas from this memory: ${esc(status.keywords_suggestion.join(", "))}</p>`
          : ""
      }
      <div class="actions"><button class="small" data-role="save-project" type="button">Save project</button></div>
    </div>`;

  view.innerHTML = `
    <div style="display:flex;align-items:flex-start;gap:16px;flex-wrap:wrap">
      <div style="flex:1;min-width:240px">
        <h1>${esc(project.name)}</h1>
        <p class="lede" style="margin-bottom:12px">${esc(project.description || "No description.")}</p>
      </div>
      <div class="actions">
        <a class="link small" href="#/capture/${esc(project.id)}">Capture manual item</a>
        <button class="ghost small" data-role="toggle-project-edit" type="button">Edit project</button>
      </div>
    </div>
    ${projectEdit}
    <div class="stats-row">
      <div class="stat"><span class="num">${counts.items_active ?? items.length}</span><span class="lbl">Active items</span></div>
      <div class="stat"><span class="num">${counts.items_superseded ?? 0}</span><span class="lbl">Superseded</span></div>
      <div class="stat"><span class="num">${counts.conflicts ?? conflicts.length}</span><span class="lbl">Conflicts</span></div>
      <div class="stat"><span class="num">${counts.feedback ?? 0}</span><span class="lbl">Corrections learned</span></div>
      <div class="stat"><span class="num">${(project.keywords || []).length}</span><span class="lbl">Keywords</span></div>
    </div>
    <div class="brief-grid">
      ${briefBox("Confirmed decisions", status.decisions || [], "No confirmed decisions yet.")}
      ${briefBox("Open questions", status.open_questions || [], "No open questions.")}
      ${briefBox("AI suggestions (unconfirmed)", status.ai_suggestions || [], "No AI suggestions.")}
      ${briefBox("Possible ideas", status.possible_ideas || [], "No ideas parked.")}
      ${conflictBox}
    </div>
    <h2>Search this project</h2>
    <div class="searchbar">
      <input type="text" id="q" placeholder="Ask this project's memory">
      <button id="go" class="ghost" type="button">Search</button>
    </div>
    <div class="filters">
      <label>Kind
        <select id="filter-kind">
          <option value="">Any kind</option>
          ${KINDS.map((k) => `<option value="${k}">${k}</option>`).join("")}
        </select>
      </label>
      <label>Status
        <select id="filter-status">
          <option value="">Any status</option>
          ${STATUSES.map((s) => `<option value="${s}">${esc(pretty(s))}</option>`).join("")}
        </select>
      </label>
      <label class="check"><input type="checkbox" id="filter-superseded"><span>Include superseded</span></label>
    </div>
    <h2 id="list-label">Stored in this project (${items.length})</h2>
    <div id="items">
      ${
        items.length
          ? items.map(itemCard).join("")
          : `<div class="empty">Nothing stored yet. <a href="#/capture/${esc(project.id)}" style="color:var(--accent)">Capture the first item.</a></div>`
      }
    </div>
    <p class="footnote">Search only sees items in this project, plus items other projects have explicitly shared in.</p>`;

  const editPanel = view.querySelector('[data-role="project-edit"]');
  view.querySelector('[data-role="toggle-project-edit"]').addEventListener("click", () => {
    editPanel.hidden = !editPanel.hidden;
  });
  view.querySelector('[data-role="save-project"]').addEventListener("click", async () => {
    const allowed = SOURCES.filter((s) => editPanel.querySelector(`[data-source="${s}"]`).checked);
    try {
      await api(`/api/projects/${encodeURIComponent(project.id)}`, {
        method: "PATCH",
        body: {
          description: editPanel.querySelector('[data-field="description"]').value,
          keywords: editPanel.querySelector('[data-field="keywords"]').value,
          auto_capture: editPanel.querySelector('[data-field="auto_capture"]').checked,
          allowed_sources: allowed,
        },
      });
      await refresh();
      toast("Project updated");
      await renderProject(project.id);
    } catch (err) {
      toast(err.message, true);
    }
  });

  const list = document.getElementById("items");
  const label = document.getElementById("list-label");

  list.addEventListener("click", async (e) => {
    const button = e.target.closest("button");
    if (!button) return;
    const card = button.closest(".item");
    if (!card || !card.dataset.item) return;
    const itemId = card.dataset.item;
    const role = button.dataset.role;
    try {
      if (role === "toggle-share") {
        const form = card.querySelector(".share-form");
        if (form) form.hidden = !form.hidden;
        return;
      }
      if (role === "share") {
        const form = card.querySelector(".share-form");
        const target = form.querySelector('[data-role="target"]').value;
        const note = form.querySelector('[data-role="note"]').value;
        const targetName = (state.projects.find((p) => p.id === target) || {}).name || "project";
        await api("/api/shares", { method: "POST", body: { item_id: itemId, to_project: target, note } });
        await refresh();
        toast(`Shared to ${targetName}`);
        await renderProject(project.id);
        return;
      }
      if (role === "toggle-edit") {
        const form = card.querySelector(".edit-form");
        if (form) form.hidden = !form.hidden;
        return;
      }
      if (role === "cancel-edit") {
        const form = card.querySelector(".edit-form");
        if (form) form.hidden = true;
        return;
      }
      if (role === "save-edit") {
        const form = card.querySelector(".edit-form");
        const payload = {
          title: form.querySelector('[data-field="title"]').value,
          body: form.querySelector('[data-field="body"]').value,
          kind: form.querySelector('[data-field="kind"]').value,
          status: form.querySelector('[data-field="status"]').value,
          tags: form.querySelector('[data-field="tags"]').value,
          source_url: form.querySelector('[data-field="source_url"]').value,
        };
        await api(`/api/items/${encodeURIComponent(itemId)}`, { method: "PATCH", body: payload });
        await refresh();
        toast("Item updated");
        await renderProject(project.id);
        return;
      }
      if (role === "delete-item") {
        if (!window.confirm("Delete this item from the project? This cannot be undone.")) return;
        await api(`/api/items/${encodeURIComponent(itemId)}`, { method: "DELETE" });
        await refresh();
        toast("Item deleted");
        await renderProject(project.id);
        return;
      }
      if (role === "toggle-details") {
        await loadItemDetails(card);
        return;
      }
      if (role === "unshare") {
        const toProject = button.dataset.to;
        await api(`/api/items/${encodeURIComponent(itemId)}/unshare`, {
          method: "POST",
          body: { to_project: toProject },
        });
        await refresh();
        toast(`Unshared from ${toProject}`);
        await renderProject(project.id);
        return;
      }
    } catch (err) {
      toast(err.message, true);
    }
  });

  async function loadItemDetails(card) {
    const box = card.querySelector('[data-role="details"]');
    if (!box) return;
    if (!box.hidden) {
      box.hidden = true;
      return;
    }
    const detail = await api(`/api/items/${encodeURIComponent(card.dataset.item)}`);
    const sources = detail.sources || [];
    const itemRelations = detail.relations || [];
    const shares = detail.shares || [];
    box.innerHTML = `
      <div class="detail-block"><strong>Sources</strong>
        ${
          sources.length
            ? `<ul>${sources
                .map(
                  (s) =>
                    `<li>${esc(s.source_app || "capture")} · ${esc((s.captured_at || "").slice(0, 10))}${
                      s.url
                        ? ` · <a class="link" href="${esc(s.url)}" target="_blank" rel="noopener noreferrer">${esc(
                            s.title || s.url
                          )}</a>`
                        : s.title
                        ? ` · ${esc(s.title)}`
                        : ""
                    }</li>`
                )
                .join("")}</ul>`
            : `<span class="muted">No linked sources recorded.</span>`
        }
      </div>
      <div class="detail-block"><strong>Relations</strong>
        ${
          itemRelations.length
            ? `<ul>${itemRelations
                .map((r) => {
                  const other = r.from_item_id === itemId ? r.to_title : r.from_title;
                  return `<li><span class="chip quiet">${esc(r.relation)}</span> ${esc(other || "")} <span class="muted">${Number(
                    r.confidence || 0
                  ).toFixed(2)}</span></li>`;
                })
                .join("")}</ul>`
            : `<span class="muted">No relations.</span>`
        }
      </div>
      <div class="detail-block"><strong>Shared to</strong>
        ${
          shares.length
            ? `<ul>${shares
                .map(
                  (s) =>
                    `<li>${esc(s.to_project)}${s.note ? ` — ${esc(s.note)}` : ""} <button class="ghost small danger" data-role="unshare" data-to="${esc(
                      s.to_project
                    )}" type="button">Unshare</button></li>`
                )
                .join("")}</ul>`
            : `<span class="muted">Not shared to other projects.</span>`
        }
      </div>`;
    box.hidden = false;
  }

  async function runSearch() {
    const q = document.getElementById("q").value.trim();
    if (!q) {
      await renderProject(project.id);
      return;
    }
    const params = new URLSearchParams({ project: project.id, q, limit: "12" });
    const kind = document.getElementById("filter-kind").value;
    const statusFilter = document.getElementById("filter-status").value;
    if (kind) params.set("kinds", kind);
    if (statusFilter) params.set("statuses", statusFilter);
    if (document.getElementById("filter-superseded").checked) params.set("include_superseded", "1");
    try {
      const results = await api(`/api/search?${params.toString()}`);
      label.textContent = results.length ? `${results.length} result(s) for "${q}"` : `No results for "${q}"`;
      list.innerHTML = results.length
        ? results.map(searchResultCard).join("")
        : `<div class="empty">Nothing in this project matches that.</div>`;
    } catch (err) {
      toast(err.message, true);
    }
  }
  document.getElementById("go").addEventListener("click", runSearch);
  document.getElementById("q").addEventListener("keydown", (e) => {
    if (e.key === "Enter") runSearch();
  });
}

function itemCard(item) {
  const origin = item.shared_in ? `<span class="chip quiet">shared from ${esc(item.project)}</span>` : "";
  const superseded = item.is_superseded || item.superseded_by ? `<span class="chip danger">superseded</span>` : "";
  const tags = item.tags && item.tags.length ? `<span class="tags">${esc(item.tags.join(", "))}</span>` : "";
  const conf =
    item.confidence != null && Number(item.confidence) < 0.999
      ? `<span class="muted">conf ${Number(item.confidence).toFixed(2)}</span>`
      : "";
  const originProject = item.origin_project_id || item.project_id;
  const shareTargets = state.projects.filter((p) => p.id !== originProject);
  const canShare = !item.shared_in && shareTargets.length > 0;
  const shareForm = canShare
    ? `<div class="share-form" hidden>
         <select data-role="target">${shareTargets
           .map((p) => `<option value="${esc(p.id)}">${esc(p.name)}</option>`)
           .join("")}</select>
         <input type="text" data-role="note" placeholder="Why share this? (optional)">
         <button class="small" data-role="share" type="button">Share</button>
       </div>`
    : "";
  const editForm = item.shared_in
    ? ""
    : `<div class="edit-form" hidden>
        <label class="field"><span>Title</span>
          <input type="text" data-field="title" value="${esc(item.title)}"></label>
        <label class="field"><span>Body</span>
          <textarea data-field="body">${esc(item.body)}</textarea></label>
        <div class="edit-grid">
          <label class="field"><span>Kind</span>
            <select data-field="kind">${KINDS.map(
              (k) => `<option value="${k}" ${k === item.kind ? "selected" : ""}>${k}</option>`
            ).join("")}</select></label>
          <label class="field"><span>Status</span>
            <select data-field="status">${STATUSES.map(
              (s) => `<option value="${s}" ${s === item.status ? "selected" : ""}>${esc(pretty(s))}</option>`
            ).join("")}</select></label>
        </div>
        <label class="field"><span>Tags</span>
          <input type="text" data-field="tags" value="${esc((item.tags || []).join(", "))}"></label>
        <label class="field"><span>Source URL</span>
          <input type="text" data-field="source_url" value="${esc(item.source_url || "")}"></label>
        <div class="actions">
          <button class="small" data-role="save-edit" type="button">Save changes</button>
          <button class="small ghost" data-role="cancel-edit" type="button">Cancel</button>
          <button class="small ghost danger" data-role="delete-item" type="button" style="margin-left:auto">Delete item</button>
        </div>
      </div>`;
  const actionButtons =
    (item.shared_in ? "" : `<button class="ghost small" data-role="toggle-edit" type="button">Edit</button>`) +
    `<button class="ghost small" data-role="toggle-details" type="button">Details</button>` +
    (canShare ? `<button class="ghost small" data-role="toggle-share" type="button">Share</button>` : "");
  return `
    <div class="item${item.is_superseded ? " archived" : ""}" data-item="${esc(item.id)}">
      <div class="item-head">
        <span class="item-title">${esc(item.title)}</span>
        <span class="chip">${esc(item.kind)}</span>
        ${statusChip(item.status)}
        ${item.shared_in ? origin : ""}
        ${superseded}
      </div>
      <p class="item-body">${esc(item.body)}</p>
      <div class="item-foot">
        <span>${esc((item.created_at || "").slice(0, 10))}</span>
        ${item.source_app ? `<span>${esc(item.source_app)}</span>` : ""}
        ${
          item.source_url && /^https?:\/\//i.test(item.source_url)
            ? `<a class="link" href="${esc(item.source_url)}" target="_blank" rel="noopener noreferrer">source</a>`
            : ""
        }
        ${tags}
        ${conf}
        <span class="item-actions">${actionButtons}</span>
      </div>
      ${shareForm}
      ${editForm}
      <div class="item-details" data-role="details" hidden></div>
    </div>`;
}

function searchResultCard(r) {
  return `
    <div class="item">
      <div class="item-head">
        <span class="item-title">${esc(r.title)}</span>
        <span class="chip">${esc(r.kind)}</span>
        ${statusChip(r.status)}
        <span class="chip quiet">${Number(r.score || 0).toFixed(2)}</span>
        ${r.shared ? `<span class="chip quiet">shared from ${esc(r.shared_from)}</span>` : ""}
      </div>
      <p class="item-body">${esc(r.body)}</p>
      <div class="item-foot">
        <span>${esc((r.created_at || "").slice(0, 10))}</span>
        ${r.tags && r.tags.length ? `<span class="tags">${esc(r.tags.join(", "))}</span>` : ""}
        ${
          r.source_url && /^https?:\/\//i.test(r.source_url)
            ? `<a class="link" href="${esc(r.source_url)}" target="_blank" rel="noopener noreferrer">source</a>`
            : ""
        }
      </div>
    </div>`;
}

function renderCapture(preselect = "") {
  setNav("capture");
  const selected = preselect || (state.projects[0] && state.projects[0].id) || "";
  view.innerHTML = `
    <h1>Capture</h1>
    <p class="lede">Save one decision, constraint, finding or note into a project. It becomes searchable there immediately.</p>
    <form class="stack" id="capture-form">
      <label class="field"><span>Project</span>
        <select name="project">${projectOptions(selected)}</select></label>
      <label class="field"><span>Kind</span>
        <select name="kind">
          ${KINDS.filter((k) => k !== "activity")
            .map((k) => `<option value="${k}">${k}</option>`)
            .join("")}
        </select></label>
      <label class="field"><span>Title</span>
        <input type="text" name="title" placeholder="Chose SQLite over Postgres for local storage" required></label>
      <label class="field"><span>Context</span>
        <textarea name="body" placeholder="What was decided, why, and what would make us revisit it." required></textarea></label>
      <label class="field"><span>Tags</span>
        <input type="text" name="tags" placeholder="storage, offline"></label>
      <div class="actions">
        <button type="submit">Save to project</button>
        <span class="footnote">Stored locally in SQLite; secrets are redacted before saving.</span>
      </div>
    </form>`;
  if (!state.projects.length) {
    view.querySelector("button").disabled = true;
    toast("Create a project first", true);
  }

  document.getElementById("capture-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const form = new FormData(e.target);
    try {
      const item = await api(`/api/projects/${encodeURIComponent(form.get("project"))}/items`, {
        method: "POST",
        body: {
          title: form.get("title"),
          body: form.get("body"),
          kind: form.get("kind"),
          tags: form.get("tags"),
        },
      });
      const projectName =
        item.project ||
        ((state.projects.find((p) => p.id === form.get("project")) || {}).name ?? "project");
      e.target.reset();
      await refresh();
      toast(`Saved to ${projectName}`);
    } catch (err) {
      toast(err.message, true);
    }
  });
}

function eventDetailHtml(detail, allowKeep = false) {
  const ev = detail.event || {};
  const meta = ev.metadata || {};
  const items = detail.items || [];
  const metaText = JSON.stringify(meta, null, 2);
  return `
    <div class="detail-block"><strong>Raw capture</strong>
      <pre class="raw">${esc(ev.content || "(no content)")}</pre>
    </div>
    ${
      meta && Object.keys(meta).length
        ? `<details class="excerpt-details"><summary>Metadata</summary><pre class="raw">${esc(metaText)}</pre></details>`
        : ""
    }
    <div class="detail-block"><strong>Derived memory (${items.length})</strong>
      ${
        items.length
          ? `<ul>${items
              .map(
                (i) =>
                  `<li>${statusChip(i.status)} <span class="chip">${esc(i.kind)}</span> ${esc(i.title)}</li>`
              )
              .join("")}</ul>`
          : `<span class="muted">No curated items were derived from this capture.</span>`
      }
    </div>
    ${
      allowKeep
        ? `<div class="actions" style="margin-top:8px">
             <button class="ghost small" data-role="delete-event-keep" type="button">Delete raw capture only (keep derived items)</button>
           </div>`
        : ""
    }`;
}

async function toggleEventDetails(card, allowKeep) {
  const box = card.querySelector(".event-details");
  if (!box) return;
  if (!box.hidden) {
    box.hidden = true;
    return;
  }
  const detail = await api(`/api/events/${encodeURIComponent(card.dataset.event)}`);
  box.innerHTML = eventDetailHtml(detail, allowKeep);
  box.hidden = false;
}

function renderInbox() {
  setNav("inbox");
  const inbox = state.inbox || [];
  const hasProjects = state.projects.length > 0;
  const cards = inbox
    .map((e) => {
      const meta = e.metadata || {};
      const suggested = meta.suggested_project;
      const match = suggested
        ? state.projects.find((p) => p.name.toLowerCase() === String(suggested).toLowerCase())
        : null;
      const selectedId = match ? match.id : (state.projects[0] && state.projects[0].id) || "";
      const scores = meta.classification_scores || {};
      const scoreText = Object.entries(scores)
        .map(([name, value]) => `${name} ${Number(value).toFixed(2)}`)
        .join(" · ");
      return `
        <div class="item" data-event="${esc(e.id)}">
          <div class="item-head">
            <span class="item-title">${esc(e.title || "(untitled capture)")}</span>
            ${statusChip(e.status)}
            <span class="chip quiet">${esc(sourceLabel(e))}</span>
            ${suggested ? `<span class="chip quiet">suggested: ${esc(suggested)}</span>` : ""}
          </div>
          <p class="item-body">${esc(e.content || "")}</p>
          <div class="event-meta">
            <span>${esc((e.captured_at || "").slice(0, 19).replace("T", " "))}</span>
            ${e.url ? `<a class="link" href="${esc(e.url)}" target="_blank" rel="noopener noreferrer">${esc(e.url)}</a>` : ""}
          </div>
          <p class="event-reason">${esc(e.classification_reason || "Needs a human decision.")}</p>
          ${scoreText ? `<p class="muted small">Scores: ${esc(scoreText)}</p>` : ""}
          <div class="inbox-controls">
            <select data-role="project" ${hasProjects ? "" : "disabled"}>${projectOptions(selectedId)}</select>
            <button class="small" data-role="assign" type="button" ${hasProjects ? "" : "disabled"}>Assign to project</button>
            <button class="small ghost" data-role="dismiss" type="button">Dismiss</button>
            <button class="small ghost danger" data-role="delete-event" type="button">Delete capture</button>
            <button class="small ghost" data-role="toggle-details" type="button">Raw capture</button>
          </div>
          <div class="event-details" hidden></div>
        </div>`;
    })
    .join("");

  view.innerHTML = `
    <h1>Inbox</h1>
    <p class="lede">Low-confidence captures wait here instead of being guessed into a project. Assigning teaches the classifier; dismissing hides the capture.</p>
    <div id="inbox-list" class="timeline">
      ${
        inbox.length
          ? cards
          : `<div class="empty">Inbox is clear. Captures that cannot be confidently matched to a project will appear here.</div>`
      }
    </div>
    <p class="footnote"><a class="link" href="#/settings">Privacy/Settings</a> controls pause, per-source switches and excluded domains.</p>`;

  const list = document.getElementById("inbox-list");
  list.addEventListener("click", async (e) => {
    const button = e.target.closest("button");
    if (!button) return;
    const card = button.closest(".item");
    if (!card || !card.dataset.event) return;
    const eventId = card.dataset.event;
    const role = button.dataset.role;
    try {
      if (role === "assign") {
        const projectId = card.querySelector('[data-role="project"]').value;
        if (!projectId) {
          toast("Create a project first", true);
          return;
        }
        const projectName = (state.projects.find((p) => p.id === projectId) || {}).name || "project";
        const result = await api(`/api/inbox/${encodeURIComponent(eventId)}/classify`, {
          method: "POST",
          body: { project: projectId },
        });
        await refresh();
        const count = (result.items || []).length;
        toast(`Assigned to ${projectName}${count ? ` · ${count} item(s)` : ""}`);
        renderInbox();
        return;
      }
      if (role === "dismiss") {
        await api(`/api/inbox/${encodeURIComponent(eventId)}/classify`, {
          method: "POST",
          body: { dismiss: true },
        });
        await refresh();
        toast("Dismissed from inbox");
        renderInbox();
        return;
      }
      if (role === "delete-event") {
        if (!window.confirm("Delete this capture? Derived items (if any) are deleted too.")) return;
        await api(`/api/events/${encodeURIComponent(eventId)}?delete_items=1`, { method: "DELETE" });
        await refresh();
        toast("Capture deleted");
        renderInbox();
        return;
      }
      if (role === "toggle-details") {
        await toggleEventDetails(card, false);
        return;
      }
    } catch (err) {
      toast(err.message, true);
    }
  });
}

function renderActivity() {
  setNav("activity");
  view.innerHTML = `
    <h1>Activity</h1>
    <p class="lede">Every raw capture event is kept here with its classification status, even after it becomes curated memory.</p>
    <div class="filters">
      <label>Status
        <select id="act-status">
          <option value="all">All statuses</option>
          <option value="processed">processed</option>
          <option value="needs_review">needs review</option>
          <option value="pending">pending</option>
          <option value="filtered">filtered</option>
          <option value="duplicate">duplicate</option>
          <option value="failed">failed</option>
        </select>
      </label>
      <label>Project
        <select id="act-project">
          <option value="">All projects</option>
          ${state.projects.map((p) => `<option value="${esc(p.id)}">${esc(p.name)}</option>`).join("")}
        </select>
      </label>
      <button class="ghost small" id="act-refresh" type="button">Refresh</button>
      <button class="ghost small" id="act-process" type="button">Process pending</button>
    </div>
    <p class="muted small" id="activity-count"></p>
    <div class="timeline" id="activity-list"></div>`;

  const list = document.getElementById("activity-list");
  const countEl = document.getElementById("activity-count");

  async function loadEvents() {
    const status = document.getElementById("act-status").value;
    const project = document.getElementById("act-project").value;
    const params = new URLSearchParams({ limit: "100" });
    if (status && status !== "all") params.set("status", status);
    if (project) params.set("project", project);
    try {
      const events = await api(`/api/events?${params.toString()}`);
      countEl.textContent = `${events.length} capture event(s) shown`;
      if (!events.length) {
        list.innerHTML = `<div class="empty">No capture events match these filters yet.</div>`;
        return;
      }
      list.innerHTML = events
        .map((e) => {
          const proj = e.project_id ? state.projects.find((p) => p.id === e.project_id) : null;
          return `
            <div class="item event-item" data-event="${esc(e.id)}">
              <div class="item-head">
                <span class="item-title">${esc(e.title || "(untitled capture)")}</span>
                ${statusChip(e.status)}
                <span class="chip quiet">${esc(e.source_kind || e.source || "capture")}</span>
                ${proj ? `<span class="chip quiet">${esc(proj.name)}</span>` : ""}
                ${
                  e.project_id && !proj
                    ? `<span class="chip quiet">project ${esc(e.project_id)}</span>`
                    : ""
                }
              </div>
              <p class="item-body">${esc(e.content_excerpt || e.excerpt || "")}</p>
              <div class="event-meta">
                <span>captured ${esc((e.captured_at || "").slice(0, 19).replace("T", " "))}</span>
                ${e.relevance ? `<span>relevance ${Number(e.relevance).toFixed(2)}</span>` : ""}
                ${e.confidence ? `<span>confidence ${Number(e.confidence).toFixed(2)}</span>` : ""}
                ${e.item_ids && e.item_ids.length ? `<span>${e.item_ids.length} item(s)</span>` : ""}
                ${
                  e.url
                    ? `<a class="link" href="${esc(e.url)}" target="_blank" rel="noopener noreferrer">${esc(e.url)}</a>`
                    : ""
                }
              </div>
              ${e.classification_reason ? `<p class="event-reason">${esc(e.classification_reason)}</p>` : ""}
              ${e.error ? `<p class="event-reason">${esc(e.error)}</p>` : ""}
              <div class="inbox-controls">
                <button class="small ghost" data-role="toggle-details" type="button">Details</button>
                <button class="small ghost" data-role="reprocess" type="button" ${e.status === "pending" ? "disabled" : ""}>Reprocess</button>
                <button class="small ghost danger" data-role="delete-event" type="button">Delete capture</button>
              </div>
              <div class="event-details" hidden></div>
            </div>`;
        })
        .join("");
    } catch (err) {
      toast(err.message, true);
    }
  }

  list.addEventListener("click", async (e) => {
    const button = e.target.closest("button");
    if (!button) return;
    const card = button.closest(".item");
    if (!card || !card.dataset.event) return;
    const eventId = card.dataset.event;
    const role = button.dataset.role;
    try {
      if (role === "toggle-details") {
        await toggleEventDetails(card, true);
        return;
      }
      if (role === "reprocess") {
        const result = await api(`/api/events/${encodeURIComponent(eventId)}/reprocess`, { method: "POST" });
        const status = (result.event && result.event.status) || "processed";
        await refresh();
        toast(`Reprocessed: ${pretty(status)}`);
        await loadEvents();
        return;
      }
      if (role === "delete-event") {
        if (!window.confirm("Delete this capture and any memory items derived from it?")) return;
        await api(`/api/events/${encodeURIComponent(eventId)}?delete_items=1`, { method: "DELETE" });
        await refresh();
        toast("Capture deleted");
        await loadEvents();
        return;
      }
      if (role === "delete-event-keep") {
        if (!window.confirm("Delete this raw capture but keep the memory items derived from it?")) return;
        await api(`/api/events/${encodeURIComponent(eventId)}?delete_items=0`, { method: "DELETE" });
        await refresh();
        toast("Raw capture deleted; derived items kept");
        await loadEvents();
        return;
      }
    } catch (err) {
      toast(err.message, true);
    }
  });

  document.getElementById("act-status").addEventListener("change", loadEvents);
  document.getElementById("act-project").addEventListener("change", loadEvents);
  document.getElementById("act-refresh").addEventListener("click", loadEvents);
  document.getElementById("act-process").addEventListener("click", async () => {
    try {
      const result = await api("/api/process", { method: "POST", body: { limit: 25 } });
      await refresh();
      toast(`Processed ${(result.processed || []).length} pending capture(s)`);
      await loadEvents();
    } catch (err) {
      toast(err.message, true);
    }
  });

  loadEvents();
}

function renderShared() {
  setNav("shared");
  const shares = state.shares || [];
  const rows = shares.length
    ? shares
        .map(
          (s) => `
      <tr>
        <td>${esc(s.title)}</td>
        <td class="route">${esc(s.from_project)}<span class="arrow">→</span>${esc(s.to_project)}</td>
        <td>${esc(s.note || "")}</td>
        <td>${esc((s.created_at || "").slice(0, 10))}</td>
        <td><button class="ghost small danger" data-role="unshare" data-item="${esc(s.item_id)}" data-to="${esc(
            s.to_project
          )}" type="button">Remove</button></td>
      </tr>`
        )
        .join("")
    : `<tr><td colspan="5" class="empty">Nothing shared between projects yet.</td></tr>`;
  view.innerHTML = `
    <h1>Shared</h1>
    <p class="lede">Every crossing between projects, in one place. Sharing is explicit and one item at a time.</p>
    <table>
      <thead><tr><th>Item</th><th>Route</th><th>Note</th><th>When</th><th></th></tr></thead>
      <tbody id="shared-body">${rows}</tbody>
    </table>`;
  document.getElementById("shared-body").addEventListener("click", async (e) => {
    const button = e.target.closest("button");
    if (!button || button.dataset.role !== "unshare") return;
    try {
      await api(`/api/items/${encodeURIComponent(button.dataset.item)}/unshare`, {
        method: "POST",
        body: { to_project: button.dataset.to },
      });
      await refresh();
      toast(`Unshared from ${button.dataset.to}`);
      renderShared();
    } catch (err) {
      toast(err.message, true);
    }
  });
}

async function renderSettings() {
  setNav("settings");
  const settings = await api("/api/settings");
  const token = getToken();
  const tokenSourceText =
    {
      env: "environment variable CONTEXTBRIDGE_API_TOKEN",
      stored: "stored (hashed in the database)",
      none: "no token configured",
    }[settings.token_source] || settings.token_source || "unknown";
  const sources = settings.sources || {};
  const projectChoices = state.projects
    .map((p) => `<option value="${esc(p.id)}">${esc(p.name)}</option>`)
    .join("");

  view.innerHTML = `
    <h1>Privacy & Settings</h1>
    <p class="lede">You decide what gets captured and where it goes. Automatic captures can be paused or limited to the sources you trust; secrets are redacted before anything is stored.</p>
    <div class="settings-grid">
      <div class="panel">
        <h2>Capture & privacy</h2>
        <form class="stack" id="settings-form">
          <label class="check"><input type="checkbox" id="set-paused" ${
            settings.capture_paused ? "checked" : ""
          }><span><strong>Pause capture</strong> — reject automatic captures from the extension and imports. Manual saves still work.</span></label>
          <fieldset class="fieldset">
            <legend>Allowed live sources</legend>
            ${SOURCES.map(
              (s) =>
                `<label class="check"><input type="checkbox" class="set-source" data-source="${s}" ${
                  sources[s] !== false ? "checked" : ""
                }><span>${esc(pretty(s))}</span></label>`
            ).join("")}
          </fieldset>
          <label class="field"><span>Excluded domains (one per line)</span>
            <textarea class="small-area" id="set-domains" placeholder="bank.example.com&#10;mail.example.com">${esc(
              (settings.excluded_domains || []).join("\n")
            )}</textarea></label>
          <label class="check"><input type="checkbox" id="set-redact" ${
            settings.redact_secrets !== false ? "checked" : ""
          }><span>Redact secrets (API keys, passwords, tokens) before storing</span></label>
          <div class="edit-grid">
            <label class="field"><span>Auto-assign threshold (0–1)</span>
              <input type="number" id="set-auto-threshold" min="0" max="1" step="0.01" value="${esc(
                settings.auto_assign_threshold
              )}"></label>
            <label class="field"><span>Auto-assign margin (0–1)</span>
              <input type="number" id="set-auto-margin" min="0" max="1" step="0.01" value="${esc(
                settings.auto_assign_margin
              )}"></label>
            <label class="field"><span>Relevance threshold (0–1)</span>
              <input type="number" id="set-relevance" min="0" max="1" step="0.01" value="${esc(
                settings.relevance_threshold
              )}"></label>
          </div>
          <div class="actions"><button type="submit">Save settings</button></div>
        </form>
      </div>

      <div class="panel">
        <h2>API token</h2>
        <p class="muted">Status: <strong>${esc(tokenSourceText)}</strong>. ${
          settings.api_token_set
            ? "API requests must present this token."
            : "The API currently accepts local requests without a token. Set one before hosting it anywhere reachable."
        }</p>
        <div class="token-row">
          <button class="small" id="rotate-token" type="button" ${
            settings.token_source === "env" ? "disabled" : ""
          }>Generate / rotate token</button>
          <button class="small ghost danger" id="clear-token" type="button" ${
            settings.token_source === "stored" ? "" : "disabled"
          }>Clear stored token</button>
        </div>
        <div class="token-box" id="token-box" ${lastRotatedToken ? "" : "hidden"}>${
          lastRotatedToken
            ? `New token (copy it now; it is shown once):<br><code>${esc(lastRotatedToken)}</code>`
            : ""
        }</div>
        <p class="muted small" style="margin-top:10px">This browser: ${
          token ? "a token is saved in local storage" : "no token saved"
        }.</p>
        <div class="token-row">
          <input type="password" id="browser-token" placeholder="Paste dashboard API token" autocomplete="off">
          <button class="small ghost" id="save-browser-token" type="button">Use in this browser</button>
          <button class="small ghost" id="forget-browser-token" type="button">Forget token</button>
        </div>
      </div>

      <div class="panel">
        <h2>Import AI chats</h2>
        <p class="muted">Load a ChatGPT or Claude data export (JSON). Conversations become captures, classified into projects or the inbox, just like the browser extension.</p>
        <div class="import-row">
          <input type="file" id="import-file" accept=".json,application/json">
          <select id="import-source" style="width:auto">
            <option value="chatgpt">ChatGPT export</option>
            <option value="claude">Claude export</option>
          </select>
          <label class="check"><input type="checkbox" id="import-process" checked><span>Process immediately</span></label>
          <button class="small" id="do-import" type="button">Import</button>
        </div>
        <pre class="raw" id="import-result" hidden></pre>
      </div>

      <div class="panel">
        <h2>Export & delete</h2>
        <p class="muted">Export a JSON copy of your memory and raw captures (API token hashes are never included).</p>
        <div class="actions" style="margin-bottom:12px">
          <button class="small ghost" id="export-all" type="button">Export everything</button>
          <select id="export-project" style="width:auto;min-width:180px">
            <option value="">Choose a project to export…</option>
            ${projectChoices}
          </select>
          <button class="small ghost" id="export-project-btn" type="button">Export project</button>
        </div>
        <hr class="rule" style="margin:14px 0">
        <label class="field"><span>Delete a project and everything in it</span>
          <div class="actions">
            <select id="delete-project" style="width:auto;min-width:180px">
              <option value="">Choose a project…</option>
              ${projectChoices}
            </select>
            <button class="small ghost danger" id="delete-project-btn" type="button">Delete project</button>
          </div>
        </label>
      </div>

      <div class="panel">
        <h2>How capture stays private</h2>
        <ul class="small" style="margin:0;padding-left:18px">
          <li>Password, payment and other sensitive form fields are never read by the extension.</li>
          <li>Excluded domains, paused capture and per-source switches are enforced again on the server.</li>
          <li>Raw capture history is kept separately from curated memory so nothing is silently rewritten.</li>
          <li>Data crosses between projects only when you explicitly share an item.</li>
        </ul>
      </div>
    </div>`;

  async function downloadExport(projectId) {
    const query = projectId ? `?project=${encodeURIComponent(projectId)}` : "";
    const data = await api(`/api/export${query}`);
    const blob = new Blob([JSON.stringify(data, null, 2)], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    const scope = data.scope && data.scope.project && data.scope.project !== "all" ? data.scope.project : "all";
    link.href = url;
    link.download = `contextbridge-export-${String(scope).replace(/[^a-z0-9_-]+/gi, "-")}.json`;
    document.body.appendChild(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
    toast(`Exported ${scope}`);
  }

  document.getElementById("settings-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const body = {
      capture_paused: document.getElementById("set-paused").checked,
      sources: Object.fromEntries(
        SOURCES.map((s) => [
          s,
          document.querySelector(`.set-source[data-source="${s}"]`).checked,
        ])
      ),
      excluded_domains: document
        .getElementById("set-domains")
        .value.split(/[\n,]+/)
        .map((s) => s.trim())
        .filter(Boolean),
      redact_secrets: document.getElementById("set-redact").checked,
      auto_assign_threshold: Number(document.getElementById("set-auto-threshold").value),
      auto_assign_margin: Number(document.getElementById("set-auto-margin").value),
      relevance_threshold: Number(document.getElementById("set-relevance").value),
    };
    try {
      await api("/api/settings", { method: "PATCH", body });
      await refresh();
      toast("Settings saved");
      await renderSettings();
    } catch (err) {
      toast(err.message, true);
    }
  });

  document.getElementById("rotate-token").addEventListener("click", async () => {
    try {
      const result = await api("/api/settings/token/rotate", { method: "POST" });
      lastRotatedToken = result.token || "";
      if (lastRotatedToken) setToken(lastRotatedToken);
      await refresh();
      await renderSettings();
      toast("Token rotated and saved in this browser");
    } catch (err) {
      toast(err.message, true);
    }
  });

  document.getElementById("clear-token").addEventListener("click", async () => {
    try {
      const wasStored = settings.token_source === "stored";
      await api("/api/settings/token", { method: "DELETE" });
      lastRotatedToken = "";
      if (wasStored) setToken("");
      await refresh();
      await renderSettings();
      toast("Stored token cleared");
    } catch (err) {
      toast(err.message, true);
    }
  });

  document.getElementById("save-browser-token").addEventListener("click", async () => {
    const value = document.getElementById("browser-token").value.trim();
    if (!value) {
      toast("Paste a token first", true);
      return;
    }
    setToken(value);
    lastRotatedToken = "";
    try {
      await refresh();
      await renderSettings();
      toast("Token saved in this browser");
    } catch (err) {
      setToken("");
      toast(err.status === 401 ? "Token rejected" : err.message, true);
    }
  });

  document.getElementById("forget-browser-token").addEventListener("click", async () => {
    setToken("");
    lastRotatedToken = "";
    toast("Forgot token in this browser");
    await route();
  });

  document.getElementById("do-import").addEventListener("click", async () => {
    const input = document.getElementById("import-file");
    const file = input.files && input.files[0];
    if (!file) {
      toast("Choose an export file first", true);
      return;
    }
    const source = document.getElementById("import-source").value;
    const process = document.getElementById("import-process").checked;
    try {
      const text = await file.text();
      const summary = await api(`/api/import/${source}`, {
        method: "POST",
        body: { content: text, process },
      });
      const resultEl = document.getElementById("import-result");
      resultEl.hidden = false;
      resultEl.textContent =
        `Imported ${summary.imported} of ${summary.considered ?? summary.total} conversation(s) · processed ${summary.processed} · inbox ${summary.inbox} · duplicates ${summary.duplicates} · items ${summary.items}` +
        (summary.errors && summary.errors.length ? `\n${summary.errors.join("\n")}` : "");
      await refresh();
      toast(`Imported ${summary.imported} conversation(s)`);
    } catch (err) {
      toast(err.message, true);
    }
  });

  document.getElementById("export-all").addEventListener("click", async () => {
    try {
      await downloadExport("");
    } catch (err) {
      toast(err.message, true);
    }
  });

  document.getElementById("export-project-btn").addEventListener("click", async () => {
    const projectId = document.getElementById("export-project").value;
    if (!projectId) {
      toast("Choose a project to export", true);
      return;
    }
    try {
      await downloadExport(projectId);
    } catch (err) {
      toast(err.message, true);
    }
  });

  document.getElementById("delete-project-btn").addEventListener("click", async () => {
    const projectId = document.getElementById("delete-project").value;
    if (!projectId) {
      toast("Choose a project to delete", true);
      return;
    }
    const project = state.projects.find((p) => p.id === projectId);
    const name = project ? project.name : projectId;
    if (!window.confirm(`Delete project ${name} and all of its items and captures? This cannot be undone.`)) return;
    try {
      await api(`/api/projects/${encodeURIComponent(projectId)}`, { method: "DELETE" });
      await refresh();
      toast(`Deleted project ${name}`);
      location.hash = "#/projects";
    } catch (err) {
      toast(err.message, true);
    }
  });
}

function renderUnlock(message) {
  setNav("");
  const detail =
    message === "unauthorized" ? "That token was not accepted. Check it and try again." : message || "";
  view.innerHTML = `
    <h1>Unlock dashboard</h1>
    <p class="lede">This ContextBridge API is protected with a token. Enter it to continue; it is stored only in this browser's local storage.</p>
    ${detail ? `<div class="notice warn">${esc(detail)}</div>` : ""}
    <form class="stack" id="unlock-form">
      <label class="field"><span>API token</span>
        <input type="password" id="unlock-token" name="token" autocomplete="off" required></label>
      <div class="actions"><button type="submit">Unlock</button></div>
    </form>`;
  document.getElementById("unlock-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const value = document.getElementById("unlock-token").value.trim();
    if (!value) return;
    setToken(value);
    await route();
  });
}

/* ------------------------------------------------------------------- router */

async function route() {
  const hash = location.hash.replace(/^#\/?/, "");
  const [screen, arg] = hash.split("/");
  try {
    await refresh();
    if (!screen || screen === "projects") return renderProjects();
    if (screen === "capture") return renderCapture(arg);
    if (screen === "p") return await renderProject(arg);
    if (screen === "inbox") return renderInbox();
    if (screen === "activity") return renderActivity();
    if (screen === "shared") return renderShared();
    if (screen === "settings") return await renderSettings();
    renderProjects();
  } catch (err) {
    if (err.status === 401) return renderUnlock(err.message);
    view.innerHTML = `<h1>Something broke</h1><p class="lede">${esc(err.message)}</p>`;
  }
}

window.addEventListener("hashchange", route);
route();
