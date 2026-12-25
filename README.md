# ContextBridge

**Project-aware long-term memory for AI assistants.** ContextBridge captures the context you
already generate (web pages, YouTube videos, AI chats, selections and notes), turns it into curated
project memory, and lets any MCP-capable AI client search, manage and build on it — with strict
project isolation and explicit, user-controlled sharing.

It runs **locally by default**: SQLite for storage, a small local embedding model for semantic
search, no accounts, no API keys, no network needed at runtime after the model download. Optional
AWS pieces (S3 snapshot sync, Bedrock embeddings, a low-cost hosted dashboard/capture API) are
available when you want them.

Built for the AWS SBG CHARUSAT Cloud Project Showcase, 29 December 2026, track 1 (Generative AI
and Agentic AI).

Project page: **https://ptlrudra0.github.io/contextbridge/** · Illustrated guide:
**[docs/ContextBridge_Explained.pdf](docs/ContextBridge_Explained.pdf)**

---

## Why

AI assistants forget everything between sessions, so people repeat context they have already
explained. Notes apps store that context, but they are built for a human reader: one flat pile, no
notion of which project a decision belongs to, no distinction between a confirmed decision and an
AI guess, and no way for an assistant to query it.

ContextBridge is the layer in between:

- **Capture automatically or explicitly** — a Chrome extension collects useful pages, videos and AI
  conversations, and you can save selections, notes or direct items at any time.
- **Two layers of memory** — raw capture history is preserved; curated items (decisions,
  constraints, requirements, findings, implementations, questions, ideas, notes) carry status,
  confidence and provenance.
- **Route by project** — matching captures are filed into the right project using embeddings,
  keywords, policies and feedback. Low-confidence captures wait in a review **inbox** instead of
  being guessed.
- **Keep projects isolated** — every search/pack filters by project in SQL before any scoring.
  Sharing is explicit, one item at a time, one direction at a time, and reversible.
- **Curate instead of piling up** — duplicates corroborate existing items, contradictions are
  flagged, newer authoritative decisions supersede older ones, and AI suggestions never override
  confirmed memory.
- **Use it from anywhere** — MCP server (Claude Desktop, Cursor, Claude Code and any MCP client),
  local dashboard, CLI, HTTP capture API, Chrome extension, and optional cross-device S3 sync.

---

## Quickstart

Python 3.10+.

```bash
git clone https://github.com/ptlrudra0/contextbridge
cd contextbridge
python -m pip install -e .
```

First run downloads a ~60 MB local embedding model (`model2vec`, potion-base-32M, 512 dims) once,
then works offline. For an instant no-download start use the lexical fallback:
`CONTEXTBRIDGE_EMBEDDER=hash` (PowerShell: `$env:CONTEXTBRIDGE_EMBEDDER="hash"`).

```bash
contextbridge new-project "Apollo" -d "Backend API and database" \
  --keywords "postgres, database, connection pool, fastapi, backend"
contextbridge save --project Apollo --title "Pool capped at 20 connections" \
  --kind decision --status confirmed_decision \
  --body "RDS allows 100 connections across four pods, so each pod gets headroom at 20."
contextbridge new-project "Orion" -d "Frontend app" \
  --keywords "react, zustand, frontend, css, state"

contextbridge search --project Apollo "how many database connections"
contextbridge search --project Orion "how many database connections"   # returns nothing
contextbridge status
contextbridge serve          # dashboard at http://127.0.0.1:8765
```

Data lives in `~/.contextbridge/contextbridge.db` by default; override with `--db <path>`,
`CONTEXTBRIDGE_DB=<path>`, or `CONTEXTBRIDGE_HOME`. Optional AWS extras: `pip install -e ".[aws]"`
(adds `boto3`).

---

## What you can do

### 1. Capture context

- **Chrome extension (Manifest V3, unpacked, no build step)** — captures web pages (after dwell and
  scroll thresholds), YouTube videos (title/description/timestamps, plus visible transcript panel
  segments when available), and ChatGPT/Claude/Gemini conversations (best-effort DOM adapters).
  Popup supports manual page capture, selections, notes with kinds, pause toggle and project
  override. A durable retry queue survives the server being offline. See `docs/CAPTURE_API.md`.
