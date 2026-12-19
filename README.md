# ContextBridge

Project-aware context capture and memory for Windows apps and AI clients, over MCP.

AI assistants forget everything between sessions, so people repeat context they have already explained.
Notes apps store that context, but they are built for a human reader: one flat pile, no notion of which
project a decision belongs to, and no way for an assistant to ask a question of it.

ContextBridge is the layer in between. Every piece of context is saved into exactly one project. An AI
client connects over MCP, searches inside the project it is working in, and gets only that project's
items back. Sharing is explicit: one item, one target project, chosen by the user. It runs on
the laptop by default - SQLite for storage, a small local embedding model for vectors, cosine similarity in
process. No cloud, no API keys, no accounts. An optional Supabase mirror exists for a single owner and is off
unless you configure it.

Built for the AWS SBG CHARUSAT Cloud Project Showcase, 29 December 2026, track 1 (Generative AI and
Agentic AI).

## What it does

Eight MCP tools:

| Tool | Purpose |
| --- | --- |
| `list_projects` | Projects with item and share counts |
| `create_project` | New memory partition |
| `save_context` | Save a decision, constraint, finding or note into a project |
| `search_context` | Semantic search inside one project only |
| `get_context_pack` | Markdown pack of the most relevant items for a session |
| `share_context` | Explicitly share one item into another project |
| `unshare_context` | Revoke one share; the item stays in its source project |
| `list_shares` | Every crossing between projects |

## Universal capture: one hotkey, four layers

The point of the project is that context about what you are doing lands in the right project without you
stopping to file it. On Windows a small companion process does that, and every layer is switched on its own.

| Layer | Default | What it saves | What it never does |
| --- | --- | --- | --- |
| **Timeline** | on | App name, window title and time, when you switch apps | No window contents, no keystrokes, no screenshots |
| **Clipboard** | off | Text you copy, with the app it came from, only when the clipboard changes | Never from a password manager; skipped if the text looks like a key or a password |
| **Hotkey** `Ctrl+Alt+C` | on | The selection in the app you are in | Nothing is read until you press it |
| **Browser extension** | off | Page text, or a visible AI conversation, from the extension | Skips sign-in, payment and password pages; never reads form values |

The hotkey is the fast path: press it in any app and the selection in that window is saved with the app name
and window title. With no selection it takes the clipboard; with an empty clipboard it opens a small box where
you type or paste a note, pick the project and press Enter. Everything lands in the same SQLite file the MCP
server, the CLI and the dashboard read, so the assistant can search it in the next message.

```bash
contextbridge use-project "Apollo"        # set the project once; capture never asks again
contextbridge layers                      # what is on
contextbridge layer clipboard on          # switch one layer
contextbridge capture-status              # what would run on this machine
contextbridge capture-install             # start the companion at login
contextbridge capture                     # capture once now, without the hotkey
python -m contextbridge.capture           # run the companion in this window
```

The same switches appear in the dashboard's Capture screen, and `contextbridge layer <name> on|off` sets them
from the CLI. The browser extension's own popup picks which modes it captures; the dashboard switch is the
master one for that layer.

**Honest limits.** The hotkey sends a copy keystroke, so it only works where the app allows copying: not in
protected fields, some remote or virtualised apps, canvas-rendered text, or apps that block copy. It briefly
only ever reads the clipboard: it notices the copy by watching the clipboard sequence number, a counter
Windows bumps on every change, so an image or rich text already on the clipboard survives a capture.
Credential filtering is a heuristic, not a guarantee. The companion is Windows-only; everywhere else
use the CLI, the MCP server or the dashboard. `docs/CAPTURE.md` has the ten-step check to run on a real PC.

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


## Cross-app connectors (2.3)

ContextBridge includes user-triggered connectors for common AI and development workflows:

- **ChatGPT and Claude in Chrome/Edge:** open the conversation, choose the ContextBridge extension, select a project, then press **Capture AI conversation**. The extension extracts visible conversation text from the current page only when clicked. It does not run a background conversation scraper. Website DOM changes may require selector updates.
- **VS Code and Cursor:** install the VS Code-compatible extension in `connectors/vscode-cursor`. It provides commands to capture selected code, the current file (length-limited), or a note. Cursor supports VS Code extensions, but the package still needs to be built locally with Node/npm.
- **Other desktop apps:** use the global Win+Shift+C selected-text capture, or add an app-specific connector. This does not read hidden content, private app databases, or unsaved text.

### Build the VS Code / Cursor connector

```powershell
cd connectors/vscode-cursor
npm install
npm run compile
npx @vscode/vsce package
```

