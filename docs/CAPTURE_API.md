# Capture API and Chrome extension

ContextBridge captures context in three ways:

1. **The browser extension** sends web pages, YouTube videos, AI chats, selections and notes to the local/self-hosted HTTP API.
2. **Importers** read exported ChatGPT and Claude conversations (`contextbridge import-chatgpt` / `import-claude`).
3. **Direct API / CLI / MCP calls** send explicit memory items or raw capture events to the same pipeline.

Everything goes through `contextbridge/pipeline.py`. Raw captures are preserved in `capture_events`; curated memory items are created in `items`. A capture can be accepted, deduplicated, filed into a project, filtered, or parked in the review inbox. Nothing is silently guessed into a project.

The local server is the same one that serves the dashboard:

```bash
contextbridge serve --host 127.0.0.1 --port 8765
```

Open `http://127.0.0.1:8765` for the dashboard and use the same origin as the extension's **API base URL**. The server also runs a background worker every 5 seconds (`CONTEXTBRIDGE_WORKER_INTERVAL`) that retries pending/failed events.

---

## 1. Install the extension (unpacked, developer mode)

The extension is a Manifest V3 Chrome/Chromium extension in `extension/` and needs no build step or package install.

**Chrome / Edge / Brave:**

1. Open `chrome://extensions` (or `edge://extensions`).
2. Turn on **Developer mode**.
3. Click **Load unpacked** and select the `extension/` folder in this repository.
4. Pin **ContextBridge Capture** from the toolbar puzzle menu.
5. Open the extension **Settings** page (or right-click the icon → Options):
   - **API base URL**: `http://127.0.0.1:8765` locally, or your SSH-tunnel/direct URL for a hosted instance (see `docs/AWS_DEPLOYMENT.md`).
   - **API token**: optional locally, required when the server has a token (the hosted AWS setup always generates one). The token is stored only in `chrome.storage.local` in this browser profile.
   - Click **Save & test connection**. The status should read Connected.
6. Open the contextbridge dashboard → **Privacy/Settings** → **API token** to generate/rotate a token, or use `contextbridge token --rotate`. Paste it into the extension Settings. Tokens are shown in full only once.

The popup shows the connection state, an **Auto-capture on / Capture paused** toggle, a **Manual saves go to** project selector, buttons to capture the active page / video / conversation and save the current selection, and a note form with an optional kind. Notes and selections are explicit saves; they work while automatic capture is paused.

> Tested: extension logic and manifest with `node --test extension/tests/` (17 tests, no browser required). Real-browser unpacked-extension end-to-end testing has **not** been run in this environment; load it manually and check the popup before relying on it for a live demo.

### Permissions and why they are requested

| Permission | Why |
| --- | --- |
| `storage` | Save settings, the retry queue and last capture outcome in this browser profile |
| `alarms` | Run the once-per-minute retry alarm for queued captures |
| `activeTab` | Identify the active tab for manual capture/selections when the popup is open |
| `contextMenus` | Right-click "Save selection to ContextBridge" |
| `host_permissions` `http://*/*`, `https://*/*` | Let the extension read ordinary web pages and send to a local or self-hosted API base |
| Content script on `http(s)://*/*` | Run the generic web, YouTube and AI-chat adapters on web pages |

The extension has no remote code, no inline scripts, no analytics and no third-party network calls. It only sends to the configured API base URL. Extension pages and content scripts are separated: content scripts can only ask for public config, capture, selection, toast, and config-change notifications; privileged messages (changing settings, flushing the queue, opening the dashboard) are accepted only from the extension's own pages.

---

## 2. Capture policy and privacy

Automatic capture is controlled at **two layers**:

- **Extension** (this browser): pause toggle, per-source switches (web / YouTube / AI chats), excluded domains, minimum dwell and scroll depth, secret redaction.
- **Server** (the database): `capture_paused`, per-source switches (`web`, `youtube`, `ai_chat`, `manual`), excluded domains (subdomains included), and secret redaction. The server enforces its policy on every API capture, so an old or modified extension cannot bypass it.

What each layer does:

- **Automatic captures** are rejected (and not stored at all) when capture is paused, the source category is off, or the URL is on a sensitive or excluded site.
- **Manual explicit captures** (`note`, `selection`, and popup page capture with the manual marker) bypass pause, per-source switches and domain exclusions, while still refusing sign-in/payment/password-manager/sensitive-path URLs. Manual notes on sensitive pages omit the URL and page context; the note text itself is still saved.
- **Sensitive sites are always refused** even for manual page-content captures. The sensitive list lives in `contextbridge/privacy.py` and the matching extension list in `extension/lib.js`: sign-in/account/security pages, webmail, payment/banking/wallet hosts, password managers, login/checkout/password/2FA/transfer paths, `file:`/`javascript:`/extension/local hosts, and local/private addresses. These checks apply to page-content captures regardless of pause state.
- **Secrets are redacted before storage** (extension and server, when `redact_secrets` is on): API keys/cloud keys, bearer tokens, private key blocks, password assignments, and Luhn-valid card numbers become `[REDACTED]`. Redaction covers title, content, metadata and context.
- **Form fields are never read.** The page extractor reads visible text from article/main content and visible conversation/turn elements; password inputs, form controls, `contenteditable` boxes and hidden elements are excluded.
- **Empty or rejected captures are not stored.** Expected rejections return `accepted: false` with a reason; the raw history table does not grow.

Settings defaults (stored in SQLite `settings`, editable in the CLI, dashboard, or `PATCH /api/settings`):

```json
{
  "capture_paused": false,
  "sources": {"web": true, "youtube": true, "ai_chat": true, "manual": true},
  "excluded_domains": [],
  "redact_secrets": true,
  "auto_assign_threshold": 0.34,
  "auto_assign_margin": 0.06,
  "relevance_threshold": 0.33
}
```

CLI equivalents: `contextbridge pause|resume`, `contextbridge source web off`, `contextbridge exclude bank.example.com`, `contextbridge settings --excluded a.com,b.com`, `contextbridge settings --reset`.

**Deletion and export** are first-class:

- `DELETE /api/items/<id>` / `contextbridge delete-item <id>` removes a curated item and cascades its relations/item-sources/shares.
- `DELETE /api/events/<id>` / `contextbridge delete-event <id>` removes a raw capture; by default derived items are deleted too (`?delete_items=0` / `--keep-items` keeps them).
- `DELETE /api/projects/<id>` / `contextbridge delete-project <name>` removes a project with its items and shares.
- `GET /api/export`, `GET /api/projects/<id>/export`, `contextbridge export --project ... --output ...` export JSON (`format`, `version`, `exported_at`, `scope`, `projects`, `items`, `item_sources`, `relations`, `shares`, `events`, `feedback`, `settings`). API token hashes are never exported.

---

## 3. Extension adapters

Adapters are chosen per page in this order: **AI chat** (ChatGPT, Claude, Gemini) → **YouTube** → **generic web**.

### Generic web pages

- Watches visible text in article/main-like roots (`article`, `main`, `[role=main]`, `#content`, `.post-content`, `.entry-content`, `.article-content`, `.markdown-body`, article body).
- Automatic capture waits for the configured **minimum dwell** (default 4000 ms). Long pages also wait for **scroll depth** (default 60%). Recent activity and reading time matter; navigation is ignored.
- Sends `source: "chrome-extension"`, `source_kind: "web_page"`, canonical URL (tracking query parameters, credential-looking query parameters and fragments removed), title, description, visible text and word count.
- Manual **Capture page** in the popup bypasses dwell/scroll and is marked explicit.

### YouTube

- Recognised on YouTube watch/shorts URLs; canonical URL is `https://www.youtube.com/watch?v=<id>`.
- Captures video title, channel, description, current timestamp, a timestamped URL (`...&t=<seconds>s`), and metadata fields `video_id`, `segments`, `transcript_available`, `current_time`, `timestamp_url`.
- **Transcript limitation (honest):** the adapter does not call any unofficial transcript API. It reads the transcript segments currently rendered in YouTube's transcript panel (`ytd-transcript-segment-renderer` and fallbacks). The popup's **With transcript** button first tries to expand the description and click the "Show transcript" control, then waits briefly and captures whatever segments are visible. Long videos may virtualise the panel, so only rendered segments are captured. If no transcript panel/segments are found, the video description and title are captured instead and metadata records `transcript_state: "transcript_unavailable"`.
- Captures `source: "youtube"`, `source_kind: "youtube_video"`. When transcript segments exist the server builds content from them; otherwise it uses the description/channel fallback sent as `content`.
- YouTube UI changes can break selectors; the fallback always keeps title/description/URL.