- **Importers** — bring in official ChatGPT and Claude data exports:
  `contextbridge import-chatgpt conversations.json`, `contextbridge import-claude conversations.json`
  (or `POST /api/import/chatgpt` / `import/claude`).
- **Direct saves** — dashboard Capture screen, CLI `save`, MCP `save_context`, or
  `POST /api/projects/<project>/items`.
- **Raw API** — `POST /api/capture/events` accepts one capture object and runs the full pipeline.

All paths share one pipeline: privacy checks → secret redaction → fingerprint dedupe → raw event →
classification → relevance filter → extraction → curation.

### 2. Intelligence and curation

- **Kinds:** `decision`, `constraint`, `requirement`, `finding`, `question`, `implementation`,
  `idea`, `note`, `activity`.
- **Statuses:** `confirmed_decision`, `possible_idea`, `ai_suggestion`, `sourced_finding`,
  `verified_discovery`, `completed_implementation`, `unresolved_question`, `constraint`,
  `requirement`, `user_note`, `activity`.
- **Inbox:** captures whose project confidence is below `auto_assign_threshold` or whose margin to
  the runner-up is below `auto_assign_margin` are stored as raw events with
  `metadata.suggested_project` and `metadata.classification_scores`. Filing or dismissing them
  records `classification_feedback` so future captures classify better.
- **Deduplication & corroboration:** identical captures dedupe by SHA-256 fingerprint (including
  canonical URLs and conversation turn signatures). The same curated statement from another source
  corroborates the existing item via `item_sources` instead of creating a duplicate.
- **Contradictions & supersession:** relations (`duplicate`, `contradicts`, `supersedes`, `related`,
  `refines`, `supports`) are project-scoped. A newer, not-lower-confidence authoritative item can
  supersede an older one while keeping the old item archived; an `ai_suggestion` never supersedes
  and becomes `contradicts` when it conflicts.
- **Project routing policies:** per-project keywords, description, `auto_capture` switch and allowed
  source categories (`web`, `youtube`, `ai_chat`, `manual`). Classifier combines embeddings,
  lexical overlap, feedback history, domain history and context signals.

### 3. MCP server (15 tools, 5 resources, 2 prompts)

Runs over stdio with the official MCP Python SDK; works with Claude Desktop, Claude Code, Cursor,
Windsurf, VS Code, ChatGPT desktop MCP or any MCP client.

- **Tools:** `list_projects`, `create_project`, `update_project`, `save_context`, `search_context`,
  `get_context_pack`, `get_project_status`, `list_relations`, `share_context`, `unshare_context`,
  `list_shares`, `ingest_activity`, `list_inbox`, `classify_activity`, `delete_context`.
- **Resources:** `contextbridge://guide`, `contextbridge://projects`,
  `contextbridge://projects/{project}/memory`, `contextbridge://projects/{project}/timeline`,
  `contextbridge://inbox`.
- **Prompts:** `start_project_session`, `capture_decision`.

Example client config (Claude Desktop / Cursor):

```json
{
  "mcpServers": {
    "contextbridge": {
      "command": "python",
      "args": ["-m", "contextbridge.server"],
      "env": { "CONTEXTBRIDGE_DB": "C:\\Users\\you\\.contextbridge\\contextbridge.db" }
    }
  }
}
```

Full tool signatures, workflow guidance and client setup: **[docs/MCP.md](docs/MCP.md)**.

### 4. Dashboard and HTTP API

`contextbridge serve` starts a stdlib HTTP server with a no-dependency dashboard:

- **Projects** — create projects, view counts/policies/status, open a project, search, save items,
  see decisions/questions/ideas/AI suggestions/conflicts, share/unshare items, delete items/projects.
- **Capture** — manually save items and raw captures; run imports.
- **Inbox** — review low-confidence captures, see suggested project and scores, file or dismiss.
- **Activity** — raw capture timeline with statuses and filters.
- **Shared** — every explicit cross-project share with unshare.
- **Privacy/Settings** — pause/resume, per-source switches, excluded domains, secret redaction,
  thresholds, API token generate/rotate/clear, export, token unlock screen.

The same server hosts the capture API used by the extension. Security hardening:

- API token via `CONTEXTBRIDGE_API_TOKEN` (takes precedence) or a stored SHA-256 hash; comparisons
  use constant-time `hmac.compare_digest`; `Authorization: Bearer` or `X-ContextBridge-Token`.
- Origin allow-list (extension schemes, loopback, same host, env-configured origins), CORS/OPTIONS,
  JSON content-type required for bodies (`415`), `Sec-Fetch-Mode: no-cors` rejected, 32 MB body
  limit; `/api/health` and static files stay unauthenticated.
- `contextbridge serve` refuses non-loopback `--host` without a token unless
  `CONTEXTBRIDGE_ALLOW_INSECURE=1` is set.

Full endpoint reference, payload schemas, extension install steps and settings:
**[docs/CAPTURE_API.md](docs/CAPTURE_API.md)**.

### 5. CLI

```text
contextbridge [--db DB] <command>
  projects, new-project, project-policy, keywords
  save, search, pack, share, unshare, shares, relations, relate
  inbox, events, classify, process, reprocess, ingest
  import-chatgpt, import-claude
  settings, pause, resume, source, exclude, token
  delete-item, delete-event, delete-project, export, status, inspect
  sync [sync|push|pull|status]
  serve, mcp
```

Useful examples:

```bash
contextbridge ingest --file capture.json          # raw capture (JSON object or list)
contextbridge ingest --no-process --file batch.json
contextbridge process --limit 50
contextbridge inbox
contextbridge classify evt_abc --project Apollo
contextbridge classify evt_abc --dismiss
contextbridge source youtube off
contextbridge exclude bank.example.com
contextbridge settings --auto-threshold 0.40 --relevance-threshold 0.35
contextbridge token --rotate
contextbridge export --project Apollo -o apollo.json
contextbridge delete-event evt_abc --keep-items
```

### 6. Privacy and data rights

- **Pause / per-source switches / excluded domains** enforced in both the extension and the server.
- **Sensitive sites are never captured**: sign-in/account/security pages, webmail, payment/banking/
  wallet hosts, password managers, login/checkout/password/2FA/transfer paths, local/private
  addresses and non-http(s) schemes. Manual explicit captures still refuse these pages; manual notes
  on sensitive pages omit URL/page context.
- **Automatic capture is opt-in-like in behaviour:** web pages require dwell + scroll thresholds in
  the extension; source switches let you turn off web/YouTube/AI chats independently.
- **Secrets redacted before storage** (API/cloud keys, bearer tokens, private keys, password
  assignments, Luhn-valid cards) in title, content, metadata and context.
- **Nothing leaves your machine by default.** Optional S3 sync snapshots are sanitised first:
  `api_token_hash`, search log, item vectors and event vectors are excluded; `secure_delete` +
  `VACUUM` is applied before hashing/uploading.
- **Export and deletion:** JSON export (all or one project; token hashes never exported), delete
  item/event/project, unshare, clear/rotate token.

### 7. Cross-device sync and optional AWS hosting

- **S3 snapshot sync** (`pip install -e ".[aws]"`): set `CONTEXTBRIDGE_S3_BUCKET` (and
  `CONTEXTBRIDGE_S3_PREFIX`, `CONTEXTBRIDGE_S3_REGION`, optional `CONTEXTBRIDGE_S3_ENDPOINT`,
  `CONTEXTBRIDGE_SYNC_DEVICE`) and run `contextbridge sync`. Merge adds rows without deleting local
  data; newer `updated_at` wins per item; projects match by name; remote fingerprint collisions
  remap; shares/sources/relations/feedback are added when references resolve; vectors are
  recomputed locally after pull.
- **Amazon Bedrock embeddings** (optional): `CONTEXTBRIDGE_EMBEDDER=bedrock`,
  `CONTEXTBRIDGE_BEDROCK_MODEL` (default `amazon.titan-embed-text-v2:0`),
  `CONTEXTBRIDGE_BEDROCK_REGION`, `CONTEXTBRIDGE_BEDROCK_DIM`; supports Cohere response shapes and
  falls back to `hash` if unavailable. May incur per-token charges.