Install the generated VSIX from the editor's **Install from VSIX** command. Set `contextbridge.projectId` in editor settings, or run **ContextBridge: Select Project**. Keep the local dashboard running. The extension sends data only to the configured local ContextBridge endpoint.

**Privacy boundary:** all conversation/file capture is user-triggered. Review content before saving; do not capture passwords, API keys, private keys, or other secrets. A connector cannot reliably access content an app does not expose.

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

- No accounts, auth or multi-user sync. One person, one machine, one file.
- No multi-device sync. An optional Supabase mirror of projects, items and shares exists for one owner; it is
  not a sync engine, has no conflict resolution, and is off unless configured.
- No phone capture. Capture is the dashboard, the CLI, the AI client, the Windows companion and the browser
  extension.
- No summarisation, decay or reranking. Identical repeated automatic captures are dropped; otherwise items are
  kept as written.
- No embeddings for images or files. Text only.

## Layout

```
contextbridge/       package: db, embeddings, store, server (MCP), cli, dashboard, static/
tests/               18 tests: isolation, sharing, revoke, packs, indexing, dedupe, MCP end to end
demo/                MCP client transcript run, seed data, screenshots, client configs
docs/                demo script, one-page brief
```

## Tests

```bash
python -m unittest discover -s tests -v
```

## License

MIT.

## ContextBridge 2.0: Windows + browser capture + cloud mirror

The 2.0 starter adds a Chrome/Edge Manifest V3 capture extension, a local capture
endpoint, and an optional Supabase cloud mirror. The browser extension only reads
the active page after you open its popup; it prefills the page title and selected
text (or description metadata). You choose the project and press **Save discovery**.
It does not silently ingest every tab or private conversation.

### Cloud setup (Supabase)

1. Create a Supabase project and run `cloud/supabase-schema.sql` in its SQL Editor.
2. Copy `.env.example` to `.env`, set `CONTEXTBRIDGE_STORAGE=cloud`, the project URL,
   and the service-role key. The service-role key is read only by the local Python
   process. Never place it in the extension or commit `.env`.
3. Run `setup-windows.ps1`, then `run-dashboard.ps1`.
4. In Edge/Chrome open `edge://extensions` or `chrome://extensions`, enable Developer
   mode, choose **Load unpacked**, and select this repository's `extension` folder.
5. Create a project in the dashboard. Open a page, select a useful passage, click
   the ContextBridge extension, enter the project name, and save.
6. Add the MCP server using the configuration below, restart the AI client, and ask
   it to call `list_projects` and `get_context_pack` for the active project.

### Cloud security and current scope

This is a single-owner prototype. The Supabase service-role key bypasses RLS, so it
must stay on the trusted Windows machine in `.env`; the dashboard binds to localhost.
The extension sends captures only to localhost. Use a dedicated private Supabase
project and do not expose the local dashboard to your LAN or the public internet.
The cloud mirror syncs projects, items, and explicit shares. It is not yet a multi-user
account system, encrypted end-to-end sync, or conflict-resolution engine. Concurrent
editing from multiple machines is not supported. Search embeddings remain local and
are rebuilt from cloud-synced text on startup.

### MCP client config (Windows)

```json
{
  "mcpServers": {
    "contextbridge": {
      "command": "C:\\path\\to\\contextbridge\\.venv\\Scripts\\python.exe",
      "args": ["-m", "contextbridge.server"],
      "env": {
        "CONTEXTBRIDGE_STORAGE": "cloud",
        "CONTEXTBRIDGE_SUPABASE_URL": "https://YOUR-PROJECT.supabase.co",
        "CONTEXTBRIDGE_SUPABASE_SERVICE_KEY": "YOUR_SERVICE_ROLE_KEY"
      }
    }
  }
}
```

Prefer setting secrets in the Windows user environment rather than copying them into
an AI client's config file. The `.env` loader is used by the supplied PowerShell
launchers; MCP clients that start Python directly need the environment variables
set in Windows or in their client configuration.

## ContextBridge 2.1: cross-app activity and terminal capture

The Windows build now has three capture paths:

1. **Chrome/Edge extension:** when enabled, it records page title, domain and URL path on navigation. It strips query strings and fragments, skips a small list of sensitive domains, and does not capture page text automatically. Use the extension popup to save selected text or notes explicitly.
2. **Windows foreground-app agent:** records the process name when the foreground application changes. It does not read window text, keystrokes, clipboard contents, screenshots or app documents.
3. **PowerShell terminal integration:** records accepted command text plus the current working directory. It skips commands that look like they contain credentials, long commands, and common history/file-dump commands. It does not capture command output. A heuristic filter is not a guarantee, so avoid typing secrets directly into commands while capture is enabled.

### Enable browser capture

