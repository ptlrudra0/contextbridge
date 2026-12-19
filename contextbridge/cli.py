"""Command line for capture and inspection, plus the local dashboard server."""

from __future__ import annotations

import argparse
import json
import sys

from . import config
from .cloud import make_store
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


def cmd_serve(store: Store, args) -> None:
    from .dashboard import serve

    serve(store, host=args.host, port=args.port)


def cmd_use_project(store: Store, args) -> None:
    project = store.require_project(args.project)
    config.set_active_project(project["id"], project["name"])
    print(f"active project is now {project['name']} ({project['id']})")
    print("every capture path saves here until you change it")


def cmd_active_project(store: Store, args) -> None:
    active = config.active_project()
    if not active:
        print('no active project yet. set one: contextbridge use-project "Project name"')
        return
    print(f"{active['name']}  {active['id']}")


def cmd_layers(store: Store, args) -> None:
    current = config.layers()
    for name, spec in config.LAYERS.items():
        mark = "on " if current[name] else "off"
        print(f"{mark}  {name:<9} {spec['what']}")
    print()
    print(f"switch one: contextbridge layer <name> on|off   ({', '.join(config.LAYERS)})")


def cmd_layer(store: Store, args) -> None:
    enabled = args.state == "on"
    current = config.set_layer(args.name, enabled)
    spec = config.LAYERS[args.name]
    print(f"{args.name} is now {'on' if current[args.name] else 'off'}: {spec['what']}")
    print(f"never: {spec['never']}")


def cmd_capture(store: Store, args) -> None:
    from . import capture

    if args.text is not None:
        text = args.text.strip()
        if not text:
            raise SystemExit("nothing to save")
        project = capture.resolve_project(store, args.project)
        title = (text.splitlines()[0][:70] or "Captured note")
        _print(store.save_item(project["id"], title, text, kind="note", tags="capture,cli"))
        return
    item = capture.capture_once(store, args.project, verbose=True, allow_box=not args.no_box)
    if not item:
        print("nothing captured")
        return
    _print(item)


def cmd_capture_status(store: Store, args) -> None:
    from . import capture

    _print(capture.status())


def cmd_capture_install(store: Store, args) -> None:
    from . import capture

    if not config.active_project():
        raise SystemExit('Set an active project first: contextbridge use-project "Project name"')
    path = capture.install_startup()
    print(f"starts at login: {path}")
    print("start it now too:  python -m contextbridge.capture")


def cmd_capture_uninstall(store: Store, args) -> None:
    from . import capture

    removed = capture.uninstall_startup()
    print(f"removed {removed}" if removed else "no startup entry was installed")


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

    sp = sub.add_parser("use-project", help="set the project every capture saves into")
    sp.add_argument("project")
    sp.set_defaults(func=cmd_use_project)

    sp = sub.add_parser("active-project", help="show the project captures save into")
    sp.set_defaults(func=cmd_active_project)

    sp = sub.add_parser("layers", help="show which capture layers are on")
    sp.set_defaults(func=cmd_layers)

    sp = sub.add_parser("layer", help="switch one capture layer on or off")
    sp.add_argument("name", choices=list(config.LAYERS))
    sp.add_argument("state", choices=["on", "off"])
    sp.set_defaults(func=cmd_layer)

    sp = sub.add_parser("capture", help="capture now: selection, else clipboard, else a note")
    sp.add_argument("--project", default=None, help="override the active project")
    sp.add_argument("--text", default=None, help="save this text instead of reading the screen")
    sp.add_argument("--no-box", action="store_true", help="never open the note box")
    sp.set_defaults(func=cmd_capture)

    sp = sub.add_parser("capture-status", help="what the capture companion would do here")
    sp.set_defaults(func=cmd_capture_status)

    sp = sub.add_parser("capture-install", help="start the capture companion at login")
    sp.set_defaults(func=cmd_capture_install)

    sp = sub.add_parser("capture-uninstall", help="stop starting the companion at login")
    sp.set_defaults(func=cmd_capture_uninstall)

    sp = sub.add_parser("serve", help="run the local dashboard")
    sp.add_argument("--host", default="127.0.0.1")
    sp.add_argument("--port", type=int, default=8765)
    sp.set_defaults(func=cmd_serve)

    sp = sub.add_parser("mcp", help="run the MCP server on stdio")
    sp.set_defaults(func=cmd_mcp)

    return p


def main(argv: list[str] | None = None) -> None:
    args = build_parser().parse_args(argv)
    store = make_store(args.db)
    args.func(store, args)


if __name__ == "__main__":
    main()
