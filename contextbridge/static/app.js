const view = document.getElementById("view");
const toastEl = document.getElementById("toast");
let state = { projects: [], shares: [], stats: {}, recent: [] };

const esc = (s) =>
  String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

async function api(path, opts = {}) {
  const res = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...opts,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || `request failed (${res.status})`);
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
  document.getElementById("status").textContent =
    `${state.stats.projects} projects · ${state.stats.items} items · local`;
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

/* ------------------------------------------------------------------ screens */

function renderProjects() {
  setNav("projects");
  const rows = state.projects.length
    ? state.projects
        .map(
          (p) => `
      <div class="row">
        <a class="row-name" href="#/p/${esc(p.id)}">${esc(p.name)}</a>
        <span class="row-desc">${esc(p.description || "")}</span>
        <span class="meta">${p.item_count} items${p.shared_in ? ` · ${p.shared_in} shared in` : ""}</span>
      </div>`
        )
        .join("")
    : `<div class="empty">No projects yet. Create the first one below.</div>`;

  view.innerHTML = `
    <h1>Projects</h1>
    <p class="lede">Each project keeps its own memory. Nothing crosses between projects unless you share it.</p>
    <div class="rows">${rows}</div>
    <h2>New project</h2>
    <form class="stack" id="new-project">
      <label class="field"><span>Name</span>
        <input type="text" name="name" placeholder="ContextBridge" required></label>
      <label class="field"><span>Description</span>
        <input type="text" name="description" placeholder="What this project is, in one line"></label>
      <div class="actions"><button type="submit">Create project</button></div>
    </form>`;

  document.getElementById("new-project").addEventListener("submit", async (e) => {
    e.preventDefault();
    const form = new FormData(e.target);
    try {
      const project = await api("/api/projects", {
        method: "POST",
        body: JSON.stringify({ name: form.get("name"), description: form.get("description") }),
      });
      await refresh();
      toast(`Created ${project.name}`);
      location.hash = `#/p/${project.id}`;
    } catch (err) {
      toast(err.message, true);
    }
  });
}

async function renderLayersPanel() {
  const host = document.getElementById("layers-panel");
  if (!host) return;
  let data;
  try {
    data = await api("/api/layers");
  } catch (err) {
    host.innerHTML = `<p class="footnote">Capture layers unavailable: ${esc(err.message)}</p>`;
    return;
  }
  const names = Object.keys(data.specs);
  const rows = names
    .map((name) => {
      const spec = data.specs[name];
      const on = data.layers[name];
      return `<tr>
        <td><strong>${esc(spec.label)}</strong></td>
        <td>${esc(spec.what)}<br><span class="footnote">${esc(spec.never)}</span></td>
        <td><label class="toggle"><input type="checkbox" data-layer="${esc(name)}" ${on ? "checked" : ""}> ${on ? "on" : "off"}</label></td>
      </tr>`;
    })
    .join("");
  const active = data.active_project ? esc(data.active_project.name) : "not set yet";
  host.innerHTML = `
    <table>
      <thead><tr><th>Layer</th><th>What it saves</th><th>State</th></tr></thead>
      <tbody>${rows}</tbody>
    </table>
    <p class="footnote">Captures save into <strong>${active}</strong>. Change it here or with <code>contextbridge use-project "Name"</code>.</p>`;
  host.querySelectorAll("input[data-layer]").forEach((box) => {
    box.addEventListener("change", async () => {
      try {
        await api("/api/layers", {
          method: "POST",
          body: JSON.stringify({ name: box.dataset.layer, enabled: box.checked }),
        });
        toast(`${box.dataset.layer} ${box.checked ? "on" : "off"}`);
        renderLayersPanel();
      } catch (err) {
        toast(err.message, true);
        box.checked = !box.checked;
      }
    });
  });
}

