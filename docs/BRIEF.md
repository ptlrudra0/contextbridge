# ContextBridge - one-page brief

**One line:** a project-aware memory layer that AI clients reach over MCP. Each project keeps its own
memory; the assistant searches inside one project and only sees another project's item when the user
explicitly shares it.

**Track:** 1, Generative AI and Agentic AI.

## What is built and works

- **MCP server, 7 tools** over stdio: list and create projects, save a context item, semantic search
  scoped to a project, context pack for a session, explicit share, list shares. Works in Claude Desktop,
  Cursor, or any MCP client, and in a script.
- **Isolation enforced in SQL.** The candidate set for a search is `own items UNION items shared into
  this project`, built in the query. Nothing else is scored. 14 tests, including an end-to-end MCP client run and both directions of
  the isolation claim.
- **Local semantic search.** SQLite for items and metadata, a 60 MB local embedding model (model2vec
  potion-base-32M, 512 dims) for vectors, cosine similarity in process. No cloud, no API key, no account,
  no network at run time after the first model download.
- **Verified end to end with a real client.** `demo/transcript.txt` is a run through the official MCP
  Python SDK client: two projects, three saved items, a query that answers inside its project, the same
  query empty in the other project, an explicit share, then the same query returning the item marked
  `shared from Apollo`.
- **Dashboard, 4 screens** over the same database: projects, capture, project detail with search,
  and every share in one table.
- **CLI** for capture, search, context packs, shares and inspection (`contextbridge inspect` shows what
  is stored where).

## What is deliberately not built

| Not built | Why |
| --- | --- |
| Accounts, auth, multi-user sync | One person, one machine, one file. Auth would be theatre at this scale. |
| Cloud storage / AWS services | The demo must not depend on venue wifi or a bill. S3 backup is the described next step, not shipped. |
| Browser or phone capture | Capture is dashboard, CLI or the AI client. An extension is polish, not the idea. |
| Dedupe, summarise, decay, rerank | Items are kept exactly as written. Automatic rewriting of memory is a trust problem, not a feature. |
| Image or file embeddings | Text only. |
| Vector index (FAISS / sqlite-vec) | Brute force over one project's items is microseconds here. An index is the 100k-item answer, behind the same function. |

## The three decisions a judge will press on

1. **SQLite, not a cloud database.** Offline, free, zero setup, one file to back up. Cost: single writer,
   which is irrelevant for one person's notes. WAL keeps the dashboard readable while the server writes.
2. **Local embeddings, not a hosted API.** No key, no per-query cost, no third party reading project
   notes, and nothing to fail on stage. Cost: a 60 MB model download once, and slightly weaker recall
   than a large hosted model. A hashed lexical fallback exists so it runs with no model at all.
3. **Explicit sharing, not one global namespace.** Silent leakage is what makes memory layers untrustworthy.
   A share is one row, the item keeps its origin, every result is labelled with where it came from.

## What to say when asked "where is the cloud?"

"Nothing here runs on AWS, and that is a decision, not an oversight. The core claim is that an assistant
can hold project-scoped memory with no account and no network. Putting the store in RDS or the embeddings
in Bedrock would add a credential and a failure mode to a live demo without making the idea better. The
AWS-shaped extension is S3 for encrypted backup of the SQLite file, and Bedrock as an optional embedding
backend behind the same interface - both listed as not built."

## Numbers

- 7 MCP tools, 14 tests, 4 dashboard screens, ~1,900 lines of Python (package, tests, demo) plus ~800 of HTML/CSS/JS.
- Cold start: model download once (~60 MB), then ~1 s to open the database.
- Search: one dot product per candidate item inside one project.

## Repo

`github.com/ptlrudra0/contextbridge` - README (architecture and decisions), `docs/DEMO.md` (live script),
`demo/transcript.txt` (the verified run), `tests/` (isolation and sharing).
