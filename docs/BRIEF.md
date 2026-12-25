# ContextBridge - one-page brief

**One line:** a project-aware memory layer that captures the context you already generate, curates
it into project memory with honest statuses and provenance, and lets AI clients reach it over MCP —
with strict per-project isolation and explicit, reversible sharing.

**Track:** 1, Generative AI and Agentic AI. Built for the AWS SBG CHARUSAT Cloud Project Showcase,
29 December 2026.

## What is built and works

- **Automatic + explicit capture.** A Chrome MV3 extension captures web pages (dwell/scroll gated),
  YouTube videos (title/description/timestamps + visible transcript panel segments) and
  ChatGPT/Claude/Gemini conversations via best-effort DOM adapters; selections, notes and manual
  page captures bypass pause/exclusions while sensitive sites remain blocked. ChatGPT/Claude data
  exports import through the CLI/API. All paths share one pipeline.
- **Two-layer memory in one SQLite database.** Raw `capture_events` history is preserved; curated
  `items` hold decisions, constraints, requirements, findings, implementations, questions, ideas and
  notes with status (`confirmed_decision`, `ai_suggestion`, `possible_idea`, `unresolved_question`,
  `sourced_finding`, `verified_discovery`, `completed_implementation`, `constraint`, `requirement`,
  `user_note`, `activity`), confidence, timestamps and provenance back to source events.
- **Project routing with a human inbox.** A classifier combines embeddings, project keywords,
  source policies, domain history and feedback learning. Low-confidence/ambiguous captures wait in
  a review inbox instead of being guessed; filing or dismissing teaches future classification.
- **Curation instead of a pile.** SHA-256 fingerprints dedupe re-sends; the same statement from
  another source corroborates via `item_sources`; near-duplicates corroborate; contradictions become
  `contradicts` relations; only newer, not-lower-confidence authoritative items supersede older
  ones while keeping history; `ai_suggestion` never supersedes.
- **MCP server, 15 tools** over stdio with the official Python SDK: project CRUD/status, save,
  semantic search, context packs, relations, explicit share/unshare/list, raw activity ingest, inbox
  listing/classification, item/event deletion. Plus 5 resources (`guide`, `projects`, per-project
  `memory`/`timeline`, `inbox`) and 2 prompts (`start_project_session`, `capture_decision`). Tested
  through a real stdio MCP run, not just unit-level calls.
- **Isolation enforced in SQL.** The candidate set for a search/pack is `own items UNION items
  explicitly shared into this project`, built in the query before scoring. Sharing is one row,
  one-directional, reversible, and shared results name their origin.
- **Privacy defaults.** Pause, per-source switches, excluded domains and sensitive-site/path
  blocking are enforced in extension and server; secrets are redacted before storage (keys, tokens,
  private keys, passwords, Luhn-valid cards); sensitive pages are never captured; export and delete
  (item/event/project) work; the HTTP API uses token auth (hashed or env), origin checks and body
  limits.
- **Universal surfaces.** Local dashboard with six screens (Projects, Capture, Inbox, Activity,
  Shared, Privacy/Settings) and token unlock; full CLI with importers, settings, inbox, relations,
  export, sync; stdlib HTTP capture API.
- **Optional AWS integration.** Sanitised S3 snapshot sync merges across devices without deleting
  local rows (token hash, search log and vectors never leave; newer copy wins per item; vectors
  recomputed locally). Bedrock embedding backend with fallback. `deploy/aws/` provides a
  free-tier-aware CloudFormation template + `deploy.py` (`plan`, `bundle`, `bucket`, `stack`,
  `--dry-run`): private encrypted S3, narrow IAM, one `t4g.micro` Ubuntu arm64 instance, SSH-only
  default or SSH tunnel, generated server token, systemd service.

## What is deliberately not built / not verified live