### AI chats (ChatGPT, Claude, Gemini)

- Visible conversation turns are collected with best-effort DOM selectors:
  - ChatGPT: `[data-message-author-role]` (role + message text), with fallbacks.
  - Claude: `[data-testid="user-message"]`, `[data-testid="assistant-message"]`, `.font-claude-response`, etc.
  - Gemini: `user-query`, `model-response`.
- Sends `source: "chatgpt" | "claude" | "gemini"`, `source_kind: "ai_conversation"`, `metadata.turns` (role + text, bounded to 80 turns / 8000 chars per turn), `conversation_id`, and a timestamp.
- Server-side extraction: **user turns** can produce confirmed decisions/findings; **assistant turns** are stored as `ai_suggestion` (never `confirmed_decision`), so an AI proposal cannot silently supersede an authoritative decision. Corrections and conflicts become `contradicts` relations.
- **DOM adapters are best-effort** and will need selector maintenance when ChatGPT/Claude/Gemini change their markup. For durable bulk history, prefer the official data exports via the importers below.

### Selections and notes

- **Save selection** sends `source_kind: "selection"`, the selected text (up to 8000 chars), page URL/title, and tags `["selection"]`. The right-click context menu does the same on a selection.
- **Save note** sends `source_kind: "note"`, the note body (up to 12000 chars), optional title, optional `metadata.item_kind` (note/decision/constraint/requirement/finding/question/implementation/idea) and tags. If the current page is a sensitive site, the note omits the page URL/title rather than refusing the note.
- Both are explicit: they bypass pause/source switches/domain exclusions. Selections carry the page URL; notes also carry context fields.

### Offline queue and retries

- Failed sends (server offline, timeout, 401) are queued in `chrome.storage.local` under `cb_queue`, capped at **30** entries, deduplicated by `CB.contentSignature`.
- The queue retries every minute via `chrome.alarms`; backoff delays are `[30s, 2m, 10m, 30m, 2h]`, with a maximum of 6 attempts. The popup and options page also have **Retry queued** / **Retry queued captures now** buttons.
- A stale queued copy of a capture is removed when the same capture succeeds directly.
- Popup badge: `||` orange when paused, `!` red when the API token is missing/rejected, a count in amber when captures are queued.
- `cb_last` stores the last capture outcome so the popup/options can show it.

### Extension payload shapes

All payloads are JSON objects sent to `POST /api/capture/events`:

```jsonc
// Web page
{
  "source": "chrome-extension",
  "source_kind": "web_page",
  "url": "https://docs.example.com/guide",
  "title": "Guide title",
  "content": "Visible article text...",
  "metadata": {"source_app": "docs.example.com", "word_count": 900, "captured_via": "contextbridge-extension"},
  "context": {"host": "docs.example.com", "path": "/guide", "adapter": "generic"},
  "occurred_at": "2026-12-23T10:00:00Z"
}

// Selection / note
{
  "source": "chrome-extension",
  "source_kind": "selection",          // or "note"
  "url": "https://example.com/page",
  "title": "Selected quote",
  "content": "Selected text or note body",
  "metadata": {"tags": ["selection"], "item_kind": "decision"},
  "occurred_at": "..."
}

// YouTube
{
  "source": "youtube",
  "source_kind": "youtube_video",
  "url": "https://www.youtube.com/watch?v=VIDEOID",
  "title": "Video title",
  "content": "Fallback description if no transcript segments exist",
  "metadata": {
    "source_app": "youtube",
    "video_id": "VIDEOID",
    "channel": "Channel",
    "description": "...",
    "segments": [{"t": 12, "time": "0:12", "text": "..."}],
    "transcript_available": true,
    "current_time": 42,
    "current_time_label": "0:42",
    "timestamp_url": "https://www.youtube.com/watch?v=VIDEOID&t=42s"
  },
  "occurred_at": "..."
}

// AI conversation
{
  "source": "chatgpt",                 // or "claude" | "gemini"
  "source_kind": "ai_conversation",
  "url": "https://chatgpt.com/c/abc",
  "title": "Conversation title",
  "metadata": {
    "source_app": "chatgpt",
    "turns": [{"role": "user", "text": "..."}, {"role": "assistant", "text": "..."}],
    "turn_count": 2,
    "conversation_id": "abc"
  },
  "occurred_at": "..."
}
```

