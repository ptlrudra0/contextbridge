# Implementation status

This file records what was built in each phase, which tests back it, and what is deliberately
limited or not yet verified live. All phases are implemented and committed on `main`.

## At a glance

| Area | Status | Evidence |
| --- | --- | --- |
| Core store + project isolation | Complete, preserved | `contextbridge/store.py`, `tests/test_core.py` (13 tests) |
| Capture events pipeline + intelligence/curation | Complete | `contextbridge/pipeline.py`, `classify.py`, `extract.py`, `relations.py`, `relevance.py`, `privacy.py`, `tests/test_intelligence.py` (33) |
| Chrome MV3 extension (web, YouTube, AI chats, selection, notes, queue) | Implemented; logic tested; no real-browser E2E run | `extension/`, `extension/tests/*.mjs` (17 Node tests) |
| ChatGPT / Claude export importers | Complete | `contextbridge/importers.py`, `tests/test_importers.py` (16) |
| Dashboard + HTTP capture API + token/CORS hardening | Complete; browser smoke script available | `contextbridge/dashboard.py`, `static/`, `tests/test_api.py` (10) |
| CLI | Complete | `contextbridge/cli.py`, `tests/test_cli.py` (8) |
| MCP server (15 tools, 5 resources, 2 prompts) | Complete; verified over real stdio with official SDK; GUI clients not automated | `contextbridge/server.py`, `tests/test_mcp.py` (2 end-to-end tests) |
| S3 snapshot sync | Complete; tested against local S3 stub | `contextbridge/s3sync.py`, `tests/test_s3sync.py` (5) |
| Bedrock embeddings + AWS deploy script/template | Implemented; offline tests only; **no live AWS run** | `contextbridge/embeddings.py`, `deploy/aws/`, `tests/test_cloud.py` (15) |
| Docs | Guides, landing page, screenshots and illustrated PDF | `README.md`, `docs/index.html`, `docs/CAPTURE_API.md`, `docs/MCP.md`, `docs/AWS_DEPLOYMENT.md`, PDF `docs/ContextBridge_Explained.pdf` |
| Tests | **102 Python tests + 17 Node tests** | `python -m unittest discover -s tests -v`, `node --test extension/tests/` |

---

## Phase 1 — Core architecture and capture events

Two layers in one SQLite database (existing databases migrate in place with additive
`ALTER TABLE` migrations; nothing is dropped):

- **Raw history:** `capture_events` stores every accepted capture with source, kind, URL, title,
  content, metadata, context, timestamps, requested/assigned project, status (`pending`,
  `processed`, `needs_review`, `filtered`, `duplicate`, `failed`), relevance, confidence,
  classification reason, a SHA-256 fingerprint, attempt count/error, processed time, derived item
  ids and correction flag. Raw events are never rewritten by curation.
- **Curated memory:** `items` keeps decisions, constraints, requirements, findings, questions,
  implementations, ideas, notes and activity with kind, status, tags, provenance, confidence and
  `superseded_by`.
- **Supporting tables:** `event_embeddings`, `item_sources` (provenance links back to events),
  `item_relations` (`duplicate`, `contradicts`, `supersedes`, `related`, `refines`, `supports`),
  `classification_feedback`, `settings` (including hashed API token).
- **Pipeline (`pipeline.py`):** policy check → secret redaction → empty check → fingerprint dedupe →
  store raw event → project classification → relevance filter → extraction → curation → event
  status update. Rejections (paused, source off, excluded/sensitive URLs, empty) are **not stored**.
  Manual/explicit captures bypass pause/source switches/domain exclusions but still refuse
  sensitive/sign-in/payment URLs. Failures retry up to 3 attempts.
- **Project classification (`classify.py`):** embeddings + lexical overlap + feedback history +
  domain history + event/profile similarity, with project policy filters (`auto_capture`,
  `allowed_sources`). Low-confidence or ambiguous captures go to the `needs_review` inbox with
  `metadata.suggested_project` and `metadata.classification_scores` instead of being guessed.
- **Feedback loop:** filing or dismissing an inbox capture records `classification_feedback` so
  similar future captures lean toward that project; dismissals keep the raw event as `filtered`.
- **Relevance (`relevance.py`):** low-value sources (page visits/activity or very short content
  without conversations/transcripts) below `relevance_threshold` are stored as `filtered` with no
  items; manual/explicit captures score 1.0.