function renderCapture(preselect = "") {
  setNav("capture");
  const selected = preselect || (state.projects[0] && state.projects[0].id) || "";
  view.innerHTML = `
    <h1>Capture</h1>
    <p class="lede">Save one decision, constraint or finding into a project. It becomes searchable there immediately.</p>
    <form class="stack" id="capture-form">
      <label class="field"><span>Project</span>
        <select name="project">${projectOptions(selected)}</select></label>
      <label class="field"><span>Kind</span>
        <select name="kind">
          <option value="decision">decision</option>
          <option value="constraint">constraint</option>
          <option value="finding">finding</option>
          <option value="note">note</option>
        </select></label>
      <label class="field"><span>Title</span>
        <input type="text" name="title" placeholder="Chose SQLite over Postgres for local storage" required></label>
      <label class="field"><span>Context</span>
        <textarea name="body" placeholder="What was decided, why, and what would make us revisit it." required></textarea></label>
      <label class="field"><span>Tags</span>
        <input type="text" name="tags" placeholder="storage, offline"></label>
      <div class="actions">
        <button type="submit">Save to project</button>
        <span class="footnote">Embedded locally, stored in SQLite.</span>
      </div>
    </form>
    <section class="layers">
      <h2>What is captured</h2>
      <p class="lede">Four layers, each switched on its own. The timeline is the only one on out of the box.</p>
      <div id="layers-panel"><p class="footnote">Loading layers…</p></div>
    </section>
`;
  if (!state.projects.length) {
    view.querySelector("button").disabled = true;
    toast("Create a project first", true);
  }
  renderLayersPanel();

  document.getElementById("capture-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const form = new FormData(e.target);
    try {
      const item = await api(`/api/projects/${form.get("project")}/items`, {
        method: "POST",
        body: JSON.stringify({
          title: form.get("title"),
          body: form.get("body"),
          kind: form.get("kind"),
          tags: form.get("tags"),
        }),
      });
      e.target.reset();
      await refresh();
      toast(`Saved to ${item.project}`);
    } catch (err) {
      toast(err.message, true);
    }
  });
}

function itemHtml(item) {
  const origin = item.shared_in
    ? `<span class="chip quiet">shared from ${esc(item.project)}</span>`
    : "";
  const tags = item.tags && item.tags.length ? `<span class="tags">${esc(item.tags.join(", "))}</span>` : "";
  const shareTargets = state.projects.filter((p) => p.id !== item.origin_project_id);
  const shareForm = shareTargets.length
    ? `<div class="share-form" hidden>
         <select data-role="target">${shareTargets
           .map((p) => `<option value="${esc(p.id)}">${esc(p.name)}</option>`)
           .join("")}</select>
         <input type="text" data-role="note" placeholder="Why share this? (optional)">
         <button class="small" data-role="share">Share</button>
       </div>`
    : "";
  return `
    <div class="item" data-item="${esc(item.id)}">
      <div class="item-head">
        <span class="item-title">${esc(item.title)}</span>
        <span class="chip">${esc(item.kind)}</span>
        ${origin}
      </div>
      <p class="item-body">${esc(item.body)}</p>
      <div class="item-foot">
        <span>${esc(item.created_at.slice(0, 10))}</span>
        ${tags}
        <button class="ghost small" data-role="toggle-share" style="margin-left:auto">Share</button>
      </div>
      ${shareForm}
    </div>`;
}