- **Free-tier-aware AWS deployment** (`deploy/aws/cloudformation.yaml` + `deploy/aws/deploy.py`):
  private S3 bucket, VPC/subnet/SG, narrow instance role, one Ubuntu 22.04 arm64 `t4g.micro` EC2
  instance with encrypted 20 GB gp3 volume, first-boot install, root-only generated API token,
  systemd service on port 8765, SSH-only ingress by default (SSH tunnel) with optional dashboard
  CIDR, and outputs with tunnel/token/log commands. Offline commands:
  `python deploy/aws/deploy.py plan`, `bundle`, `bucket --dry-run`,
  `stack --dry-run --ssh-cidr 203.0.113.10/32`.

**Honest status:** AWS account creation and live deployment cannot be done by an assistant and were
not done here. The template and deploy script are offline-tested only; real bucket/stack/first
boot/SSH/S3/Bedrock usage is untested live. Free Tier terms depend on your account and creation date
(accounts after 2025-07-15 use credit-based plans), `t4g.micro` is not guaranteed free, and public
IPv4/EBS/S3/Bedrock can add small charges — set a AWS Budget alarm first. The built-in server is
plain HTTP: use the SSH tunnel or add TLS, and never open 8765 broadly.

Step-by-step guide, cost notes, update and teardown: **[docs/AWS_DEPLOYMENT.md](docs/AWS_DEPLOYMENT.md)**.

---

## Architecture

```text
 Chrome extension ─┐
 Importers ────────┼─► pipeline.ingest ─► capture_events (raw history, preserved)
 CLI / API / MCP ──┘         │
                             ├─ privacy: pause / sources / domains / sensitive URLs / redaction
                             ├─ fingerprint dedupe
                             ├─ classify.py: project routing + confidence + inbox
                             ├─ relevance.py: low-value filter
                             ├─ extract.py: candidate memories (kind + status + provenance)
                             └─ relations.py: dedupe/corroborate, contradicts, supersede
                                             │
                                             ▼
                                      items (curated, per project)
                                      ├─ embeddings (local model2vec / hash / sentence-transformers / Bedrock)
                                      ├─ shares (explicit, one-directional, reversible)
                                      ├─ item_sources + item_relations
                                      └─ classification_feedback

 MCP client ◄── stdio ──► contextbridge.server ──┐
 Dashboard/API ◄─ HTTP ─► contextbridge.dashboard ┼─► SQLite (WAL)  ◄─ CLI ─► contextbridge.cli
 CLI / imports ─────────► contextbridge.pipeline ─┘         │
                                                            └─ optional S3 snapshot sync (sanitised merge)
```

- **Isolation in SQL, before scoring:** the candidate query is
  `FROM items i ... WHERE (i.project_id = :p OR s.id IS NOT NULL)` where `s` is an explicit share
  into `:p`. Nothing outside that set is ever loaded or scored; shared items keep their origin and
  are labelled `shared from <project>`.
- **Embeddings:** `auto` tries local model2vec, then sentence-transformers if installed, then the
  deterministic `hash` fallback; `bedrock` uses AWS Bedrock with hash fallback. Vectors are float32
  blobs with a stored norm; cosine similarity is a dot product over the project's candidate rows.
- **SQLite WAL, single file.** Simple to back up, offline, no server. Single-writer trade-off is fine
  at personal/team scale.

---

## Tests

```bash
# Full Python suite with deterministic offline embedder
$env:CONTEXTBRIDGE_EMBEDDER = "hash"   # bash: export CONTEXTBRIDGE_EMBEDDER=hash
python -m unittest discover -s tests -v
# (then unset it to run the default local-model suite)

# Extension logic + manifest checks (no browser required)
node --test extension/tests/

# Optional dashboard browser smoke (local Edge/Chrome)
python demo/ui_smoke.py
```

102 Python tests across 8 modules and 17 Node tests cover: SQL isolation and sharing, capture
pipeline/privacy/classification/inbox/feedback/curation/migrations, ChatGPT/Claude importers, HTTP
API/auth/CORS hardening, CLI, real stdio MCP tool/resource/prompt surface, S3 sync with a local
stub, Bedrock request shapes/fallback, AWS deploy dry runs/bundle/CloudFormation structure, and
extension config/payload/queue/manifest/security checks. See
**[docs/IMPLEMENTATION_STATUS.md](docs/IMPLEMENTATION_STATUS.md)** for the detailed coverage map and
the live-untested list.