Manual captures from the extension also carry `metadata.manual_capture: true` and `context.manual: true`.

---

## 4. Manual capture API

### `POST /api/capture/events`

Accepts **one JSON object per request** (not a JSON array) with `Content-Type: application/json`.

| Field | Type | Notes |
| --- | --- | --- |
| `source` | string | e.g. `chrome-extension`, `youtube`, `chatgpt`, `claude`, `gemini`, `manual`, `mcp`, `api` |
| `source_kind` | string | `web_page`, `selection`, `note`, `youtube_video`, `ai_conversation`, `page_visit`, `visit`, `activity`, `app_activity`; aliases normalised (e.g. `ai_chat` → `ai_conversation`, `manual` → `note`) |
| `url` | string | optional; sensitive/excluded URLs are checked server-side |
| `title` | string | optional; derived from first content line when missing |
| `content` | string | text for web/selection/note; for conversations/transcripts the server can build text from `metadata.turns` / `segments` / `transcript` |
| `metadata` | object | `turns`, `segments`, `transcript`, `item_kind`, `item_status`, `tags`, `source_app`, `manual_capture`, ... |
| `context` | object | adapter/host/path/etc. |
| `occurred_at`, `captured_at` | ISO-8601 string | optional; defaults to now (UTC) |
| `requested_project_id` | string | optional project id or name; explicit assignment bypasses the auto-classifier |
| `manual` | boolean | optional explicit-capture marker (same as `metadata.manual_capture`) |
| `source_app` | string | optional alias copied into `metadata.source_app` |

Response `201` (new accepted) or `200` (duplicate or rejected):

```json
{
  "accepted": true,
  "duplicate": false,
  "reason": "assigned to Apollo (confidence 0.62); relevance 0.71; 1 created, 0 corroborated",
  "event": { "...": "full capture event row, including status, project_id, confidence, relevance, item_ids" },
  "items": [ { "...": "curated item dicts created/corroborated by this event" } ],
  "status": "processed"
}
```

Possible outcomes:

| Outcome | `accepted` | `event` | `status` | Meaning |
| --- | --- | --- | --- | --- |
| Filed into project | `true` | object | `processed` | Classified (or explicit), relevant, curated items extracted |
| Needs review | `true` | object | `needs_review` | Low confidence: raw event stored with `metadata.suggested_project` and `metadata.classification_scores`, no items; appears in inbox |
| Filtered (low value) | `true` | object | `filtered` | Assigned but low-value/short source below relevance threshold; raw event kept, no items |
| Duplicate | `true` | existing object, `duplicate: true` | existing status | Same fingerprint already recorded; no new row |
| Rejected | `false` | `null` | `rejected` | Paused, source disabled, blocked URL, or empty; **not stored** |
| Failed | `true` | object | `failed` | Processing error; `attempts`/`error` recorded, retried later up to 3 attempts |

Example (PowerShell; use `curl` on bash/macOS/Linux):

```powershell
$body = @{
  source = "chrome-extension"
  source_kind = "note"
  title = "Rate limit decision"
  content = "We decided the API gateway rate limit is 60 requests per minute per key."
  metadata = @{ item_kind = "decision" }
  requested_project_id = "Apollo"
} | ConvertTo-Json
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8765/api/capture/events `
  -ContentType "application/json" -Body $body
```

```bash
curl -s http://127.0.0.1:8765/api/capture/events \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer $CB_TOKEN" \
  -d '{"source":"chrome-extension","source_kind":"note","title":"Rate limit decision","content":"We decided the API gateway rate limit is 60 requests per minute per key.","requested_project_id":"Apollo"}'