| Not built or not verified | Why / status |
| --- | --- |
| Live AWS deployment | Implemented and offline-tested (15 cloud tests, dry runs/stubs/template checks), but no AWS account/credentials were available; user runs it in their own account with a budget alarm. Free Tier terms vary; `t4g.micro`, IPv4, EBS, S3, Bedrock can cost. |
| Real-browser extension E2E | Extension logic/manifest covered by 17 Node tests; unpacked extension was not driven in a real Chrome profile here. DOM adapters for ChatGPT/Claude/Gemini and YouTube transcript are best-effort and need maintenance when markup changes. |
| Packaged desktop / phone app | Desktop surface is local dashboard + extension + CLI + stdio MCP; no native installer or phone capture. |
| Multi-user accounts/roles | One API token protects the server; isolation is by project, not by tenant. |
| Remote MCP transport | MCP is stdio only; optional AWS hosts dashboard/capture API. Use S3 sync or local MCP. |
| TLS in the built-in server | Plain HTTP; default AWS setup is SSH-tunnel only, add a TLS proxy for direct internet exposure. |
| Vector index (FAISS/sqlite-vec) | Brute-force cosine over one project's rows is microseconds at this scale; the 100k-item next step sits behind `search()`. |
| Image/audio/file embeddings or OCR | Text only. |
| Automatic writing of confirmed memory from AI turns | Assistant turns are stored as `ai_suggestion`, never confirmed decisions; users confirm explicitly. |

## The three decisions a judge will press on

1. **SQLite, not a cloud database.** Offline, free, zero setup, one file to back up. Cost: single
   writer, which is fine for a personal/team memory layer. WAL keeps the dashboard readable while
   the MCP server writes. Optional S3 snapshot sync covers cross-device without making the core
   depend on the network.
2. **Local embeddings by default, not a hosted API.** No key, no per-query cost, no third party
   reading project notes, nothing to fail on stage. Cost: a one-time ~60 MB model download (or
   instant lexical `hash` fallback); slightly weaker recall than a large hosted model. Bedrock is an
   optional backend behind the same interface.
3. **Explicit sharing and honest statuses, not one global namespace.** Silent leakage and AI guesses
   masquerading as decisions are what make memory layers untrustworthy. A share is one row with an
   origin label; AI suggestions cannot supersede confirmed decisions; low-confidence captures go to
   a human inbox.

## What to say when asked "where is the cloud?"

"Core use is local-first by design: no account, no network, no bill on stage. AWS is integrated as
optional, isolated pieces: private S3 snapshot sync (sanitised so tokens, search log and vectors
never travel), Bedrock as an optional embedding backend behind the same interface, and a
free-tier-aware CloudFormation stack that hosts the dashboard/capture API on one small encrypted
EC2 instance with SSH-only access by default and a generated token. Those are covered by offline
tests and dry runs; a live deploy was not run here because it needs your own AWS account and
billing, so the scripts are ready for you to run with a budget alarm."

## Numbers

- **15 MCP tools**, 5 resources, 2 prompts; **102 Python tests** across 8 modules + **17 Node
  extension tests**.
- Pipeline modules: capture events, privacy/redaction, classifier + feedback, relevance filter,
  extractor, curation/relations, importers, S3 sync, Bedrock backend, AWS deploy script/template.
- Six dashboard screens; Chrome MV3 extension with durable retry queue (30 items, backoff to 2h,
  max 6 attempts).
- Search: one dot product per candidate item inside one project (ownership isolation already
  applied in SQL).

## Repo

`github.com/ptlrudra0/contextbridge` — README (overview/architecture/limits), `docs/CAPTURE_API.md`,
`docs/MCP.md`, `docs/AWS_DEPLOYMENT.md`, `docs/IMPLEMENTATION_STATUS.md`,
`docs/ContextBridge_Explained.pdf` (plain-language illustrated guide), `docs/DEMO.md` (live script),
`docs/index.html` (project page), `tests/`, `extension/tests/`.
