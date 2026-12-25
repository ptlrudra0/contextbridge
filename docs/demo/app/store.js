/* ContextBridge in the browser: same schema, same isolation rule, no server.
 *
 * SQLite runs in WebAssembly (sql.js). The database bytes are persisted to
 * localStorage after every write, so a reload keeps everything.
 *
 * Embeddings: a hashed bag-of-words vector (256 dims, signed buckets, sublinear
 * term frequency, L2 normalised) computed in the page. This is the same lexical
 * scorer as the Python build's zero-dependency fallback, not a neural model.
 * The Python build's default is a real embedding model; this one is honest
 * about being lexical.
 */

const DB_KEY = "contextbridge.db.v2";
const DIM = 256; // kept for schema parity; vectors are sparse now

let SQL = null;
let db = null;

const SCHEMA = `
CREATE TABLE IF NOT EXISTS projects (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL UNIQUE COLLATE NOCASE,
  description TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS items (
  id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL,
  kind TEXT NOT NULL DEFAULT 'note',
  title TEXT NOT NULL,
  body TEXT NOT NULL,
  tags TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS embeddings (
  item_id TEXT PRIMARY KEY,
  model TEXT NOT NULL,
  dim INTEGER NOT NULL,
  norm REAL NOT NULL,
  vector TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS shares (
  id TEXT PRIMARY KEY,
  item_id TEXT NOT NULL,
  from_project_id TEXT NOT NULL,
  to_project_id TEXT NOT NULL,
  note TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL,
  UNIQUE (item_id, to_project_id)
);
`;

const now = () => new Date().toISOString().slice(0, 19) + "Z";
const newId = (p) => p + "_" + Array.from(crypto.getRandomValues(new Uint8Array(6)))
  .map((b) => b.toString(16).padStart(2, "0")).join("");

/* --------------------------------------------------------------- embeddings */

/* Lexical scoring, done honestly: term frequencies stored per item, IDF
 * computed over the candidate set at query time, cosine between the two.
 * No hashing, so no collisions and no false matches from shared buckets.
 * This is a word matcher: it does not know that "database" and "Postgres"
 * are related. The Python build's default is a real embedding model. */

function stem(w) {
  // deliberately crude: plural -> singular, so "connection" finds "connections"
  if (w.length > 4 && w.endsWith("ies")) return w.slice(0, -3) + "y";
  if (w.length > 5 && w.endsWith("es")) return w.slice(0, -2);
  if (w.length > 3 && w.endsWith("s") && !w.endsWith("ss")) return w.slice(0, -1);
  return w;
}

function tokenize(text) {
  const words = (text.toLowerCase().match(/[a-z0-9]+/g) || []).filter((w) => w.length > 1).map(stem);
  const grams = words.slice();
  for (let i = 0; i < words.length - 1; i++) grams.push(words[i] + " " + words[i + 1]);
  return grams;
}

export function embed(text) {
  const terms = {};
  for (const t of tokenize(text)) terms[t] = (terms[t] || 0) + 1;
  return terms;
}

function idf(df, n) {
  return Math.log(1 + n / (1 + df));
}

function cosineScores(queryTerms, docs) {
  const n = docs.length;
  const df = {};
  for (const d of docs) for (const t of Object.keys(d.terms)) df[t] = (df[t] || 0) + 1;

  const qVec = {};
  for (const [t, c] of Object.entries(queryTerms)) {
    if (!df[t]) continue;
    qVec[t] = (1 + Math.log(c)) * idf(df[t], n);
  }
  const qNorm = Math.sqrt(Object.values(qVec).reduce((a, b) => a + b * b, 0)) || 1;

  return docs.map((d) => {
    let dot = 0;
    let dNormSq = 0;
    for (const [t, c] of Object.entries(d.terms)) {
      const w = (1 + Math.log(c)) * idf(df[t], n);
      dNormSq += w * w;
      if (qVec[t]) dot += qVec[t] * w;
    }
    const dNorm = Math.sqrt(dNormSq) || 1;
    return { doc: d, score: dot / (qNorm * dNorm) };
  });
}

/* ------------------------------------------------------------------ storage */

function bytesToBase64(bytes) {
  let s = "";
  const chunk = 0x8000;
  for (let i = 0; i < bytes.length; i += chunk) {
    s += String.fromCharCode.apply(null, bytes.subarray(i, i + chunk));
  }
  return btoa(s);
}

function base64ToBytes(b64) {
  const bin = atob(b64);
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
  return out;
}

function persist() {
  try {
    localStorage.setItem(DB_KEY, bytesToBase64(db.export()));
  } catch (err) {
    console.warn("could not persist database", err);
  }
}