```

### How the pipeline processes a capture

1. **Policy check** — automatic captures: pause, source switch, URL privacy/excluded domain. Manual captures: sensitive/invalid-scheme URLs only.
2. **Secret redaction** — title, content, metadata and context; redaction count is stored in `metadata.redactions`.
3. **Empty check** — must have content or title or `turns`/`segments`/`transcript`.
4. **Fingerprint dedupe** — SHA-256 of source kind, source, canonical URL, lowercased title, content hash, requested project id and (for conversations) turns signature. Page visits and activity are bucketed per day; real captures and conversations dedupe forever until content changes. Duplicate returns the existing event and its items.
5. **Raw event** stored in `capture_events` with status `pending`.
6. **Classification**: explicit `requested_project_id` wins (confidence/relevance 1.0); otherwise a project classifier scores each eligible project (auto-capture on + allowed source category + matching project keywords; embeddings, lexical overlap, feedback history, domain history, event/profile vectors). If the best score is below `auto_assign_threshold` or the margin to the runner-up is below `auto_assign_margin`, the event goes to **inbox** (`needs_review`) with `metadata.suggested_project` and `metadata.classification_scores`.
7. **Relevance filter**: low-value sources (`page_visit`/`visit`/`activity`/`app_activity`, or content under 80 chars without turns/segments/transcript) below `relevance_threshold` are stored as `filtered` with no items.
8. **Extraction**: up to 6 candidate memories are extracted with kind and status:
   - `decision`, `constraint`, `requirement`, `finding`, `question`, `implementation`, `idea`, `note`, `activity`.
   - Statuses: `confirmed_decision`, `constraint`, `requirement`, `sourced_finding`, `verified_discovery`, `completed_implementation`, `unresolved_question`, `possible_idea`, `ai_suggestion`, `user_note`, `activity`. Assistant chat turns become `ai_suggestion`; user statements and explicit notes can be authoritative.
9. **Curation** (all inside the target project): exact/near duplicates corroborate an existing item (adds an `item_sources` provenance row and records the new event; no duplicate item); contradictions create `contradicts` relations; an authoritative newer statement can supersede an older authoritative item (`superseded_by` set, old item kept in history); an `ai_suggestion` never supersedes anything. Relations: `duplicate`, `contradicts`, `supersedes`, `related`, `refines`, `supports`.
10. **Event update** — status `processed`, project_id, relevance, confidence, classification_reason, processed_at, item_ids, attempts.

Inbox review (`POST /api/inbox/<id>/classify` or `POST /api/events/<id>/classify`, body `{"project": "Apollo"}` or `{"dismiss": true}`): filing regenerates curated items in the target project and records `classification_feedback` (unless `learn: false`) so similar future captures lean toward that project; dismissing marks the event `filtered` with `corrected: true` and records no feedback row. `POST /api/events/<id>/reprocess` re-runs classification and curation for an event (useful after changing project keywords/settings).

### Importers

`POST /api/import/chatgpt` and `POST /api/import/claude` accept either the export JSON body itself, a wrapper (`{"conversations": [...]}`, `{"chats": [...]}`, `{"items": [...]}`, `{"data": {"conversations": [...]}}`), or `{"content": "<export JSON string>", "process": true, "limit": 100}` / `{"json": "..."}`. A single conversation object is also accepted. Imports run the same pipeline and are subject to pause/source policy (AI chat source). Duplicates count as imported and are listed in the summary with `duplicate: true`; they create no new raw event or items.

CLI:

```bash
contextbridge import-chatgpt conversations.json --limit 50 --no-process --verbose
contextbridge import-claude conversations.json --verbose
```

`--no-process` stores raw events as `pending`; run `contextbridge process` later (or let the server worker process them).

---

## 5. HTTP API reference

Base URL: `http://127.0.0.1:8765`. JSON in/out.

### Authentication and request hardening

- When the server has an API token — via env `CONTEXTBRIDGE_API_TOKEN` (takes precedence) or hashed `api_token_hash` stored in `settings` — or when `CONTEXTBRIDGE_REQUIRE_TOKEN=1`, every `/api/*` route except `/api/health` requires either `Authorization: Bearer <token>` or `X-ContextBridge-Token: <token>`. Token comparison uses `hmac.compare_digest`. Stored tokens are SHA-256 hashes; the plaintext is never stored.
- `GET /api/health` and static dashboard files (`/`, `/index.html`, `/static/*`) are unauthenticated.
- `contextbridge serve` refuses to bind a non-loopback host without a configured token/env-auth unless `CONTEXTBRIDGE_ALLOW_INSECURE=1` is set.
- **CORS / origin checks**: browser requests with an `Origin` header must come from allowed origins: `chrome-extension://`, `moz-extension://`, `safari-web-extension://`, loopback hosts (`localhost`, `127.0.0.1`, `::1`), the same Host, or values in `CONTEXTBRIDGE_ALLOWED_ORIGINS` / `CONTEXTBRIDGE_PUBLIC_ORIGIN` (comma-separated). Disallowed origins get 403. `Sec-Fetch-Mode: no-cors` is rejected on mutating requests. `OPTIONS` preflight returns CORS headers for allowed origins.
- **Body rules**: requests with a body must use `Content-Type: application/json` (otherwise 415), max body size 32 MB (`CONTEXTBRIDGE_MAX_BODY`, bytes), invalid JSON → 400.
- Static assets set `X-Content-Type-Options: nosniff`; JSON responses use `Cache-Control: no-store`.
- The dashboard stores the token in browser `localStorage` (key `cb_token`) after you paste it on the unlock/settings screen; the extension stores it in `chrome.storage.local`.