Reload the `extension` folder from `chrome://extensions` or `edge://extensions`. Open its popup, select the project, and leave **Automatically capture page metadata** enabled. Disable it whenever you want to pause browser metadata capture. Selected text is only saved when you press **Save discovery**.

### Enable PowerShell terminal capture

From the extracted project directory, run:

```powershell
.\install-terminal.ps1
```

Restart PowerShell, then set your active project ID (shown in the dashboard):

```powershell
$env:CONTEXTBRIDGE_PROJECT = "project_id_here"
```

Commands entered after this are sent to the local ContextBridge dashboard API. This applies to PowerShell sessions where the profile integration is loaded. It does not automatically capture WSL, Git Bash, CMD, remote SSH terminals, or other shell applications.

### Enable Windows foreground-app metadata

In a PowerShell window inside the project directory:

```powershell
$env:CONTEXTBRIDGE_PROJECT = "project_id_here"
.\run-agent.ps1
```

The agent records a new activity item when the foreground process changes. Keep this terminal running while you want app-switch metadata capture. Stop with Ctrl+C.

### Capture boundary

This is consent-based, local-agent capture, not an invisible universal recorder. Windows app identity is captured automatically while the agent runs; browser metadata is captured by the extension; terminal commands are captured by the PowerShell profile. Full content from arbitrary desktop apps is not collected. For those apps, use an explicit save/import action or a dedicated connector. The local API currently binds to `127.0.0.1`; it is intended for local integrations, not direct public Internet exposure.

## Universal Windows capture (2.2, superseded by the capture companion above)

The Windows companion can capture a text selection from almost any desktop app, not only
browser tabs or PowerShell. Start the dashboard first, set the active project ID, then run:

```powershell
$env:CONTEXTBRIDGE_PROJECT = "YOUR_PROJECT_ID"
.\\run-universal.ps1
```

Select text in an app and press **Win+Shift+C**. ContextBridge sends a one-shot copy command,
saves the selected text with the foreground app/process as its source, and restores the previous
plain-text clipboard content. No content is read until the shortcut is pressed. It does not record
keystrokes, screenshots, audio, or clipboard history. Press Ctrl+C in the companion terminal to stop.

This is a universal *user-triggered* capture path, not universal automatic app access. It works
where the app exposes selectable text through the normal Windows copy operation. Protected fields,
some remote/virtualized apps, canvas-rendered text, and apps that block copying may not provide text.
For automatic structured context, use an app-specific connector/API or an MCP-capable client.

The browser extension continues to capture page metadata automatically when enabled and selected
text/notes explicitly. PowerShell command capture remains separate. The Windows foreground agent
records process changes only. Each capture path uses the same project-scoped store and local API.


## ContextBridge 2.4: opt-in automatic browser capture

The browser extension now supports three independent capture modes, configured from its popup:

- **Page visits:** page title, hostname, and URL path metadata.
- **Page content:** readable article/main text from ordinary websites.
- **AI conversations:** visible conversation text from ChatGPT, Claude, Gemini, and Perplexity.

Content capture is **off by default**. Enable only the modes you want, select a project, and keep the local dashboard running. Capture is performed by a browser content script after page load and as the visible page changes. Existing page metadata capture remains independently configurable.

The extension excludes a list of sensitive account, email, payment, password-manager, and banking domains. It does not read passwords, form values, editable fields, keystrokes, clipboard contents, screenshots, or hidden network/API traffic. Browser pages that restrict extension access, change their DOM, or render content in inaccessible frames may not be captured. AI conversation capture stores visible text, so do not enable it on conversations containing secrets or information you do not want saved.

This is automatic capture inside supported browser pages, not a universal OS-level reader. Native desktop apps still require app-specific integrations or user-triggered capture.


## ContextBridge 2.5 reliability improvements

- Automatic browser capture now avoids common authentication, payment, password-manager and account-security pages.
- The browser observer is installed once per page and retries after a temporary local-dashboard failure.
- Repeated identical captures are deduplicated in SQLite, preventing a stream of duplicate memories from DOM updates.
- Browser capture remains opt-in by category: page visits, ordinary page content, and AI conversations are separate controls.
- The local dashboard remains bound to loopback (`127.0.0.1`); automatic capture is sent to the local service.

### Recommended operating setup

1. Start the dashboard with `\.\run-dashboard.ps1`.
2. Open the browser extension popup and select the project for the current workstream.
3. Turn on only the capture categories you want.
4. Keep the extension installed and the dashboard running.
5. Review captured items in the dashboard and delete irrelevant items there.

Automatic extraction is best-effort because websites change their DOM and some content is virtualized or inaccessible. It captures readable page text, not hidden app state. Native desktop applications still need an app integration, supported API, or explicit OS-level capture action.
