# MCP server guide

ContextBridge exposes project memory to AI clients over **MCP (Model Context Protocol)** using the
official Python MCP SDK over **stdio**. Any MCP client that can launch a stdio server can use it:
Claude Desktop, Claude Code, Cursor, Windsurf, VS Code MCP, ChatGPT desktop MCP, or the MCP Python
SDK.

The server is a separate, stateless process per client; all state lives in SQLite, so the MCP
server, CLI and dashboard can share one database file.

---

## 1. Quick start

Install from the repository root:

```bash
python -m pip install -e .
```

Run once interactively to confirm it starts (downloads the local embedding model on first run if
no model is cached):

```bash
contextbridge status
```

### Claude Desktop

Edit (merge into) `claude_desktop_config.json`:

- Windows: `%APPDATA%\Claude\claude_desktop_config.json`
- macOS: `~/Library/Application Support/Claude/claude_desktop_config.json`

```json
{
  "mcpServers": {
    "contextbridge": {
      "command": "python",
      "args": ["-m", "contextbridge.server"],
      "env": {
        "CONTEXTBRIDGE_DB": "C:\\Users\\you\\.contextbridge\\contextbridge.db"
      }
    }
  }
}
```

`CONTEXTBRIDGE_DB` is optional: without it the server uses
`~/.contextbridge/contextbridge.db` (`%USERPROFILE%\.contextbridge\contextbridge.db` on Windows).
Always use an **absolute** path in client configs. On macOS/Linux use a forward-slash path such as
`/home/you/.contextbridge/contextbridge.db`.

If the desktop client does not inherit your shell `PATH`, use the full path to the Python
interpreter in `"command"` (for example `C:\\Users\\you\\AppData\\Local\\Programs\\Python\\Python312\\python.exe`).
Running `contextbridge mcp` (with `"command": "contextbridge", "args": ["mcp"]`) is equivalent if
the console script is on `PATH`. Ready-made minimal copies are in `demo/claude_desktop_config.json`
and `demo/cursor_mcp.json`.

### Cursor

Create `.cursor/mcp.json` in the project (or global settings) with the same
`{"mcpServers": {"contextbridge": {...}}}` block.

### Claude Code / generic

```bash
claude mcp add contextbridge -- python -m contextbridge.server
```

Or use a custom MCP client with the Python SDK, launching the server with
`StdioServerParameters(command="python", args=["-m", "contextbridge.server"], env={...})`.
`demo/mcp_client_demo.py` is a complete SDK example that walks through two projects (own item
found, other project empty, explicit share then found marked `shared from Apollo`); pass
`--log transcript.txt` to save its output.

### Environment variables

| Variable | Meaning |
| --- | --- |
| `CONTEXTBRIDGE_DB` | Database file path (absolute; default `~/.contextbridge/contextbridge.db`) |
| `CONTEXTBRIDGE_HOME` | Override the default directory (`~/.contextbridge`) |
| `CONTEXTBRIDGE_EMBEDDER` | `auto` (default) \| `model2vec` \| `sentence-transformers` \| `hash` \| `bedrock` |
| `CONTEXTBRIDGE_EMBED_MODEL` | Override the local model name |
| `CONTEXTBRIDGE_BEDROCK_MODEL` / `_REGION` / `_DIM` | Bedrock embedding settings when using `bedrock` |

Offline/venue fallback: set `CONTEXTBRIDGE_EMBEDDER=hash` in the client's `env` block to use the
deterministic lexical embedder. It matches words rather than meaning, and the server reports which
embedder is active via `contextbridge status`/`inspect`.

### Remote servers

The MCP transport is **stdio only**. `contextbridge serve` hosts the dashboard and the HTTP capture
API (see `docs/CAPTURE_API.md` and `docs/AWS_DEPLOYMENT.md`), not an MCP network endpoint. To use a
hosted database from a laptop MCP client, either sync the database with S3 snapshot sync
(`contextbridge sync`; see `docs/AWS_DEPLOYMENT.md`) and point the local MCP server at the synced
file, or keep the MCP server local.

---

## 2. Memory model the assistant sees

Two layers are stored in the same SQLite database:

1. **Raw capture events** (`capture_events`) — every accepted web page, YouTube video, AI
   conversation, selection, note or activity, with source, URL, timestamps, fingerprint, status,
   confidence and classification reason. History is preserved even when an event is filtered or
   superseded.