Token management:

- Dashboard → Privacy/Settings → **Generate / rotate token** (shown once), **Clear stored token**, **Use in this browser**.
- CLI: `contextbridge token` (status/source), `contextbridge token --rotate`, `contextbridge token --set <token>` (min 8 chars), `contextbridge token --clear`.
- API: `POST /api/settings/token/rotate` → `201 {"token": "...", "note": "..."}`; `DELETE /api/settings/token` clears the stored hash. With `CONTEXTBRIDGE_API_TOKEN` set, env auth takes precedence and the stored token cannot be used.

### Endpoints

#### Health, state, settings

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/api/health` | `{"ok": true, "service": "contextbridge", "auth_required": bool, "version": 1}` (no auth) |
| `GET` | `/api/state` | Dashboard bootstrap: `projects`, `stats`, `shares`, `recent`, `inbox`, `settings`, `has_token` |
| `GET` | `/api/settings` | Settings plus `api_token_set` and `token_source` (`env` / `stored` / `none`); never exposes `api_token_hash` |
| `PATCH` | `/api/settings` | Partial settings update (keys from the defaults list above; booleans/domains/thresholds validated) |
| `POST` | `/api/settings/token/rotate` | Generate and store a new token; returns it once |
| `DELETE` | `/api/settings/token` | Clear the stored token hash |
| `GET` | `/api/stats` | Counts and embedder info (`contextbridge stats` equivalent) |
| `GET` | `/api/export` | Export all data as JSON (`?project=<name-or-id>` scopes to one project) |

#### Projects and memory

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/api/projects` | List projects with item counts/shares |
| `POST` | `/api/projects` | Create project: `{name, description?, keywords?, auto_capture?, allowed_sources?}` → 201 |
| `GET` | `/api/projects/<id-or-name>` | Project items (`include_shared=1` default, `include_superseded=0` default; query flags accept `0/false/1/true/yes`) |
| `PATCH` | `/api/projects/<id-or-name>` | Update `name`, `description`, `keywords`, `auto_capture`, `allowed_sources` (unknown fields → 400) |
| `DELETE` | `/api/projects/<id-or-name>` | Delete project with its items/shares; returns deletion summary |
| `GET` | `/api/projects/<id-or-name>/items` | All project items including superseded |
| `GET` | `/api/projects/<id-or-name>/status` | Status summary: counts, confirmed decisions, questions, ideas, AI suggestions, conflicts, recent, keyword suggestions |
| `POST` | `/api/projects/<id-or-name>/items` | Manual save: `{title, body, kind?, tags?, status?, url?, occurred_at?}` → 201 item |
| `GET` | `/api/projects/<id-or-name>/relations` | Project relations |
| `GET` | `/api/projects/<id-or-name>/export` | Project-scoped export |
| `GET` | `/api/items/<id>` | Item detail: `item`, `sources` (event provenance), `relations`, `shares` |
| `PATCH` | `/api/items/<id>` | Update item fields accepted by `Store.update_item` (e.g. title/body/kind/status/tags/confidence); 404 if missing |
| `DELETE` | `/api/items/<id>` | Delete curated item (cascades relations, provenance links, shares) |
| `GET` | `/api/search?project=&q=&limit=&kinds=&statuses=&include_superseded=` | Search inside one project (project isolation in SQL before scoring) |
| `POST` | `/api/search` | JSON variant: `{project, q, limit?}` |

Example manual save (dashboard-equivalent):

```bash
curl -s http://127.0.0.1:8765/api/projects/Apollo/items \
  -H "Content-Type: application/json" \
  -d '{"title":"Pool capped at 20 connections","body":"We decided the Postgres pool is capped at 20 per pod.","kind":"decision","tags":"database,capacity"}'
```

