# Live demo script

Five minutes. Two projects, one shared item, one optional S3 hop, one honest sentence about what is not built.

## Before you start

```bash
python -m pip install -e .
python demo/seed_dashboard.py --db demo.db
contextbridge --db demo.db serve
```

The same commands work in PowerShell and in bash. Point the MCP client at the same file by setting
`CONTEXTBRIDGE_DB` to the absolute path of `demo.db` in its config block.

Open `http://127.0.0.1:8765` in one tab. Have Claude Desktop (or Cursor) open with the ContextBridge
MCP server configured, pointing at the same `CONTEXTBRIDGE_DB`. Have `docs/BRIEF.md` open on your phone
as a cheat sheet.

If the model did not download or there is no network at the venue, set `CONTEXTBRIDGE_EMBEDDER=hash`
before starting anything. Search still works, it becomes keyword-based instead of semantic. Say so if
a judge asks; do not hide it.

## The story, in two sentences

"AI assistants forget everything between sessions, and a notes app is a flat pile that no assistant can
query. ContextBridge gives each project its own memory and lets the assistant search inside it over MCP,
with sharing only when the user chooses."

## The run

**1. Projects (30 s).** Dashboard, Projects screen. Three projects, item counts, share counts.
"That is the whole data model: projects, items, and shares between them."

**2. Capture (30 s).** Capture screen. Pick Apollo, kind `decision`, title
"Rate limit is 60 requests per minute per key", context "The gateway rejects at 61, so the client
retries with backoff rather than hammering.", tags `api`. Save.
"This is now searchable inside Apollo and nowhere else."

**3. Ask the client (60 s).** In Claude Desktop:

> Use contextbridge. Get the context pack for Apollo, then tell me how many database connections we can open.

It calls `get_context_pack`, then `search_context`, and answers 20 per pod with the RDS headroom reason.
"The answer came out of my stored decisions, not out of the model's memory."

**4. Isolation (45 s).** Same client, same question, project Orion:

> Now search Orion for how many database connections we can open.

It returns nothing. "Orion is a different project. Apollo's decision is not visible from here, and that
is enforced in the SQL query that builds the candidate set, not by filtering afterwards."

**5. Share (45 s).** Back to the dashboard, Apollo project, Share on the pool item, target Orion, note
"settings screen shows the limit", Share. Shared screen shows the crossing. Repeat the Orion question
in the client: the item now appears, marked `shared from Apollo`.

**6. Sync between machines, optional (60 s).** Only if asked about AWS, and only from a terminal:

```bash
contextbridge --db demo.db sync push
contextbridge --db second.db sync pull
contextbridge --db second.db search --project Apollo "how many database connections"
```

"The memory file is the truth; S3 is a courier. This push and pull ran against a
local S3-compatible endpoint, which is how it is proven today - the same boto3 client
code reaches a real bucket once there is an account. `docs/S3-SYNC.md` has that step."

**7. Close (30 s).** "Everything you just saw ran locally: SQLite, a 60 MB embedding model, cosine
similarity in process. No cloud account, no API key, no network. The repo has the transcript of this
same run as a test you can re-run."

## If the client misbehaves

Run the recorded proof instead - it is the same sequence through the official MCP SDK client:

```bash
python demo/mcp_client_demo.py --db demo.db --log transcript.txt
```

It prints the seven tool calls and the results, including the empty isolation query and the shared hit.
`demo/transcript.txt` in the repo is a committed copy of that output.

## Judge questions and short answers

**"Why not just use DynamoDB / RDS?"** Because the requirement is offline and free, and the data is one
person's notes. A managed database adds a network hop, a bill and a credential for no gain at this size.
The store is behind a small interface, so moving it later is a rewrite of one module.

**"Does it use AWS at all?"** The optional sync layer does: one S3 object holding a snapshot of the
memory file, pulled on the other machine. Say what is true: the sync code is written and proven against
an S3-compatible endpoint, and has not been run against a real bucket yet because there is no AWS
account behind it. Everything in the main demo runs with no cloud at all.

**"Why not a hosted embedding API?"** Same reason: no keys, no cost, no third party reading project
notes, and the demo cannot fail because of venue wifi. Model2Vec is a distilled static model, so
embedding is milliseconds on CPU.

**"How do you stop projects leaking into each other?"** The candidate set is a SQL `WHERE` clause that
only admits own items plus rows in `shares`. There is no post-filter that could be bypassed. Two tests
assert it in both directions and the transcript shows it live.

**"What happens when there are 100k items?"** Brute force stops being free. The next step is an ANN index
(FAISS or sqlite-vec) behind the same `search()` function; the isolation clause stays the same.

**"Where does AWS fit if everything is local?"** Honestly: it does not, in this build, and that was a
deliberate trade to keep the demo reliable. The natural AWS extension is S3 for encrypted backup of the
SQLite file and, later, Bedrock for embedding if someone wants a hosted model. I did not ship either
because neither makes the core idea better and both add a credential to a live demo.

**"What is not built?"** Accounts and multi-user sync, browser capture, deduplication, summarisation,
reranking, and any non-text embedding. Each is listed in the README with the reason.

**"Why MCP and not a plugin?"** MCP is the interface clients already implement, so the same server works
in Claude Desktop, Cursor and anything else that speaks it, including a script. The client integration
is a JSON block.

**"Did you write the MCP server yourself?"** The tools are mine; the transport is the official MCP Python
SDK, so the protocol is not reinvented. The client in `demo/mcp_client_demo.py` is also the official SDK,
which is what makes the transcript a real end-to-end test rather than a unit test.