function rows(sql, params = {}) {
  const stmt = db.prepare(sql);
  stmt.bind(params);
  const out = [];
  while (stmt.step()) out.push(stmt.getAsObject());
  stmt.free();
  return out;
}

function exec(sql, params = {}) {
  db.run(sql, params);
}

/* -------------------------------------------------------------------- init */

export async function open() {
  SQL = await initSqlJs({ locateFile: (f) => new URL("./" + f, import.meta.url).href });
  const saved = localStorage.getItem(DB_KEY);
  db = saved ? new SQL.Database(base64ToBytes(saved)) : new SQL.Database();
  db.run(SCHEMA);
  if (!saved) seed();
  persist();
  return api;
}

function seed() {
  const apollo = createProject("Apollo", "Backend API for the team planning app");
  const orion = createProject("Orion", "Web client for the same product");
  const items = [
    ["Apollo", "decision", "Postgres pool capped at 20 connections per pod",
      "Each API pod opens at most 20 connections: the RDS db.t4g.small instance allows 100 and we run four pods, so 80 leaves headroom for migrations and admin sessions.", "storage, aws"],
    ["Apollo", "constraint", "Access tokens expire after 15 minutes",
      "Short-lived access tokens with a 30-day refresh token, because the security review flagged long-lived sessions on shared lab machines.", "auth"],
    ["Apollo", "finding", "p95 latency fell 180 ms once the feed query stopped N+1",
      "The feed fetched authors per row. One join and a 20-item page dropped p95 from 410 ms to 230 ms on the same instance size.", "performance"],
    ["Orion", "decision", "Client state in Zustand, not Redux",
      "The team is two people and the bundle budget is tight; Zustand covers the three stores we need without the Redux boilerplate.", "frontend"],
    ["Orion", "constraint", "Bundle budget is 180 KB gzipped for the first screen",
      "Campus wifi is slow during lab hours. Anything that pushes the first screen past 180 KB gets lazy loaded or cut.", "frontend, performance"],
  ];
  items.forEach(([p, kind, title, body, tags]) => saveItem(p, title, body, kind, tags));
  return { apollo, orion };
}

/* --------------------------------------------------------------------- api */

export function listProjects() {
  return rows(`SELECT p.id, p.name, p.description, p.created_at,
      (SELECT COUNT(*) FROM items i WHERE i.project_id = p.id) AS item_count,
      (SELECT COUNT(*) FROM shares s WHERE s.to_project_id = p.id) AS shared_in,
      (SELECT COUNT(*) FROM shares s WHERE s.from_project_id = p.id) AS shared_out
    FROM projects p ORDER BY p.created_at ASC`);
}

export function getProject(nameOrId) {
  const found = rows("SELECT * FROM projects WHERE id = :q OR name = :q COLLATE NOCASE", { ":q": nameOrId });
  return found[0] || null;
}

function requireProject(nameOrId) {
  const p = getProject(nameOrId);
  if (!p) throw new Error("unknown project " + nameOrId);
  return p;
}

export function createProject(name, description = "") {
  name = (name || "").trim();
  if (!name) throw new Error("project name is required");
  if (getProject(name)) throw new Error(`project "${name}" already exists`);
  const id = newId("prj");
  exec("INSERT INTO projects (id, name, description, created_at) VALUES (:id, :name, :d, :t)",
    { ":id": id, ":name": name, ":d": (description || "").trim(), ":t": now() });
  persist();
  return { id, name, description, created_at: now() };
}

export function saveItem(project, title, body, kind = "note", tags = "") {
  const proj = requireProject(project);
  title = (title || "").trim();
  body = (body || "").trim();
  if (!title) throw new Error("title is required");
  if (!body) throw new Error("body is required");
  const tagList = Array.isArray(tags) ? tags : String(tags || "").split(",").map((t) => t.trim()).filter(Boolean);
  const terms = embed(title + "\n" + body);
  const id = newId("itm");
  const ts = now();
  exec(`INSERT INTO items (id, project_id, kind, title, body, tags, created_at)
        VALUES (:id, :p, :k, :t, :b, :tags, :ts)`,
    { ":id": id, ":p": proj.id, ":k": kind || "note", ":t": title, ":b": body, ":tags": tagList.join(","), ":ts": ts });
  exec(`INSERT INTO embeddings (item_id, model, dim, norm, vector) VALUES (:id, :m, :d, :n, :v)`,
    { ":id": id, ":m": "tfidf-lexical", ":d": Object.keys(terms).length, ":n": 1, ":v": JSON.stringify(terms) });
  persist();
  return { id, project_id: proj.id, project: proj.name, kind, title, body, tags: tagList, created_at: ts };
}