#### Capture events and inbox

| Method | Path | Purpose |
| --- | --- | --- |
| `POST` | `/api/capture/events` | Ingest one capture object (section 4) |
| `GET` | `/api/inbox?limit=50` | Low-confidence events awaiting review (brief form) |
| `GET` | `/api/events?limit=50&offset=0&status=&project=` | Raw capture events; `status=all` means no status filter |
| `GET` | `/api/events/<id>` | Full event plus its `items` (with sources/relations) |
| `POST` | `/api/events/<id>/reprocess` | Reclassify/re-curate one event |
| `POST` | `/api/events/<id>/classify` | File/dismiss: `{project?, dismiss?, learn?, note?}` |
| `POST` | `/api/inbox/<id>/classify` | Same as above (alias) |
| `POST` | `/api/process` | Process pending/failed events: `{limit?}` → `{"processed": [{event_id, status, items, reason}]}` |
| `DELETE` | `/api/events/<id>?delete_items=0` | Delete raw event; derived items deleted unless `delete_items` is explicitly false/0/no |
| `POST` | `/api/import/chatgpt` | Import ChatGPT export JSON |
| `POST` | `/api/import/claude` | Import Claude export JSON |

#### Sharing, relations

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/api/shares` | List every explicit share |
| `POST` | `/api/shares` | `{item_id, to_project, note?}` → 201 share |
| `POST` | `/api/unshare` | `{item_id, to_project?}` (omit target to remove all shares of that item) |
| `POST` | `/api/items/<id>/unshare` | Same as unshare for a specific item |
| `DELETE` | `/api/shares?item_id=&to_project=` | Same as unshare (DELETE form) |
| `GET` | `/api/relations?project=&item=&relation=` | List relations, optionally filtered |
| `POST` | `/api/relations` | `{from_item_id, to_item_id, relation?, confidence?, note?}` → 201; both items must be in the same project |

Sharing never copies an item: the share row makes the original item visible in the target project's search/pack results, labelled `shared from <origin project>`. Sharing is explicit and one-directional; unsharing removes visibility immediately. Project isolation is enforced in the SQL that builds search candidates before any scoring.

### Error responses

```json
{"error": "message"}
```

Common statuses: `400` validation/unknown field/invalid JSON/unknown project, `401 unauthorized` (with `WWW-Authenticate: Bearer`), `403` origin/cross-origin form rejected, `404 not found`, `405 method not allowed`, `413 request body too large`, `415 Content-Type must be application/json`, `500` unexpected error with type/message.

---

## 6. Extension configuration reference

Options stored in `chrome.storage.local` (normalised camelCase):

| Option | Default | Meaning |
| --- | --- | --- |
| `apiBase` | `http://127.0.0.1:8765` | API base URL; trailing slash removed, `http://` added if scheme missing |
| `token` | empty | Bearer token sent as `Authorization: Bearer ...` and `X-ContextBridge-Token` |
| `paused` | `false` | Pause automatic capture in this browser; manual saves still work |
| `captureWeb` | `true` | Automatic web-page capture |
| `captureYouTube` | `true` | Automatic YouTube capture |
| `captureAiChat` | `true` | Automatic AI-chat capture |
| `excludedDomains` | `[]` | Domains (and subdomains) never captured automatically |
| `redactSecrets` | `true` | Redact credential-shaped strings before sending |
| `minDwellMs` | `4000` | Minimum dwell before automatic page capture (0–60000) |
| `minScrollPercent` | `60` | Scroll depth needed for long pages (`0–100`) |
| `maxContentChars` | `60000` | Maximum page characters sent (1000–100000) |

The extension's retry queue and last outcome are stored under `cb_queue` and `cb_last`; settings under `cb_config`. Nothing else is stored locally.

---

## 7. Local smoke test without a browser

You can exercise the capture API with plain HTTP before loading the extension:

```bash
contextbridge new-project "Apollo" -d "Backend API" --keywords "postgres, database, connection pool"
contextbridge serve
```

Then send a manual page capture (PowerShell example in section 4) or use the dashboard's **Capture** screen. View raw events and inbox:

```bash
contextbridge events --limit 10
contextbridge inbox
contextbridge status
```

Or run the automated API tests:

```bash
$env:CONTEXTBRIDGE_EMBEDDER="hash"; python -m unittest tests.test_api -v
node --test extension/tests/
```