- **Extraction (`extract.py`):** up to six candidate memories per event with kind/status; web page
  boilerplate filtered; YouTube segments turned into timestamp links; AI assistant turns marked
  `ai_suggestion`; user turns can be authoritative; manual saves preserve requested kind/status/tags.
- **Curation (`relations.py`):** near-duplicates corroborate the existing item (adds an
  `item_sources` row, no duplicate item); contradictions create `contradicts`; only newer,
  not-lower-confidence authoritative items supersede older ones (`superseded_by`, old item kept);
  `ai_suggestion` never supersedes and becomes `contradicts` instead. Relations are project-scoped
  and cascade on item delete.
- **Privacy (`privacy.py`):** sensitive-site and sensitive-path blocking, excluded domains with
  subdomain matching, tracking-parameter/fragment canonical URLs, secret detection/redaction
  (cloud/API keys, tokens, private keys, passwords, Luhn-valid cards).
- **Data rights:** export JSON (`format`, `version`, `exported_at`, `scope`, `projects`, `items`,
  `item_sources`, `relations`, `shares`, `events`, `feedback`, `settings`; token hashes never
  exported), delete item/event/project, unshare, settings reset that preserves the token.

Tests: `tests/test_intelligence.py` (privacy, extraction, settings/tokens, classification/inbox,
curation, YouTube/data rights, migrations, project status/packs).

## Phase 2 — Chrome MV3 extension

Location: `extension/` (load unpacked; no build step). Files: `manifest.json`, `lib.js`,
`adapters.js`, `content.js`, `background.js`, `popup.*`, `options.*`, icons, tests.

- Single content-script entry on `http(s)://*/*` loading `lib.js`, `adapters.js`, `content.js`
  (no double injection). Adapter priority: AI chat → YouTube → generic web.
- **Automatic capture policy enforced in extension and again on the server:** pause, per-source
  switches, excluded domains, dwell/scroll minimums for web pages, secret redaction, sensitive
  site/path refusal.
- **Popup:** connection health, auto-capture pause toggle, manual project selector, capture page /
  video (with transcript) / conversation, save selection, note form with optional kind.
- **Manual saves are explicit:** `capture()` adds `metadata.manual_capture: true` and
  `context.manual: true`; the server treats these (or category `manual`) as manual, bypassing pause,
  source switches and domain exclusions while still running `check_url(url, ())` and rejecting
  `sensitive_site` / `sensitive_page` / invalid/unsupported URLs. Sensitive page-content captures
  are always refused; manual notes on sensitive pages omit URL/page context.
- **Reliability:** queue in `chrome.storage.local` (`cb_queue`, max 30, deduplicated by content
  signature); `cb-retry` alarm every minute with backoff `[30s, 2m, 10m, 30m, 2h]`, max 6 attempts;
  `cb_last` last outcome; popup badge for paused/auth/queue. Extension pages only handle privileged
  messages; content scripts are restricted to public-config/capture/selection/toast messages.
- **Permissions:** `storage`, `alarms`, `activeTab`, `contextMenus`, host permissions for
  `http://*/*` and `https://*/*`; no remote code, analytics or third-party network calls.

Tests: `node --test extension/tests/` — 17 tests covering config/privacy/redaction, payload builders,
queue/retry logic, selectors, manifest validity/permissions, no inline scripts/remote code, and
JavaScript parsing. **Not run:** loading the unpacked extension in a real Chrome/Edge profile and
capturing live pages (see "Not yet verified live" below).

## Phase 3 — YouTube capture

- Adapter recognises watch/shorts pages; canonicalises to `https://www.youtube.com/watch?v=<id>`;
  builds `source: "youtube"`, `source_kind: "youtube_video"` with title, channel, description,
  `video_id`, current time, timestamped URL and segments.
- **Transcript policy:** no unofficial transcript API/network calls. The popup's "With transcript"
  action tries to open the transcript panel and reads only rendered
  `ytd-transcript-segment-renderer`-style segments; long videos may be virtualised, so only visible
  segments are captured. If no transcript is available, the description/title are captured with
  transcript metadata marked unavailable. YouTube markup changes can break selectors; the fallback
  still captures title/description/URL.
- Server extraction turns segments into timestamped findings; `timestamp_url` links back to the
  moment.