2. **Curated items** (`items`) — the decisions, constraints, requirements, findings,
   implementations, questions, ideas and notes extracted from captures or saved manually. Each item
   belongs to exactly one project and carries provenance (`source_url`, `source_app`,
   `source_event_id`, `occurred_at`), `confidence`, `kind` and `status`.

### Kinds

`decision`, `constraint`, `requirement`, `finding`, `question`, `implementation`, `idea`, `note`,
`activity`.

### Statuses

| Status | Meaning |
| --- | --- |
| `confirmed_decision` | Someone decided this |
| `constraint` / `requirement` | Limits and must-haves |
| `sourced_finding` / `verified_discovery` | Learned from a source / verified discovery |
| `completed_implementation` | Work that is done |
| `unresolved_question` | Still open |
| `possible_idea` | Not decided yet |
| `ai_suggestion` | Proposed by an AI; **never supersedes** authoritative memory |
| `user_note` / `activity` | Plain notes / low-value history |

Only authoritative statuses (`confirmed_decision`, `constraint`, `requirement`, `verified_discovery`,
`sourced_finding`, `completed_implementation`, `user_note`) can supersede older memory, and only when
the new item is not lower-confidence and is at least as recent. An `ai_suggestion` that conflicts
with an existing item creates a `contradicts` relation instead; it never replaces anything.

### Project isolation and sharing

The candidate set for every search/pack is built in SQL **before scoring**: only items whose
`project_id` is the requested project, plus items with an explicit row in `shares` pointing into
that project. Other projects' items are never loaded or scored. A shared item is never copied: it
keeps its origin project and is labelled `shared from <origin project>`. Sharing is one-directional
and explicit; `unshare_context` removes visibility immediately.

Relations are project-scoped: `duplicate`, `contradicts`, `supersedes`, `related`, `refines`,
`supports`. Low-confidence automated captures go to the review **inbox** instead of being guessed
into a project.

---

## 3. Tools (15)

All tools read/write the same database as the CLI and dashboard. Errors such as an unknown project
or invalid status are raised as MCP tool errors with a readable message (unknown project errors
list existing projects).

### Project management

| Tool | Signature | Returns / notes |
| --- | --- | --- |
| `list_projects` | `list_projects()` | List of projects with `item_count`, `superseded_count`, `item_count_total`, `shared_in`, `shared_out`, `keywords`, `auto_capture`, `allowed_sources`. |
| `create_project` | `create_project(name, description="", keywords="", auto_capture=True, allowed_sources="")` | New project dict. Name is unique (case-insensitive). `keywords` is a comma-separated string used for automatic routing. `allowed_sources` is comma-separated categories (`web`, `youtube`, `ai_chat`, `manual`); empty means all. |
| `update_project` | `update_project(project, name=None, description=None, keywords=None, auto_capture=None, allowed_sources=None)` | Updated project. Omitted fields are unchanged; `keywords=""` clears it; `allowed_sources=""`/`"all"`/`"*"` clears the restriction. |
| `get_project_status` | `get_project_status(project)` | Summary dict: `project`, `counts` (`items_active`, `items_superseded`, `by_status`, `by_kind`, `relations`, `conflicts`, `inbox`, `pending`, `events_by_status`, `feedback`), `decisions`, `open_questions`, `possible_ideas`, `ai_suggestions`, `conflicts`, `recent`, `last_activity`, `keywords_suggestion`. |

### Curated memory

| Tool | Signature | Returns / notes |
| --- | --- | --- |
| `save_context` | `save_context(project, title, body, kind="note", tags="", status="")` | Saves through the capture pipeline as an explicit manual item (`source="mcp"`, `source_app="MCP client"`), so duplicates corroborate instead of duplicating and contradictions/supersede rules apply. Returns the curated item dict. `status` optionally overrides the status derived from `kind` (e.g. `ai_suggestion`, `possible_idea`). |
| `search_context` | `search_context(project, query, limit=5)` | Ranked item dicts inside one project (plus shared items), hybrid semantic + lexical scoring. |
| `get_context_pack` | `get_context_pack(project, topic="", limit=8)` | Markdown context pack for a session: relevant active items ordered by confirmed/actionable knowledge first, with status labels, provenance, confidence, timestamps and archived-superseded counts. Use `get_project_status`/`start_project_session` to surface open conflicts. |

### Relations and sharing