export function projectItems(project) {
  const proj = requireProject(project);
  const own = rows(`SELECT i.*, p.name AS project_name, NULL AS share_note, NULL AS share_from
                    FROM items i JOIN projects p ON p.id = i.project_id
                    WHERE i.project_id = :p ORDER BY i.created_at DESC`, { ":p": proj.id });
  const shared = rows(`SELECT i.*, p.name AS project_name, s.note AS share_note, sp.name AS share_from
                       FROM items i JOIN projects p ON p.id = i.project_id
                       JOIN shares s ON s.item_id = i.id
                       JOIN projects sp ON sp.id = s.from_project_id
                       WHERE s.to_project_id = :p ORDER BY s.created_at DESC`, { ":p": proj.id });
  return own.map((r) => ({ ...r, tags: splitTags(r.tags), shared_in: false, shared_from: null }))
    .concat(shared.map((r) => ({ ...r, tags: splitTags(r.tags), shared_in: true, shared_from: r.share_from })));
}

const splitTags = (t) => (t || "").split(",").filter(Boolean);

export function search(project, query, limit = 5) {
  const proj = requireProject(project);
  query = (query || "").trim();
  if (!query) throw new Error("query is required");

  // Isolation is decided here, in SQL, before anything is scored:
  // own items plus items explicitly shared into this project. Nothing else.
  const candidates = rows(`
    SELECT i.id, i.title, i.body, i.kind, i.tags, i.created_at, i.project_id,
           p.name AS project_name, e.vector,
           s.id AS share_id, s.note AS share_note, sp.name AS share_from
    FROM items i
    JOIN projects p ON p.id = i.project_id
    JOIN embeddings e ON e.item_id = i.id
    LEFT JOIN shares s ON s.item_id = i.id AND s.to_project_id = :p
    LEFT JOIN projects sp ON sp.id = s.from_project_id
    WHERE i.project_id = :p OR s.id IS NOT NULL`, { ":p": proj.id });

  const q = embed(query);
  const docs = candidates.map((c) => ({ ...c, terms: JSON.parse(c.vector) }));
  const scored = [];
  for (const { doc, score } of cosineScores(q, docs)) {
    if (score < 0.08) continue;
    scored.push({
      id: doc.id,
      title: doc.title,
      body: doc.body,
      kind: doc.kind,
      tags: splitTags(doc.tags),
      created_at: doc.created_at,
      project: doc.project_name,
      shared: doc.share_id !== null,
      shared_from: doc.share_from || null,
      share_note: doc.share_note || "",
      score: Math.round(score * 1000) / 1000,
    });
  }
  scored.sort((a, b) => b.score - a.score);
  return scored.slice(0, limit);
}

export function shareItem(itemId, toProject, note = "") {
  const target = requireProject(toProject);
  const found = rows(`SELECT i.*, p.name AS project_name FROM items i
                      JOIN projects p ON p.id = i.project_id WHERE i.id = :id`, { ":id": itemId });
  if (!found.length) throw new Error("unknown item " + itemId);
  const item = found[0];
  if (item.project_id === target.id) throw new Error("item already belongs to that project");
  exec(`INSERT INTO shares (id, item_id, from_project_id, to_project_id, note, created_at)
        VALUES (:id, :item, :from, :to, :note, :t)
        ON CONFLICT(item_id, to_project_id) DO UPDATE SET note = excluded.note`,
    { ":id": newId("shr"), ":item": itemId, ":from": item.project_id, ":to": target.id, ":note": (note || "").trim(), ":t": now() });
  persist();
  return { item_title: item.title, from_project: item.project_name, to_project: target.name, note };
}

export function listShares() {
  return rows(`SELECT s.id, s.note, s.created_at, i.title, i.kind,
                      fp.name AS from_project, tp.name AS to_project
               FROM shares s
               JOIN items i ON i.id = s.item_id
               JOIN projects fp ON fp.id = s.from_project_id
               JOIN projects tp ON tp.id = s.to_project_id
               ORDER BY s.created_at DESC`);
}

export function stats() {
  const one = (sql) => rows(sql)[0].n;
  return {
    projects: one("SELECT COUNT(*) AS n FROM projects"),
    items: one("SELECT COUNT(*) AS n FROM items"),
    shares: one("SELECT COUNT(*) AS n FROM shares"),
    scorer: "TF-IDF lexical, scored in the page",
  };
}

export function resetAll() {
  localStorage.removeItem(DB_KEY);
  db = new SQL.Database();
  db.run(SCHEMA);
  seed();
  persist();
}

const api = {
  open, listProjects, getProject, createProject, saveItem, projectItems,
  search, shareItem, listShares, stats, resetAll,
};