Tests: extension lib tests (transcript helpers/capture payload) and `tests/test_intelligence.py`
(`test_youtube_segments_have_timestamp_links`, `test_transcript_metadata_fallback`,
`test_youtube_end_to_end`). Live YouTube DOM behaviour was not tested in a real browser.

## Phase 4 — AI app integrations

- **Browser AI chats:** DOM adapters for ChatGPT, Claude and Gemini collect visible user/assistant
  turns into `source: chatgpt|claude|gemini`, `source_kind: "ai_conversation"` with `metadata.turns`.
  Assistant turns are curated as `ai_suggestion` and can never supersede authoritative items.
  DOM selectors are best-effort and need maintenance when providers change markup; this was not
  exercised against live logged-in chat pages in this environment.
- **Official conversation exports:** `import-chatgpt` / `import-claude` CLI commands and
  `POST /api/import/chatgpt` / `import/claude` read ChatGPT (`mapping` tree, `current_node`,
  flattened `messages` fallback), Claude (`chat_messages`) and generic exports (wrapper shapes
  `{conversations}`, `{chats}`, `{items}`, list, `{data:{conversations}}`). Inputs go through the
  same pipeline, honour pause/source settings, redact secrets, dedupe repeats, and support
  `--limit` / `--no-process` (store as pending for later processing).
- **Any MCP client** is covered in Phase 6; no bespoke plugin for a specific AI vendor is required.

Tests: `tests/test_importers.py` (16), API import endpoint test, extension payload tests.

## Phase 5 — Intelligence engine

Covered under Phase 1 modules. Additional behaviours verified:

- AI conversation with user decisions, questions, ideas and assistant suggestions produces distinct
  kinds/statuses; every item keeps provenance (`source_event_id`, `source_url`, `source_app`,
  `item_sources`); other projects see none of it.
- Inbox decision is remembered via feedback and changes future classification; dismissal marks the
  event `filtered` with corrected flag, preserving raw history.
- Newer conflicting decision supersedes older; older conflicting capture cannot override newer;
  AI suggestion conflicting with authoritative memory only creates `contradicts`.
- Fingerprint dedupe (including canonical URL/tracking-param stripping) and corroboration via
  `item_sources`.
- Contradictions/duplicates/relations are project-scoped and cascade when items are deleted.
- Manual duplicate save returns the existing item rather than creating a second one.
- Hybrid search supports kind/status/superseded filters with SQL isolation before scoring.
- Project policy (`auto_capture`, `allowed_sources`, keywords) and threshold settings alter
  outcomes; migration test confirms old databases upgrade in place; project status and context pack
  sections verified.

Limits: classification/extraction are heuristic (cue phrases, Luhn/card/key regexes, token overlap,
embedding similarity), English-centric; very sparse project keywords (e.g. only two) can leave
relevant events in the inbox by design. Not a general-purpose NLP summarizer.

## Phase 6 — Universal MCP server

`contextbridge/server.py`: official MCP Python SDK over stdio, run via `python -m contextbridge.server`
or `contextbridge mcp`.

- **15 tools:** `list_projects`, `create_project`, `update_project`, `save_context`,
  `search_context`, `get_context_pack`, `get_project_status`, `list_relations`, `share_context`,
  `unshare_context`, `list_shares`, `ingest_activity`, `list_inbox`, `classify_activity`,
  `delete_context`.
- **Resources:** `contextbridge://guide`, `contextbridge://projects`,
  `contextbridge://projects/{project}/memory`, `contextbridge://projects/{project}/timeline`,
  `contextbridge://inbox`.
- **Prompts:** `start_project_session`, `capture_decision`.
- `save_context` routes through `pipeline.save_manual` with source `mcp` so dedupe/curation/status
  rules apply; optional `status` distinguishes AI suggestions/ideas from confirmed decisions.
- Server instructions carry the session workflow, status semantics, inbox confirmation rule, explicit
  sharing and deletion-on-request guidance.

Tests: `tests/test_mcp.py` drives a real server process over stdio with the official MCP SDK client;
asserts every tool/resource/prompt, isolation in both directions, explicit share visibility, and
the intelligence surface (update/status/relations/unshare/ingest/inbox/classify/delete). GUI MCP
clients (Claude Desktop, Cursor, etc.) were not launched automatically; see `docs/MCP.md`.

## Phase 7 — Desktop, cross-device and AWS

