# ContextBridge

Project-aware memory for AI clients, over MCP.

AI assistants forget everything between sessions, so people repeat context they have already explained.
Notes apps store that context, but they are built for a human reader: one flat pile, no notion of which
project a decision belongs to, and no way for an assistant to ask a question of it.

ContextBridge is the layer in between. Every piece of context is saved into exactly one project. An AI
client connects over MCP, searches inside the project it is working in, and gets only that project's
items back. Sharing is explicit: one item, one target project, chosen by the user. It runs entirely on
the laptop - SQLite for storage, a small local embedding model for vectors, cosine similarity in process.
No cloud, no API keys, no accounts.

Built for the AWS SBG CHARUSAT Cloud Project Showcase, 29 December 2026, track 1 (Generative AI and
Agentic AI).

## What it does

Seven MCP tools:

| Tool | Purpose |
| --- | --- |
| `list_projects` | Projects with item and share counts |
| `create_project` | New memory partition |
| `save_context` | Save a decision, constraint, finding or note into a project |
| `search_context` | Semantic search inside one project only |
| `get_context_pack` | Markdown pack of the most relevant items for a session |
| `share_context` | Explicitly share one item into another project |
| `list_shares` | Every crossing between projects |

## The isolation guarantee

A search inside project P builds its candidate set in SQL, before any scoring happens:

```sql
FROM items i
JOIN embeddings e ON e.item_id = i.id
LEFT JOIN shares s ON s.item_id = i.id AND s.to_project_id = :p
WHERE i.project_id = :p OR s.id IS NOT NULL
```

Nothing outside that set is ever loaded, scored or filtered afterwards. A project's text cannot appear
in another project's results unless a row exists in `shares` for it. The tests in `tests/test_core.py`
assert this in both directions, and `demo/transcript.txt` shows it happening through a real MCP client.

## Two builds, one behaviour

| | Browser build (`docs/`) | Python build (this package) |
| --- | --- | --- |
| What runs | SQLite in WebAssembly (sql.js) in the page, data saved to local storage | SQLite on disk, MCP server over stdio |
| Who uses it | anyone with the link, nothing to install | Claude Desktop, Cursor, any MCP client |
| Search | TF-IDF lexical scoring, computed in the page | local embedding model (model2vec, 512 dims), cosine in process |
| Isolation | same SQL `WHERE` clause | same SQL `WHERE` clause |
| Honest limit | matches words, not meaning | matches meaning |

The browser build at https://ptlrudra0.github.io/contextbridge/ is the same schema, the same isolation query and
the same four screens. It exists so a judge can open a link and use the thing without installing Python. The
MCP server is the headline claim and the part with the real embedding model; `demo/transcript.txt` is its
verified run.

## Quickstart

Python 3.10 or newer.

```bash
git clone https://github.com/ptlrudra0/contextbridge
cd contextbridge
python -m pip install -e .
```

First run downloads a ~60 MB embedding model once, then works offline.

```bash
contextbridge new-project "Apollo" -d "Backend API"
contextbridge save --project Apollo --title "Pool capped at 20 connections" \
  --kind decision --body "RDS allows 100 connections across four pods."
contextbridge search --project Apollo "how many database connections"
contextbridge inspect          # what is stored where
contextbridge serve            # dashboard at http://127.0.0.1:8765
```

On Windows, use PowerShell: `python -m pip install -e .`, then
`$env:CONTEXTBRIDGE_DB = "$HOME\.contextbridge\contextbridge.db"` if you want an explicit file.

No model and no network? Force the zero-dependency lexical fallback:

```bash
CONTEXTBRIDGE_EMBEDDER=hash contextbridge search --project Apollo "connections"
```

### Carry memory between machines (optional, S3)

Off by default. With a bucket configured, `push` uploads a snapshot of the
memory file and `pull` merges it on another machine; without a bucket nothing
changes and no AWS code runs.

```bash
export CONTEXTBRIDGE_S3_BUCKET=my-contextbridge-bucket   # sync is off when unset
contextbridge sync push      # publish this machine's memory
contextbridge sync pull      # merge the remote memory into this one
contextbridge sync status    # is it configured, and what is in the bucket
```

Projects, items and shares travel. The search log and the vectors stay local,
because vectors are recomputed where they are read. Merge rules: projects match
by name, the later `updated_at` wins per item, a pull never deletes a local row.

Credentials come from the usual AWS chain (`AWS_ACCESS_KEY_ID` /
`AWS_SECRET_ACCESS_KEY`, `~/.aws/credentials`, or an instance role); they are
never stored or printed by this code.

