"""Command line for capture and inspection, plus the local dashboard server."""

from __future__ import annotations

import argparse
import json
import sys

from .store import Store


def _print(obj) -> None:
    print(json.dumps(obj, indent=2, ensure_ascii=False))


def cmd_projects(store: Store, args) -> None:
    rows = store.list_projects()
    if not rows:
        print("no projects yet. create one: contextbridge new-project \"Project name\"")
        return
    width = max(len(r["name"]) for r in rows)
    for r in rows:
        print(
            f"{r['name']:<{width}}  {r['item_count']:>2} items  "
            f"{r['shared_in']} in / {r['shared_out']} out  {r['id']}"
        )


def cmd_save(store: Store, args) -> None:
    body = args.body
    if body in (None, "-"):
        body = sys.stdin.read()
    item = store.save_item(args.project, args.title, body, kind=args.kind, tags=args.tags)
    _print(item)


def cmd_search(store: Store, args) -> None:
    results = store.search(args.project, args.query, limit=args.limit)
    if not results:
        print("no matches inside this project")
        return
    for r in results:
        origin = f" [shared from {r['shared_from']}]" if r["shared"] else ""
        print(f"{r['score']:.3f}  {r['title']}{origin}")
        print(f"       {r['kind']} · {r['created_at'][:10]} · {r['id']}")
        snippet = " ".join(r["body"].split())[:160]
        print(f"       {snippet}")
        print()


def cmd_pack(store: Store, args) -> None:
    print(store.context_pack(args.project, args.topic, limit=args.limit))


def cmd_share(store: Store, args) -> None:
    _print(store.share_item(args.item, args.to, note=args.note or ""))


def cmd_shares(store: Store, args) -> None:
    rows = store.list_shares(args.project)
    if not rows:
        print("no shares yet")
        return
    for r in rows:
        note = f"  note: {r['note']}" if r["note"] else ""
        print(f"{r['from_project']} -> {r['to_project']}: {r['title']}{note}")


def cmd_inspect(store: Store, args) -> None:
    stats = store.stats()
    print(f"database : {stats['db_path']}")
    print(f"embedder : {stats['embedder']} ({stats['dim']} dims)")
    print(f"totals   : {stats['projects']} projects, {stats['items']} items, "
          f"{stats['shares']} shares, {stats['searches']} searches")
    print()
    for p in store.list_projects():
        print(f"* {p['name']}  ({p['item_count']} items, {p['shared_in']} shared in)")
        for it in store.project_items(p["id"]):
            tag = "  <shared>" if it["shared_in"] else ""
            print(f"    - [{it['kind']}] {it['title']}  {it['id']}{tag}")
    print()
    for s in store.list_shares():
        print(f"share: {s['from_project']} -> {s['to_project']}  {s['title']}")


def cmd_mcp(store: Store, args) -> None:
    from .server import build_server

    build_server(str(store.path)).run("stdio")


def cmd_sync(store: Store, args) -> None:
    """Push, pull or inspect the optional S3 copy of this memory store."""
    from . import s3sync

    cfg = s3sync.SyncConfig.from_env(bucket=args.bucket, prefix=args.prefix)
    if args.action == "status":
        _print(s3sync.status(cfg))
        return
    if cfg is None:
        print(
            "S3 sync is not configured.\n"
            "Set CONTEXTBRIDGE_S3_BUCKET (and optionally CONTEXTBRIDGE_S3_PREFIX,\n"
            "CONTEXTBRIDGE_S3_REGION), then supply credentials the usual AWS way:\n"
            "AWS_ACCESS_KEY_ID / AWS_SECRET_ACCESS_KEY, or ~/.aws/credentials.\n"
            "Local-only mode needs none of this and keeps working as before."
        )
        raise SystemExit(2)
    if args.action == "push":
        out = s3sync.push(store.path, cfg)
    elif args.action == "pull":
        out = s3sync.pull(store.path, cfg)
        Store(store.path)  # re-embed anything the merge brought in
    else:
        out = s3sync.sync(store.path, cfg)
        Store(store.path)
    _print(out)


def cmd_serve(store: Store, args) -> None:
    from .dashboard import serve

    serve(store, host=args.host, port=args.port)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="contextbridge",
        description="Project-aware memory for AI clients, over MCP.",
    )
    p.add_argument("--db", help="database file (default: ~/.contextbridge/contextbridge.db)")
    sub = p.add_subparsers(dest="command", required=True)

    sp = sub.add_parser("projects", help="list projects")
    sp.set_defaults(func=cmd_projects)

    sp = sub.add_parser("new-project", help="create a project")
    sp.add_argument("name")
    sp.add_argument("-d", "--description", default="")

    def _new_project(store: Store, args) -> None:
        _print(store.create_project(args.name, args.description))

    sp.set_defaults(func=_new_project)

    sp = sub.add_parser("save", help="save a context item")
    sp.add_argument("--project", required=True)
    sp.add_argument("--title", required=True)
    sp.add_argument("--body", help="item text; omit or '-' to read stdin")
    sp.add_argument("--kind", default="note", help="decision | constraint | finding | note")
    sp.add_argument("--tags", default="")
    sp.set_defaults(func=cmd_save)

    sp = sub.add_parser("search", help="search inside one project")
    sp.add_argument("query")
    sp.add_argument("--project", required=True)
    sp.add_argument("-n", "--limit", type=int, default=5)
    sp.set_defaults(func=cmd_search)

    sp = sub.add_parser("pack", help="print a context pack")
    sp.add_argument("--project", required=True)
    sp.add_argument("--topic", default=None)
    sp.add_argument("-n", "--limit", type=int, default=8)
    sp.set_defaults(func=cmd_pack)

    sp = sub.add_parser("share", help="share an item into another project")
    sp.add_argument("--item", required=True)
    sp.add_argument("--to", required=True)
    sp.add_argument("--note", default="")
    sp.set_defaults(func=cmd_share)

    sp = sub.add_parser("shares", help="list shares")
    sp.add_argument("--project", default=None)
    sp.set_defaults(func=cmd_shares)

    sp = sub.add_parser("inspect", help="show what is stored where")
    sp.set_defaults(func=cmd_inspect)

    sp = sub.add_parser("sync", help="push/pull this memory store through S3")
    sp.add_argument("action", choices=["push", "pull", "sync", "status"])
    sp.add_argument("--bucket", default=None, help="override CONTEXTBRIDGE_S3_BUCKET")
    sp.add_argument("--prefix", default=None, help="override CONTEXTBRIDGE_S3_PREFIX")
    sp.set_defaults(func=cmd_sync)

    sp = sub.add_parser("serve", help="run the local dashboard")
    sp.add_argument("--host", default="127.0.0.1")
    sp.add_argument("--port", type=int, default=8765)
    sp.set_defaults(func=cmd_serve)

    sp = sub.add_parser("mcp", help="run the MCP server on stdio")
    sp.set_defaults(func=cmd_mcp)

    return p


def main(argv: list[str] | None = None) -> None:
    args = build_parser().parse_args(argv)
    store = Store(args.db)
    args.func(store, args)


if __name__ == "__main__":
    main()