- **Local desktop experience:** the dashboard (`contextbridge serve`, six screens: Projects,
  Capture, Inbox, Activity, Shared, Privacy/Settings) plus the extension, CLI and stdio MCP server.
  There is **no packaged native desktop app** (no Electron/Tauri installer); the dashboard is a
  local browser UI served by stdlib HTTP with no external assets.
- **API hardening:** token auth (env `CONTEXTBRIDGE_API_TOKEN` precedence or SHA-256 stored hash,
  constant-time compare; `CONTEXTBRIDGE_REQUIRE_TOKEN`), origin allow-list (extension schemes,
  loopback, same host, env-configured origins), CORS/OPTIONS, JSON content-type enforcement (415),
  `Sec-Fetch-Mode: no-cors` rejection, 32 MB body limit, `serve` refusing non-loopback binds without
  a token unless `CONTEXTBRIDGE_ALLOW_INSECURE=1`, unauthenticated health/static files.
- **Dashboard UI rewrite:** Projects, Capture, Inbox, Activity, Shared, Privacy/Settings; token
  unlock screen; manual save; settings/pause/sources/exclusions; token rotate/clear/use-in-browser;
  project policies; relations/conflicts; export; inbox classify/dismiss; activity timeline.
- **Cross-device S3 snapshot sync (`s3sync.py`, `contextbridge sync [push|pull|status]`):** off
  unless `CONTEXTBRIDGE_S3_BUCKET` is set; snapshot sanitised before hashing/upload
  (`secure_delete`, removes `api_token_hash`, `searches`, `embeddings`, `event_embeddings`, then
  `VACUUM`); merge adds projects/events/items/shares/item_sources/relations/feedback/settings with
  newer `updated_at` per item, fingerprint remapping for events, local rows never deleted, remote
  vectors never imported, `pull`/`sync` trigger local reindexing.
- **Bedrock embeddings:** `BedrockEmbedder` supports Titan v1/v2 and Cohere response shapes via
  injected/fetched boto3 client; selected by `CONTEXTBRIDGE_EMBEDDER=bedrock`, configurable model/
  region/dimensions; falls back to `hash` if unavailable.
- **AWS deployment:** `deploy/aws/cloudformation.yaml` + `deploy/aws/deploy.py` (`plan`, `bundle`,
  `bucket`, `stack`, `--dry-run`) creating a private S3 bucket, VPC/public subnet/IGW/SG, narrow
  IAM role/profile, one Ubuntu 22.04 arm64 `t4g.micro` EC2 instance (20 GB encrypted gp3), first-boot
  install/venv/systemd service, root-only env file with generated API token, SSH-only ingress by
  default with optional dashboard CIDR, and CloudFormation outputs with next-step commands.
  `pyproject.toml` gains optional extra `aws = ["boto3>=1.28"]`; `.gitignore` ignores
  `deploy/aws/*.pem` and `deploy/aws/dist/`.

Tests: `tests/test_api.py` (10), `tests/test_cli.py` (8), `tests/test_s3sync.py` (5, using
`demo/s3_stub.py`), `tests/test_cloud.py` (15, offline dry runs/stubs/template checks).
`demo/ui_smoke.py` is an optional Playwright browser smoke test for the dashboard (9 checks); it
passed after the final changes. It is not part of the unittest suite and no browser is required for
the Python tests.

### AWS honesty

No AWS account, AWS CLI or credentials were available while building this, so no live deployment
was run. The deploy script and template are implemented and covered offline; real bucket creation,
CloudFormation create/update/delete, first boot, SSH/tunnel, live S3 sync and live Bedrock calls are
**untested against AWS**. Free Tier terms are account- and date-dependent (post-2025-07-15 accounts
use credit-based plans; `t4g.micro`, public IPv4, EBS, S3 and Bedrock can cost money). See
`docs/AWS_DEPLOYMENT.md` for the exact steps, budget-alarm advice, plain-HTTP warnings and teardown.

---

## Not yet verified live / known limits

**Not verified live in this environment**

- Unpacked Chrome extension in a real browser profile: service worker, popup, options, content
  scripts, live ChatGPT/Claude/Gemini DOMs, live YouTube transcript panel, real retry alarm, and the
  manual-capture policy end to end through the browser (extension logic and manifest are covered by
  Node tests; the parallel server policy is covered by Python tests).