---

## Layout

```text
contextbridge/
  db.py            additive schema/migrations, SQLite helpers
  store.py         projects, curated items, shares, search, packs, settings, tokens, export
  events.py        raw capture_events repository
  pipeline.py      ingest → privacy/redaction/dedupe/classify/relevance/extract/curate
  classify.py      project routing, confidence, feedback learning
  relevance.py     low-value filtering
  extract.py       capture → candidate memories (kind/status/provenance)
  relations.py     duplicate/corroboration, contradictions, supersession
  privacy.py       sensitive-site/path blocking, domain exclusions, secret redaction, URLs
  memory_types.py  kinds, statuses, labels, priority
  textutil.py      tokens, similarity, snippets
  embeddings.py    model2vec | sentence-transformers | bedrock | hash
  importers.py     ChatGPT/Claude/generic export parsing and import
  dashboard.py     local/self-hosted dashboard + JSON/capture API + auth/CORS
  static/          dashboard HTML/CSS/JS (no external dependencies)
  server.py        MCP server: 15 tools, 5 resources, 2 prompts
  cli.py           full CLI
  s3sync.py        optional sanitised S3 snapshot sync/merge
extension/         Chrome MV3 extension (web, YouTube, AI chat, selection, note, queue) + tests
deploy/aws/        CloudFormation template + deploy.py (plan/bundle/bucket/stack)
tests/             102 Python unittest tests
demo/              seed/smoke/screenshot scripts, MCP client demo, S3 stub, client configs
docs/              landing page, guides, brief, demo script, illustrated PDF, screenshots
```

---

## Docs map

| Document | What it covers |
| --- | --- |
| [docs/CAPTURE_API.md](docs/CAPTURE_API.md) | Extension install/options/permissions, adapters, payloads, pipeline rules, full HTTP API, auth, settings |
| [docs/MCP.md](docs/MCP.md) | 15 MCP tools, resources, prompts, client configs, workflow, troubleshooting |
| [docs/AWS_DEPLOYMENT.md](docs/AWS_DEPLOYMENT.md) | Exact AWS steps, cost/Free Tier caveats, S3 sync, Bedrock, security, update, teardown |
| [docs/IMPLEMENTATION_STATUS.md](docs/IMPLEMENTATION_STATUS.md) | Phase-by-phase status, test inventory, live-untested and deliberate limits |
| [docs/ContextBridge_Explained.pdf](docs/ContextBridge_Explained.pdf) | Plain-language illustrated explanation for non-technical readers |
| [docs/DEMO.md](docs/DEMO.md), [docs/BRIEF.md](docs/BRIEF.md) | Live demo script and one-page brief |
| [docs/index.html](docs/index.html) | Project landing page (GitHub Pages) with screenshots, quickstart and doc links |

---

## Honest limits

- **No packaged native desktop or mobile app:** the desktop surface is the local browser dashboard
  + Chrome extension + CLI + stdio MCP. No phone capture.
- **Not browser-E2E tested:** extension logic and manifest pass Node tests, but the unpacked
  extension was not driven in a real Chrome profile here; DOM adapters for ChatGPT/Claude/Gemini and
  YouTube's transcript panel are best-effort and need maintenance when markup changes.
- **Not live-tested on AWS:** deploy tooling and Bedrock backend are offline-tested only; run in
  your own account with a budget alarm. No TLS in the built-in server; default is SSH tunnel only.
- **No multi-user accounts/roles:** one API token protects the API; single-user isolation is by
  project, not by user.
- **Heuristics are English-centric** (cue phrases, regexes, token overlap). Sparse project keywords
  or ambiguous text may land in the inbox for review; that is intended.
- **Text only:** no image/audio/file embeddings or OCR; no ANN vector index (brute-force cosine
  inside one project, fast at this scale).
- **AI suggestions are never confirmed memory:** assistant chat turns become `ai_suggestion` and
  must be confirmed explicitly.
- **MCP is stdio only:** the hosted AWS service exposes the dashboard/capture API, not a remote MCP
  transport; use S3 snapshot sync or a local MCP server for hosted memory.

---

## License

MIT.