Status, stated plainly: the sync code and its tests are real, and the round trip
is proven end to end against a local S3-compatible endpoint (`docs/S3-SYNC.md`,
`demo/s3-transcript.txt`). It has **not** been run against a real AWS bucket yet,
because there is no AWS account behind this build. `docs/S3-SYNC.md` has the
bucket, IAM policy, budget-alarm and access-key steps for when there is one.

## Connect an MCP client

The server speaks MCP over stdio. Any client that supports stdio servers can use it.

Claude Desktop - edit `claude_desktop_config.json` (`%APPDATA%\Claude\` on Windows,
`~/Library/Application Support/Claude/` on macOS):

```json
{
  "mcpServers": {
    "contextbridge": {
      "command": "python",
      "args": ["-m", "contextbridge.server"]
    }
  }
}
```

Add `"env": { "CONTEXTBRIDGE_DB": "<path>" }` only if you want a database file other than the default
`~/.contextbridge/contextbridge.db`. Ready-made copies are in `demo/claude_desktop_config.json` and
`demo/cursor_mcp.json`.

Cursor - `.cursor/mcp.json` in the project, same block with `"mcpServers"`.

Restart the client. Ask it to `list_projects`, then `get_context_pack` for a project before it starts
work, then `save_context` as decisions are made. The tool descriptions carry those instructions, so the
client does not need a system prompt to use it correctly.

## Architecture

```
MCP client (Claude Desktop / Cursor / SDK client)
        |  JSON-RPC over stdio
        v
contextbridge.server      MCP tools, one process per client
        |
        v
contextbridge.store       projects, items, shares, search, packs
        |            \
        |             `-> embeddings.py   model2vec (default) | sentence-transformers | hash
        v
SQLite (WAL)              projects, items, embeddings, shares, searches
```

Vectors are stored as float32 blobs with their norm, so cosine similarity is a dot product of already
normalised vectors. Search loads only the allowed candidate rows and scores them in process. At this
scale (hundreds to low thousands of items per project) that is faster and simpler than a vector index,
and it removes any dependency on a vector database.

The dashboard is a separate read/capture surface over the same file: `contextbridge serve`, four
screens (projects, capture, project detail with search, shared), stdlib HTTP server, no framework.

## Engineering decisions

**SQLite, not Postgres or DynamoDB.** The constraint is a laptop, offline, at a venue with unreliable
wifi. SQLite is in the Python standard library, needs no server, and one file is trivial to back up.
The trade-off is single-writer concurrency, which does not matter for a personal memory layer used by
one client at a time. WAL mode keeps the dashboard readable while the MCP server writes.

**A local embedding model, not a hosted API.** No keys, no per-query cost, no network at demo time, and
no third party receiving the user's project notes. `model2vec` runs a static distilled model on CPU in
milliseconds; `all-MiniLM-L6-v2` is used automatically if `sentence-transformers` is already installed.
A hashed bag-of-words fallback keeps the tool usable with no model at all, at the cost of semantic recall.

**Cosine similarity in process, not a vector database.** Brute force over a project's items is
microseconds at this size. Adding FAISS or pgvector would add a dependency and an index to keep in sync
for no measurable gain below roughly 100k vectors. The scoring step is one dot product per candidate.

**MCP, not a bespoke HTTP API.** MCP is the interface AI clients already speak, so wiring a new client is
a config block, not an integration. The server is deliberately stateless between calls: state lives in
SQLite, so a client can restart the process whenever it likes.

**Explicit sharing, not a global namespace.** Silent cross-project leakage is the failure mode that makes
memory layers untrustworthy. Sharing writes one row, the shared item keeps a pointer to its origin
project, and every result says where it came from.

## What is deliberately not built

- No accounts, auth or multi-user access control. One person, a handful of their own machines.
- No S3 sync against AWS yet. The sync code ships behind a config flag and is proven against a local
  S3-compatible endpoint; a real bucket needs an AWS account, an IAM user and an access key, none of
  which exist here. See `docs/S3-SYNC.md`.
- No object-level merge. A pull is whole-database, last-write-wins per item.
- No capture from the browser or a phone. Capture is the dashboard, the CLI or the AI client.
- No deduplication, summarisation, decay or reranking. Items are kept as written.
- No embeddings for images or files. Text only.

## Layout

```
contextbridge/       package: db, embeddings, store, server (MCP), cli, dashboard, s3sync, static/
tests/               18 tests: isolation, sharing, packs, indexing, MCP end to end, S3 sync round trip
demo/                MCP client transcript run, S3 stub and sync transcript, seed data, screenshots, client configs
docs/                demo script, one-page brief, S3 sync guide
```

## Tests

```bash
python -m unittest discover -s tests -v
```

## License

MIT.