async function renderProject(id) {
  setNav("projects");
  const project = projectById(id);
  if (!project) {
    view.innerHTML = `<h1>Not found</h1><p class="lede">No project with that id.</p>`;
    return;
  }
  const items = await api(`/api/projects/${project.id}`);
  view.innerHTML = `
    <h1>${esc(project.name)}</h1>
    <p class="lede">${esc(project.description || "No description.")}</p>
    <div class="searchbar">
      <input type="text" id="q" placeholder="Ask this project's memory">
      <button id="go" class="ghost">Search</button>
    </div>
    <h2 id="list-label">Stored in this project (${items.length})</h2>
    <div id="items">
      ${items.length ? items.map(itemHtml).join("") : `<div class="empty">Nothing stored yet. <a href="#/capture/${esc(project.id)}" style="color:var(--accent)">Capture the first item.</a></div>`}
    </div>
    <p class="footnote">Search only sees items in this project, plus items other projects have shared in.</p>`;

  const list = document.getElementById("items");
  const label = document.getElementById("list-label");

  list.addEventListener("click", async (e) => {
    const button = e.target.closest("button");
    if (!button) return;
    const card = button.closest(".item");
    const form = card.querySelector(".share-form");
    if (button.dataset.role === "toggle-share") {
      form.hidden = !form.hidden;
      return;
    }
    if (button.dataset.role === "share") {
      try {
        const target = form.querySelector('[data-role="target"]').value;
        const note = form.querySelector('[data-role="note"]').value;
        await api("/api/shares", {
          method: "POST",
          body: JSON.stringify({ item_id: card.dataset.item, to_project: target, note }),
        });
        await refresh();
        toast("Shared");
        renderProject(project.id);
      } catch (err) {
        toast(err.message, true);
      }
    }
  });

  async function runSearch() {
    const q = document.getElementById("q").value.trim();
    if (!q) {
      renderProject(project.id);
      return;
    }
    try {
      const results = await api(`/api/search?project=${encodeURIComponent(project.id)}&q=${encodeURIComponent(q)}`);
      label.textContent = results.length ? `${results.length} result(s) for "${q}"` : `No results for "${q}"`;
      list.innerHTML = results.length
        ? results
            .map(
              (r) => `
        <div class="item">
          <div class="item-head">
            <span class="item-title">${esc(r.title)}</span>
            <span class="chip">${esc(r.kind)}</span>
            <span class="chip quiet">${r.score.toFixed(2)}</span>
            ${r.shared ? `<span class="chip quiet">shared from ${esc(r.shared_from)}</span>` : ""}
          </div>
          <p class="item-body">${esc(r.body)}</p>
          <div class="item-foot"><span>${esc(r.created_at.slice(0, 10))}</span>
            ${r.tags.length ? `<span class="tags">${esc(r.tags.join(", "))}</span>` : ""}</div>
        </div>`
            )
            .join("")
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

function renderShared() {
  setNav("shared");
  const rows = state.shares.length
    ? state.shares
        .map(
          (s) => `
      <tr>
        <td>${esc(s.title)}</td>
        <td class="route">${esc(s.from_project)}<span class="arrow">→</span>${esc(s.to_project)}</td>
        <td>${esc(s.note || "")}</td>
        <td>${esc(s.created_at.slice(0, 10))}</td>
        <td><button class="ghost small" data-item="${esc(s.item_id)}" data-target="${esc(s.to_project)}">Revoke</button></td>
      </tr>`
        )
        .join("")
    : `<tr><td colspan="4" class="empty">Nothing shared between projects yet.</td></tr>`;
  view.innerHTML = `
    <h1>Shared</h1>
    <p class="lede">Every crossing between projects, in one place. Sharing is explicit and one item at a time.</p>
    <table>
      <thead><tr><th>Item</th><th>Route</th><th>Note</th><th>When</th><th></th></tr></thead>
      <tbody>${rows}</tbody>
    </table>`;
  view.querySelector("tbody").addEventListener("click", async (event) => {
    const button = event.target.closest("button[data-item]");
    if (!button) return;
    if (!confirm(`Revoke this share into ${button.dataset.target}?`)) return;
    try {
      await api(`/api/shares/${encodeURIComponent(button.dataset.item)}/revoke?to_project=${encodeURIComponent(button.dataset.target)}`, { method: "DELETE" });
      await refresh();
      renderShared();
      toast("Share revoked. The original item is still safe in its source project.");
    } catch (err) { toast(err.message, true); }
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
    if (screen === "p") return renderProject(arg);
    if (screen === "shared") return renderShared();
    renderProjects();
  } catch (err) {
    view.innerHTML = `<h1>Something broke</h1><p class="lede">${esc(err.message)}</p>`;
  }
}

window.addEventListener("hashchange", route);
route();
