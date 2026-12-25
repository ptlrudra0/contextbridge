# Live demo script

Five minutes. Show project-isolated memory, automatic capture routing, the review inbox, conflict
handling, explicit sharing, and one honest sentence about what is optional or untested.

## Before you start

```bash
python -m pip install -e .
python demo/seed_dashboard.py --db demo.db
contextbridge --db demo.db project-policy Apollo --keywords "postgres, database, connection pool, fastapi, backend"
contextbridge --db demo.db serve
```

The same commands work in PowerShell and bash. Point the MCP client at the same file by setting
`CONTEXTBRIDGE_DB` to the absolute path of `demo.db` in its config block (see `docs/MCP.md`).

Open `http://127.0.0.1:8765` in one tab. Have Claude Desktop/Cursor/another MCP client open with the
ContextBridge MCP server configured, pointing at the same `CONTEXTBRIDGE_DB`. Optionally load the
unpacked extension from `extension/` in Chrome/Edge (see `docs/CAPTURE_API.md`) and set its API base
to `http://127.0.0.1:8765`. Keep `docs/ContextBridge_Explained.pdf` or `docs/BRIEF.md` handy.

If the model did not download or there is no network at the venue, set
`CONTEXTBRIDGE_EMBEDDER=hash` before starting anything (PowerShell:
`$env:CONTEXTBRIDGE_EMBEDDER="hash"`). Search still works, it becomes lexical/keyword-based instead
of semantic. Say so if a judge asks; do not hide it.

## The story, in two sentences

"AI assistants forget everything between sessions, and notes apps are a flat pile with no idea
which project a decision belongs to. ContextBridge captures context as you work, turns it into
curated per-project memory with honest statuses, and lets any AI client query it over MCP — with
explicit sharing and human review instead of guessing."

## The run

**1. Projects and memory status (30 s).** Dashboard, Projects screen. Apollo, Orion and Showcase
with item counts, policies and shared counts. Open Apollo: seeded decisions, constraints and
findings, each with kind/status/provenance.

**2. Automatic capture routing and inbox (60 s).** In a terminal run the two example captures
(`demo/capture_example.json` contains one clearly-Apollo page and one unrelated community-garden
page):

```bash
contextbridge --db demo.db ingest --file demo/capture_example.json
contextbridge --db demo.db inbox
```

The Postgres/FastAPI page is auto-classified into Apollo, becomes a raw capture event plus a
curated item, and the duplicate/dedupe guard means re-running the same command creates nothing new.
The garden page does not match any project, so it lands in the **Inbox** (`needs_review`) with a
suggested project and scores — raw history is kept, nothing is guessed.

*"The screenshot is not the memory: the raw capture history is preserved, and the assistant only
gets curated items that earned their place."*

**3. Inbox review teaches the classifier (30 s).** Open Inbox in the dashboard. Show the garden
event and its scores. Dismiss it (or file it into a project if you want). Open Activity to show
the raw events with statuses.

*"Dismissing or filing records feedback, so similar captures are classified better next time —
and the raw event stays in history, marked filtered."*

**4. Ask the client (60 s).** In the MCP client:

> Use contextbridge. Get the context pack for Apollo, then tell me how many database connections we
> can open per pod and why.

It calls `get_context_pack`, then `search_context`, and answers 20 per pod with the RDS headroom
reason from the stored decision.

*"The answer came out of my stored decisions, not the model's memory."*

**5. Isolation (45 s).** Same client, same question but project Orion:

> Now search Orion for how many database connections we can open.

It returns nothing.

*"Orion is a different project. Apollo's decision is not visible from here. That is enforced in the
SQL query that builds the candidate set, not by filtering afterwards."*

**6. Explicit share and unshare (45 s).** Back to the dashboard, Apollo project, share on the pool
item to Orion with a note. Repeat the Orion question in the client: the item now appears, marked
`shared from Apollo`. Unshare it in the dashboard/Shared screen and run the Orion query again: it
is gone. Orion's own items were never visible from Apollo.

**7. Curated statuses and contradictions (45 s, optional if time).** Show a conflict or save a new
decision via the client:

> save_context Apollo "Pool capped at 15 connections per pod" ... kind="decision"
> status="confirmed_decision"

The newer authoritative decision supersedes/collides with the older 20-connection decision and the
dashboard/Project status surfaces the conflict; an `ai_suggestion` from an assistant chat never
overwrites either. Raw captures remain in Activity.

**8. Extension and hosted options (30 s, optional).** Show the extension popup if loaded: capture
a page or selection, note that pause/source switches/excluded domains are enforced in both the
extension and the server, secrets are redacted, and sensitive sites are never captured. Mention S3
snapshot sync and the optional AWS deployment, noting clearly that the AWS stack is offline-tested
and needs your own AWS account.

**9. Close (30 s).** "Everything core here ran locally: SQLite, a small local embedding model,
cosine similarity in process. No cloud account, no API key, no network. Optional AWS pieces are
separate and honest about what is tested."

## If the client misbehaves

Run the recorded proof through the official MCP SDK client:

```bash
python demo/mcp_client_demo.py --db demo.db --log transcript.txt
```

It creates two projects, saves items, searches inside each, shows Apollo's item absent from Orion,
shares it explicitly, shows it marked `[shared from Apollo]` in Orion, and prints a context pack.
`--log transcript.txt` saves the run to a file for your own reference. The suite has 15 tools;
`tests/test_mcp.py` verifies all of them over real stdio.

Dashboard browser smoke test (optional, needs local Edge/Chrome via Playwright):

```bash
python demo/ui_smoke.py
```

## Judge questions and short answers

**"Why not just use DynamoDB / RDS?"** Because the default is offline and free, and the data is one
person's/team's notes. SQLite is in the Python standard library, one file to back up, no network hop
or credential. The optional AWS deployment keeps the privacy posture: private S3, a token-protected
API reachable through an SSH tunnel by default. The store is behind a small interface, so a managed
database later is a rewrite of one module.

**"Why not a hosted embedding API by default?"** No keys, no per-query cost, no third party reading
project notes, and the demo cannot fail because of venue wifi. Model2Vec is a distilled static model,
so embedding is milliseconds on CPU. Amazon Bedrock is available as an optional backend behind the
same interface if someone wants a hosted model; it may cost money and is not required.

**"How do you stop projects leaking into each other?"** The candidate set is a SQL `WHERE` clause
that only admits own items plus rows in `shares`. There is no post-filter that could be bypassed.
Tests assert it in both directions and through the real MCP stdio protocol.

**"How do you know a decision is really a decision, not an AI guess?"** Items carry kind and status.
AI assistant turns are stored as `ai_suggestion`; only authoritative statuses can supersede old
memory, and only when newer and not lower-confidence. Low-confidence captures go to an inbox for a
human instead of being guessed into a project. Duplicates corroborate via provenance rows instead
of piling up.

**"What happens when there are 100k items?"** Brute-force cosine inside one project stops being
free. The next step is an ANN index (FAISS or sqlite-vec) behind the same `search()` function; the
isolation clause stays the same. Vectors are stored as float32 blobs with norms.

**"Where does AWS fit?"** Three optional pieces: private S3 snapshot sync between devices, Amazon
Bedrock as an optional embedding backend, and a free-tier-aware CloudFormation/EC2 deployment for
the dashboard/capture API. The scripts are tested offline against stubs and the template structure
is tested, but a real AWS deploy has not been run here because no AWS account/credentials were
available — the user runs it in their own account with a budget alarm. Core use needs none of it.

**"What is not built?"** Packaged native desktop/phone apps, multi-user accounts/roles, live-tested
AWS deployment, real-browser E2E testing of the extension, image/audio embeddings, TLS in the
built-in server, and an ANN vector index. The README and `docs/IMPLEMENTATION_STATUS.md` list these
with reasons.

**"Why MCP and not a plugin?"** MCP is the interface clients already implement, so the same server
works in Claude Desktop, Cursor and anything else that speaks it, including a script. The client
integration is a JSON block. The tools are ours; the transport is the official MCP Python SDK, so
the protocol is not reinvented. The test client is also the official SDK.