| Tool | Signature | Returns / notes |
| --- | --- | --- |
| `list_relations` | `list_relations(project="", item_id="", relation="")` | Relation rows (with `from_title`, `to_title`, statuses and superseded flags), optionally filtered. |
| `share_context` | `share_context(item_id, to_project, note="")` | Explicitly share one item into another project. Only call when the user asks. Sharing to the item's own project is rejected. Repeating the same share is idempotent. |
| `unshare_context` | `unshare_context(item_id, to_project="")` | Remove all shares of an item, or only the share to `to_project`. Returns counts/removed share info. |
| `list_shares` | `list_shares(project="")` | Every explicit crossing (`from_project` → `to_project`, item title/kind/status, note, timestamp), optionally filtered to a project. |

### Capture events, inbox and privacy

| Tool | Signature | Returns / notes |
| --- | --- | --- |
| `ingest_activity` | `ingest_activity(payload: dict)` | Runs one raw capture through `pipeline.ingest`: `{"accepted", "duplicate", "reason", "event", "items", "status"}`. `payload` uses the capture schema (`source`, `source_kind`, `url`, `title`, `content`, `metadata.turns`/`segments`, `requested_project_id`, ...). Policy (pause/source/excluded domains/sensitive URLs/secret redaction) applies. Low-confidence captures go to the inbox. |
| `list_inbox` | `list_inbox(limit=20)` | Brief low-confidence events awaiting review: id, status, source, kind, url, title, excerpt, timestamps, confidence, relevance, reason, `suggested_project`, `classification_scores`. |
| `classify_activity` | `classify_activity(event_id, project="", dismiss=False, note="")` | File an inbox event into `project` (regenerates curated items and records feedback for future classification) or `dismiss=True` (marks it filtered; no items). Returns `{event_id, status, project_id, classification_reason, dismissed, learned, feedback_id, items}`. Requires `project` unless dismissing. |
| `delete_context` | `delete_context(item_id="", event_id="", delete_items=True)` | Right-to-be-forgotten: delete a curated item (cascades relations, provenance links, shares) and/or a raw capture event. Deleting an event removes derived items unless `delete_items=False`. Returns `{deleted, item_deleted, event_deleted, items_deleted, ...ids}`. Requires at least one id. |

**Not exposed as MCP tools:** settings changes (pause, source switches, excluded domains), token
management, importing ChatGPT/Claude exports, export, and snapshot sync. Use the dashboard, CLI or
HTTP API for those; the MCP server does honour the stored settings/policy on `ingest_activity` and
`save_context`.

---

## 4. Resources (5)

| URI | MIME | Contents |
| --- | --- | --- |
| `contextbridge://guide` | `text/markdown` | The memory model, statuses, isolation, privacy rules. |
| `contextbridge://projects` | `application/json` | All projects (counts, keywords, policies). |
| `contextbridge://projects/{project}/memory` | `text/markdown` | Curated memory for one project grouped by confirmed decisions/constraints/requirements, verified findings, completed implementations, unresolved questions, possible ideas, AI suggestions, notes/activity, plus conflicts to resolve. Active items only. |
| `contextbridge://projects/{project}/timeline` | `text/markdown` | The project's most recent 100 raw capture events with timestamp, status, title, URL, source kind and classification reason. |
| `contextbridge://inbox` | `application/json` | Up to 50 low-confidence events awaiting review (same brief form as `list_inbox`). |

`{project}` accepts a project name or id; URL-encode names containing spaces (`my%20project`).
Subscriptions/change notifications are not implemented: resources are read on demand.

---

## 5. Prompts (2)

| Prompt | Arguments | Purpose |
| --- | --- | --- |
| `start_project_session` | `project` (required), `topic=""` | Produces instructions and a context pack (plus up to five open conflicts) to start a work session treating confirmed decisions as settled, AI suggestions/ideas as unconfirmed and questions as open. |
| `capture_decision` | `project` (required), `decision` (required), `reason=""` | Turns a user-confirmed decision into a prompt instructing the client to save it as a `confirmed_decision` via `save_context`, checking contradictions first. It returns prompt text; the client still makes the tool call. |

---

## 6. Recommended assistant workflow

The server sends these expectations in its `instructions` and every tool has a description, so a
client needs no extra system prompt. Typical session:

1. **Lists projects / reads context.** `list_projects` (or resource `contextbridge://projects`).
2. **Loads a pack.** `get_context_pack(project, topic=...)` or resource
   `contextbridge://projects/{project}/memory`.
3. **Checks status when it matters.** `get_project_status(project)` separates confirmed decisions,
   open questions, ideas, AI suggestions and unresolved conflicts; `list_relations` gives details.
4. **Works**, then **saves durable outcomes** with `save_context`: decisions as `kind="decision"`
   (`status` optional, defaults to `confirmed_decision`), findings, constraints, requirements,
   completed implementations, open questions and possible ideas. Things the AI proposes but the
   user has not confirmed should use `status="ai_suggestion"` or `kind="idea"`.
5. **Searches** with `search_context(project, query)` for specific lookups.
6. **Captures raw context** with `ingest_activity(payload)` when the user wants a page, video, chat
   or note recorded; raw events are preserved alongside curated items.
7. **Reviews the inbox** with `list_inbox`; only file (`classify_activity(..., project=...)`) or
   dismiss (`dismiss=True`) when the user confirms. Each correction records feedback so future
   captures from similar content route better.
8. **Shares only explicitly** with `share_context`; `unshare_context` reverses it.
9. **Deletes on request** with `delete_context` (item and/or raw event).

Guidelines baked into the server instructions: never invent project names, decisions or
provenance; if memory is missing, say so and ask; do not act on an old note without checking its
status/conflicts; treat `confirmed_decision`/`constraint`/`requirement` as settled, `ai_suggestion`
as unconfirmed and `unresolved_question` as open.

---

## 7. How this is tested

`tests/test_mcp.py` runs the server over real stdio with the official MCP Python SDK client:

- `test_isolation_and_share_through_the_protocol` — create two projects, save items, search inside
  each (other project returns nothing), share an item, see it in the target project marked
  `shared from Apollo`, and verify the reverse direction stays isolated.
- `test_tools_resources_and_prompts` — verifies all 15 tool names, 5 static resources/templates,
  and both prompts; exercises `update_project`, `save_context` with status, `get_project_status`,
  `list_relations`, `unshare_context`, `ingest_activity` (including an inbox capture),
  `list_inbox`, `classify_activity` (file and dismiss) and `delete_context` for items/events;
  reads resources and renders prompts.

What is **not** automated: launching each GUI client (Claude Desktop, Cursor, etc.) and using it
interactively. The stdio protocol, SDK interoperability, tool schemas, isolation and prompt/resource
content are tested; client-specific UI behaviour is not. Run `demo/mcp_client_demo.py` against your
own setup to verify a client outside the test suite.

```bash
$env:CONTEXTBRIDGE_EMBEDDER="hash"   # optional, faster/offline
python -m unittest tests.test_mcp -v
python demo/mcp_client_demo.py --db demo.db --log transcript.txt
```

---

## 8. Troubleshooting

| Symptom | Fix |
| --- | --- |
| Client shows no tools / server exits immediately | Run `python -m contextbridge.server` from a terminal to see the import error; install with `pip install -e .`; use the absolute Python path in the client config. |
| Client sees a different database than the CLI/dashboard | Set the same absolute `CONTEXTBRIDGE_DB` in the MCP client's `env` block as you pass to `contextbridge --db` (or set it in both environments). |
| First call times out | The first `model2vec` run downloads the model; warm it once with `contextbridge status`, or set `CONTEXTBRIDGE_EMBEDDER=hash` in the client env for an immediate offline start. |
| `unknown project` error | Use `list_projects`; names are case-insensitive, ids are accepted too. |
| Changes don't appear in MCP search | Newly saved/captured items are indexed on write; if you changed the embedding backend, run `contextbridge inspect` or `contextbridge sync pull`/reprocess; search results exclude superseded items by default. |
| An item disappeared from search | It may have been superseded (`superseded_by` set) — `get_project_status` lists conflicts; the dashboard project view and `GET /api/projects/<id>/items` include superseded history. |
| `database is locked` under heavy parallel writes | SQLite single-writer; wait and retry. Use separate projects for concurrent agent runs rather than hammering one database from many processes. |
| `save_context` returns a `contradicts`/duplicate result | Curation matched existing memory: check `list_relations` before concluding the save failed; duplicates corroborate the existing item and return it. |
| Token/auth errors in MCP | MCP uses stdio and does not require an API token; tokens only protect the HTTP dashboard/capture API. |