- Live AWS deployment, first boot, SSH/tunnel, S3 sync against real S3, Bedrock against real AWS.
- MCP use inside each GUI client (protocol verified through the official Python SDK over stdio).
- Real ChatGPT/Claude export files beyond the representative shapes in tests.

**Deliberate limits**

- **No packaged native desktop/mobile app.** The desktop surface is the local browser dashboard +
  browser extension + CLI + stdio MCP; there is no phone capture app.
- **MCP is stdio only.** Hosted AWS exposes the dashboard and HTTP capture API, not a remote MCP
  network endpoint; use S3 sync or local MCP.
- **Single-user/single-token model.** No accounts, roles or multi-tenant separation; anyone with
  the API token has full access.
- **SQLite single-writer.** Fine for personal/team scale; heavy concurrent writers can hit
  `database is locked`.
- **Built-in server is plain HTTP.** Use the SSH tunnel or add a TLS proxy; tokens travel in
  plaintext if port 8765 is exposed without TLS.
- **Heuristic, English-centric extraction/classification.** Sparse project keywords can route
  matching captures to the inbox for review; this is intentional. Selectors for AI chat/YouTube
  require maintenance when vendors change markup.
- **Text only.** No image, audio, PDF binary or file embeddings/OCR; no vector index (brute-force
  cosine inside each project is fast at this scale).
- **AI assistant turns are never confirmed memories.** They are stored as `ai_suggestion` and must
  be confirmed explicitly if they should become decisions.

---

## Test inventory and commands

| Suite | Tests | What it covers |
| --- | ---: | --- |
| `tests/test_core.py` | 13 | Projects, SQL isolation, sharing, index re-embedding, vector normalisation |
| `tests/test_intelligence.py` | 33 | Privacy, extraction, settings/tokens, classification/inbox/feedback, curation/supersede, YouTube/data rights, migrations, status/packs |
| `tests/test_importers.py` | 16 | ChatGPT/Claude/generic exports, wrappers, limits, pipeline import, dedupe, redaction, errors |
| `tests/test_api.py` | 10 | Dashboard bootstrap, CRUD, capture/items/search/share/relations, inbox, imports, settings/tokens/auth, CORS/origin/body hardening, export/reprocess/delete, serve guards |
| `tests/test_cli.py` | 8 | Core CLI flow, policies, ingest/inbox/classify, settings/tokens, importers, relations/export/status, error exits, project delete |
| `tests/test_mcp.py` | 2 | Real stdio MCP run: isolation/share, all tools/resources/prompts, inbox/relations/delete |
| `tests/test_s3sync.py` | 5 | Sync off without bucket, full round trip/privacy exclusions, newer-wins/local-only merge, status manifest, CLI push/pull reindex |
| `tests/test_cloud.py` | 15 | Bedrock Titan/Cohere/env/fallback, deploy plan/bundle/dry-runs/validation, template network/IAM/instance/outputs checks |
| **Python total** | **102** | Uses deterministic hash embedder in tests; no network required |
| `extension/tests/*.mjs` | 17 | Extension config/privacy/payloads/queue/selectors + manifest/syntax checks |

Commands (from the repository root):

```powershell
# Python suite with deterministic offline embedder
$env:CONTEXTBRIDGE_EMBEDDER = "hash"
python -m unittest discover -s tests -v
Remove-Item Env:CONTEXTBRIDGE_EMBEDDER

# Default suite (uses local model2vec once available)
python -m unittest discover -s tests -v

# Extension logic and manifest tests
node --test extension/tests/

# Optional browser smoke for the dashboard (needs a local Edge/Chrome)
python demo/ui_smoke.py
```

Last verified: 102 Python tests passed in both hash and default model2vec modes, 17 Node tests
passed, and `demo/ui_smoke.py` passed 9/9 checks.

---

## Where to go next

- `README.md` — overview, quickstart, architecture, privacy and honest limits.
- `docs/CAPTURE_API.md` — extension install/usage, payload schemas, pipeline behaviour, HTTP API and
  auth.
- `docs/MCP.md` — 15 tools, resources, prompts, client configs and troubleshooting.
- `docs/AWS_DEPLOYMENT.md` — exact AWS steps, cost caveats, S3 sync, Bedrock, teardown.
- `docs/ContextBridge_Explained.pdf` — plain-language illustrated explanation (with
  `docs/build_explained_pdf.py` as the reproducible generator).
- `docs/BRIEF.md`, `docs/DEMO.md` — judge-facing brief and live demo script.
