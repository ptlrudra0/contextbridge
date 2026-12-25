"""Command line for capture, curation, inspection and the local dashboard."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from . import importers, pipeline
from .events import EventRepository
from .privacy import normalize_domain
from .store import Store

TRUE_WORDS = {"on", "true", "1", "yes", "enable", "enabled"}
FALSE_WORDS = {"off", "false", "0", "no", "disable", "disabled"}


def _print(obj) -> None:
    print(json.dumps(obj, indent=2, ensure_ascii=False))


def _parse_bool(value: str) -> bool:
    word = str(value or "").strip().lower()
    if word in TRUE_WORDS:
        return True
    if word in FALSE_WORDS:
        return False
    raise ValueError(f"expected on/off, got {value!r}")


def _split_list(value: str) -> list[str]:
    return [part.strip() for part in str(value or "").replace("\n", ",").split(",") if part.strip()]


def _token_source(store: Store) -> str:
    if os.environ.get("CONTEXTBRIDGE_API_TOKEN"):
        return "env"
    con = store._con()
    try:
        stored = con.execute("SELECT 1 FROM settings WHERE key = 'api_token_hash'").fetchone()
    finally:
        con.close()
    return "stored" if stored else "none"


# ----------------------------------------------------------------- projects


def cmd_projects(store: Store, args) -> None:
    rows = store.list_projects()
    if not rows:
        print('no projects yet. create one: contextbridge new-project "Project name"')
        return
    width = max(len(r["name"]) for r in rows)
    for r in rows:
        extra = ""
        if r.get("auto_capture") is False:
            extra += "  [auto-capture off]"
        if r.get("keywords"):
            extra += f"  keywords: {', '.join(r['keywords'])}"
        print(
            f"{r['name']:<{width}}  {r['item_count']:>2} items  "
            f"{r['shared_in']} in / {r['shared_out']} out  {r['id']}{extra}"
        )


def cmd_new_project(store: Store, args) -> None:
    project = store.create_project(
        args.name,
        args.description,
        keywords=args.keywords or "",
        auto_capture=not args.no_auto,
        allowed_sources=args.sources or "",
    )
    _print(project)


def cmd_project_policy(store: Store, args) -> None:
    fields: dict = {}
    if args.rename:
        fields["name"] = args.rename
    if args.description is not None:
        fields["description"] = args.description
    if args.keywords is not None:
        fields["keywords"] = args.keywords
    if args.auto_capture is not None:
        fields["auto_capture"] = _parse_bool(args.auto_capture)
    if args.sources is not None:
        value = args.sources.strip()
        fields["allowed_sources"] = "" if value.lower() in ("", "all", "*") else value
    if not fields:
        _print(store.require_project(args.project))
        return
    _print(store.update_project(args.project, **fields))


def cmd_keywords(store: Store, args) -> None:
    project = store.require_project(args.project)
    if args.suggest:
        suggestions = store.suggest_keywords(project["id"], limit=args.limit)
        print("suggested keywords from this project's memory (not saved):")
        if not suggestions:
            print("  (nothing obvious yet)")
        for word in suggestions:
            print(f"  - {word}")
        return
    current = list(project.get("keywords") or [])
    if args.add is None and args.set is None and args.remove is None:
        print(", ".join(current) if current else "(no keywords)")
        return
    if args.set is not None:
        next_words = _split_list(args.set)
    else:
        next_words = list(current)
        if args.remove is not None:
            remove = {w.lower() for w in _split_list(args.remove)}
            next_words = [w for w in next_words if w.lower() not in remove]
        if args.add is not None:
            for word in _split_list(args.add):
                if word.lower() not in {w.lower() for w in next_words}:
                    next_words.append(word)
    updated = store.update_project(project["id"], keywords=next_words)
    _print({"project": updated["name"], "keywords": updated.get("keywords", [])})


# -------------------------------------------------------------------- save/search/share


def cmd_save(store: Store, args) -> None:
    body = args.body
    if body in (None, "-"):
        body = sys.stdin.read()
    item = pipeline.save_manual(
        store,
        args.project,
        args.title,
        body,
        kind=args.kind,
        tags=args.tags,
        status=args.status or None,
        source="cli",
        source_app="ContextBridge CLI",
        url=args.url or "",
    )
    _print(item)


def cmd_search(store: Store, args) -> None:
    results = store.search(args.project, args.query, limit=args.limit)
    if not results:
        print("no matches inside this project")
        return
    for r in results:
        origin = f" [shared from {r['shared_from']}]" if r["shared"] else ""
        print(f"{r['score']:.3f}  {r['title']}{origin}")
        print(f"       {r['kind']} · {r.get('status', '')} · {r['created_at'][:10]} · {r['id']}")
        snippet = " ".join(r["body"].split())[:160]
        print(f"       {snippet}")
        print()


def cmd_pack(store: Store, args) -> None:
    print(store.context_pack(args.project, args.topic, limit=args.limit))


def cmd_share(store: Store, args) -> None:
    _print(store.share_item(args.item, args.to, note=args.note or ""))


def cmd_unshare(store: Store, args) -> None:
    _print(store.unshare_item(args.item, args.to or None))


def cmd_shares(store: Store, args) -> None:
    rows = store.list_shares(args.project)
    if not rows:
        print("no shares yet")
        return
    for r in rows:
        note = f"  note: {r['note']}" if r["note"] else ""
        print(f"{r['from_project']} -> {r['to_project']}: {r['title']}{note}")


# ------------------------------------------------------------------ events


def _event_line(store: Store, event: dict) -> str:
    meta = event.get("metadata") or {}
    bits = [f"[{event.get('status')}]", event.get("title") or "(untitled)", f"({event.get('id')})"]
    src = event.get("source_kind") or event.get("source") or "capture"
    bits.append(f"· {src}")
    project_id = event.get("project_id")
    if project_id:
        project = store.get_project(project_id)
        bits.append(f"-> {project['name'] if project else project_id}")
    return " ".join(str(b) for b in bits)


def cmd_inbox(store: Store, args) -> None:
    events = pipeline.list_inbox(store, limit=args.limit)
    if args.json:
        _print(events)
        return
    if not events:
        print("inbox is empty — nothing waiting for a decision")
        return
    for event in events:
        meta = event.get("metadata") or {}
        print(_event_line(store, event))
        suggested = meta.get("suggested_project")
        if suggested:
            print(f"  suggested: {suggested}")
        scores = meta.get("classification_scores") or {}
        if scores:
            print("  scores: " + ", ".join(f"{k}={float(v):.2f}" for k, v in scores.items()))
        if event.get("classification_reason"):
            print(f"  reason: {event['classification_reason']}")
        excerpt = " ".join((event.get("content") or "").split())[:160]
        if excerpt:
            print(f"  text: {excerpt}")
        print()


def cmd_events(store: Store, args) -> None:
    repo = EventRepository(store)
    status = None if args.status in (None, "all") else args.status
    events = repo.list(status=status, project=args.project or None, limit=args.limit, offset=args.offset)
    if args.json:
        _print(events)
        return
    if not events:
        print("no capture events match")
        return
    for event in events:
        print(_event_line(store, event))
        reason = event.get("classification_reason") or event.get("error") or ""
        if reason:
            print(f"  {reason}")
        if event.get("url"):
            print(f"  {event['url']}")
        excerpt = " ".join((event.get("content") or "").split())[:140]
        if excerpt:
            print(f"  {excerpt}")
        print()


def cmd_classify(store: Store, args) -> None:
    if not args.dismiss and not args.project:
        raise ValueError("provide --project NAME to file the event, or --dismiss to ignore it")
    result = pipeline.classify_event(
        store,
        args.event,
        None if args.dismiss else args.project,
        learn=not args.no_learn,
        note=args.note or "",
    )
    _print(
        {
            "event": {
                "id": (result.get("event") or {}).get("id"),
                "status": (result.get("event") or {}).get("status"),
                "project_id": (result.get("event") or {}).get("project_id"),
                "classification_reason": (result.get("event") or {}).get("classification_reason"),
            },
            "dismissed": result.get("dismissed"),
            "items": [
                {"id": it["id"], "title": it["title"], "kind": it["kind"], "status": it["status"]}
                for it in result.get("items") or []
            ],
            "feedback": (result.get("feedback") or {}).get("id") if result.get("feedback") else None,
        }
    )


def cmd_process(store: Store, args) -> None:
    repo = EventRepository(store)
    results = pipeline.process_pending(store, limit=args.limit)
    summary = []
    for entry in results:
        event_id = entry.get("event_id")
        event = repo.get(event_id) if event_id else None
        summary.append(
            {
                "event_id": event_id,
                "status": entry.get("status") or (event or {}).get("status"),
                "project_id": (event or {}).get("project_id"),
                "title": (event or {}).get("title") or "",
                "items": entry.get("items", 0),
                "reason": entry.get("reason") or (event or {}).get("classification_reason") or "",
            }
        )
    _print({"processed": len(summary), "results": summary})


def cmd_reprocess(store: Store, args) -> None:
    result = pipeline.process_event(store, args.event)
    event = result.get("event") or {}
    _print(
        {
            "event": {
                "id": event.get("id"),
                "status": event.get("status"),
                "project_id": event.get("project_id"),
                "classification_reason": event.get("classification_reason"),
            },
            "items": [
                {"id": it["id"], "title": it["title"], "kind": it["kind"], "status": it["status"]}
                for it in result.get("items") or []
            ],
            "reason": result.get("reason") or "",
            "error": result.get("error") or "",
        }
    )


def cmd_delete_item(store: Store, args) -> None:
    if not store.get_item(args.item):
        raise ValueError(f"unknown item {args.item!r}")
    _print({"item_id": args.item, "deleted": store.delete_item(args.item)})


def cmd_delete_event(store: Store, args) -> None:
    result = pipeline.delete_event(store, args.event, delete_items=not args.keep_items)
    if not result.get("deleted"):
        raise ValueError(f"unknown event {args.event!r}")
    _print(result)


def cmd_delete_project(store: Store, args) -> None:
    _print(store.delete_project(args.project))


# ------------------------------------------------------------------ ingest/import


def cmd_ingest(store: Store, args) -> None:
    if args.file:
        raw = Path(args.file).read_text(encoding="utf-8-sig")
    else:
        raw = sys.stdin.read()
    if not raw.strip():
        raise ValueError("empty input: pass --file or pipe JSON on stdin")
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError(f"invalid JSON: {exc}") from None
    if isinstance(data, dict) and isinstance(data.get("events"), list):
        payloads = data["events"]
    elif isinstance(data, list):
        payloads = data
    elif isinstance(data, dict):
        payloads = [data]
    else:
        raise ValueError("payload must be a JSON object or list of objects")
    summary = {"total": len(payloads), "accepted": 0, "duplicates": 0, "rejected": 0, "results": []}
    for payload in payloads:
        if not isinstance(payload, dict):
            summary["rejected"] += 1
            summary["results"].append({"accepted": False, "reason": "payload is not an object"})
            continue
        result = pipeline.ingest(store, payload, process=not args.no_process)
        event = result.get("event") or {}
        summary["results"].append(
            {
                "accepted": bool(result.get("accepted")),
                "duplicate": bool(result.get("duplicate")),
                "status": result.get("status"),
                "reason": result.get("reason"),
                "event_id": event.get("id"),
                "project_id": event.get("project_id"),
                "title": event.get("title"),
                "items": len(result.get("items") or []),
            }
        )
        if result.get("accepted"):
            summary["accepted"] += 1
            if result.get("duplicate"):
                summary["duplicates"] += 1
        else:
            summary["rejected"] += 1
    _print(summary)


def _cmd_import(store: Store, args, source: str) -> None:
    text = Path(args.file).read_text(encoding="utf-8-sig")
    summary = importers.import_export(store, text, source=source, process=not args.no_process, limit=args.limit)
    if not args.verbose:
        summary = {k: v for k, v in summary.items() if k != "events"}
    _print(summary)


def cmd_import_chatgpt(store: Store, args) -> None:
    _cmd_import(store, args, "chatgpt")


def cmd_import_claude(store: Store, args) -> None:
    _cmd_import(store, args, "claude")


# ------------------------------------------------------------------ settings


def cmd_settings(store: Store, args) -> None:
    if args.reset:
        _print(store.reset_settings())
        return
    patch: dict = {}
    if args.pause and args.resume:
        raise ValueError("choose either --pause or --resume")
    if args.pause:
        patch["capture_paused"] = True
    elif args.resume:
        patch["capture_paused"] = False
    if args.source:
        sources: dict[str, bool] = {}
        for item in args.source:
            if "=" not in item:
                raise ValueError(f"--source expects NAME=on|off, got {item!r}")
            name, value = item.split("=", 1)
            sources[name.strip()] = _parse_bool(value)
        patch["sources"] = sources
    if args.excluded is not None:
        patch["excluded_domains"] = _split_list(args.excluded)
    if args.redact is not None:
        patch["redact_secrets"] = _parse_bool(args.redact)
    if args.auto_threshold is not None:
        patch["auto_assign_threshold"] = args.auto_threshold
    if args.auto_margin is not None:
        patch["auto_assign_margin"] = args.auto_margin
    if args.relevance_threshold is not None:
        patch["relevance_threshold"] = args.relevance_threshold
    if patch:
        _print(store.update_settings(patch))
    else:
        _print(store.get_settings())


def cmd_pause(store: Store, args) -> None:
    settings = store.update_settings({"capture_paused": True})
    print(f"capture paused: {settings['capture_paused']} (manual saves still work)")


def cmd_resume(store: Store, args) -> None:
    settings = store.update_settings({"capture_paused": False})
    print(f"capture paused: {settings['capture_paused']}")


def cmd_source(store: Store, args) -> None:
    enabled = _parse_bool(args.state)
    settings = store.update_settings({"sources": {args.name: enabled}})
    _print(settings["sources"])


def cmd_exclude(store: Store, args) -> None:
    domain = normalize_domain(args.domain)
    if not domain or any(ch in domain for ch in " /\\"):
        raise ValueError(f"invalid domain {args.domain!r}")
    current = list(store.get_settings().get("excluded_domains") or [])
    if args.remove:
        current = [d for d in current if d != domain]
    elif domain not in current:
        current.append(domain)
    settings = store.update_settings({"excluded_domains": current})
    _print({"excluded_domains": settings["excluded_domains"]})


def cmd_token(store: Store, args) -> None:
    actions = sum(bool(x) for x in (args.rotate, args.set is not None, args.clear))
    if actions > 1:
        raise ValueError("choose only one of --rotate, --set, --clear")
    if args.rotate:
        token = store.rotate_api_token()
        _print(
            {
                "token": token,
                "note": "Copy this token now; only its hash is stored. Set CONTEXTBRIDGE_API_TOKEN to override.",
                "token_source": _token_source(store),
            }
        )
        return
    if args.set is not None:
        store.set_api_token(args.set)
        _print({"ok": True, "token_source": _token_source(store)})
        return
    if args.clear:
        store.clear_api_token()
        _print({"ok": True, "cleared_stored_token": True, "token_source": _token_source(store)})
        return
    _print({"has_token": store.has_api_token(), "token_source": _token_source(store)})


# ------------------------------------------------------------------ relations


def cmd_relations(store: Store, args) -> None:
    rows = store.list_relations(project=args.project or None, item_id=args.item or None, relation=args.relation or None)
    if args.json:
        _print(rows)
        return
    if not rows:
        print("no relations")
        return
    for r in rows:
        note = f"  ({r['note']})" if r.get("note") else ""
        print(
            f"{r['from_title']}  --{r['relation']}-->  {r['to_title']}  "
            f"[{float(r.get('confidence') or 0):.2f}]{note}"
        )


def cmd_relate(store: Store, args) -> None:
    _print(
        store.add_relation(
            args.from_item,
            args.to_item,
            args.relation,
            confidence=args.confidence,
            note=args.note or "",
        )
    )


# ------------------------------------------------------------------ export/status


def cmd_export(store: Store, args) -> None:
    data = store.export_data(args.project or None, include_events=not args.no_events)
    if args.output:
        Path(args.output).write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"exported {len(data['items'])} items, {len(data['events'])} events to {args.output}")
    else:
        _print(data)


def cmd_status(store: Store, args) -> None:
    projects = store.list_projects()
    statuses = [store.project_status(p["id"]) for p in projects]
    stats = store.stats()
    if args.json:
        _print({"stats": stats, "projects": statuses})
        return
    print(f"database : {stats['db_path']}")
    print(f"embedder : {stats['embedder']} ({stats['dim']} dims)")
    print(
        f"totals   : {stats['projects']} projects, {stats['active_items']} active items "
        f"({stats['superseded_items']} superseded), {stats['shares']} shares, "
        f"{stats['relations']} relations, {stats['capture_events']} captures"
    )
    print(
        f"attention: {stats['inbox']} in inbox, {stats['events_pending']} pending capture(s)"
    )
    for st in statuses:
        proj = st["project"]
        counts = st["counts"]
        kw = ", ".join(proj.get("keywords") or []) or "(none)"
        print()
        print(
            f"* {proj['name']}  {counts['items_active']} active, {counts['items_superseded']} superseded, "
            f"{counts['conflicts']} conflict(s), {counts['feedback']} learned correction(s)"
        )
        print(f"  keywords: {kw}")
        if proj.get("auto_capture") is False:
            print("  auto-capture: off")
        if proj.get("allowed_sources"):
            print(f"  allowed sources: {', '.join(proj['allowed_sources'])}")
        for key, label in (
            ("decisions", "decision"),
            ("open_questions", "question"),
            ("ai_suggestions", "ai suggestion"),
            ("possible_ideas", "idea"),
        ):
            for item in st.get(key) or []:
                print(f"    - [{label}] {item['title']}")
        for conflict in st.get("conflicts") or []:
            print(f"    ! conflict: {conflict['from_title']} contradicts {conflict['to_title']}")


def cmd_inspect(store: Store, args) -> None:
    stats = store.stats()
    print(f"database : {stats['db_path']}")
    print(f"embedder : {stats['embedder']} ({stats['dim']} dims)")
    print(
        f"totals   : {stats['projects']} projects, {stats['active_items']} active items, "
        f"{stats['shares']} shares, {stats['searches']} searches"
    )
    print(
        f"captures : {stats['capture_events']} events ({stats['inbox']} in inbox, "
        f"{stats['events_pending']} pending)"
    )
    print()
    for p in store.list_projects():
        print(f"* {p['name']}  ({p['item_count']} items, {p['shared_in']} shared in)")
        for it in store.project_items(p["id"]):
            tag = "  <shared>" if it["shared_in"] else ""
            flag = "  (superseded)" if it.get("superseded_by") else ""
            print(
                f"    - [{it['kind']}/{it.get('status', '')}] {it['title']}  "
                f"{it['id']}{tag}{flag}"
            )
    print()
    for s in store.list_shares():
        print(f"share: {s['from_project']} -> {s['to_project']}  {s['title']}")


# ------------------------------------------------------------------ cloud sync


def cmd_sync(store: Store, args) -> None:
    from . import s3sync

    action = args.action or "sync"
    if action == "status":
        _print(s3sync.status())
        return
    if action == "push":
        _print(s3sync.push(str(store.path)))
        return
    if action == "pull":
        result = s3sync.pull(str(store.path))
        if result.get("reindex_needed", True):
            result["reindexed"] = store.ensure_index()
        _print(result)
        return
    result = s3sync.sync(str(store.path))
    if result["pull"].get("reindex_needed", True):
        result["reindexed"] = store.ensure_index()
    _print(result)


# ------------------------------------------------------------------ server/mcp


def cmd_mcp(store: Store, args) -> None:
    from .server import build_server

    build_server(str(store.path)).run("stdio")


def cmd_serve(store: Store, args) -> None:
    from .dashboard import serve

    serve(store, host=args.host, port=args.port)


# ------------------------------------------------------------------ parser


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
    sp.add_argument("--keywords", default="", help="comma-separated project keywords")
    sp.add_argument("--no-auto", action="store_true", help="disable automatic capture into this project")
    sp.add_argument("--sources", default="", help="allowed source categories: web,youtube,ai_chat,manual (empty = all)")
    sp.set_defaults(func=cmd_new_project)

    sp = sub.add_parser("project-policy", help="update a project's description, keywords, auto-capture or allowed sources")
    sp.add_argument("project")
    sp.add_argument("--rename", default=None)
    sp.add_argument("--description", default=None)
    sp.add_argument("--keywords", default=None)
    sp.add_argument("--auto-capture", default=None, metavar="on|off")
    sp.add_argument("--sources", default=None, help="comma-separated allowed sources, or 'all'")
    sp.set_defaults(func=cmd_project_policy)

    sp = sub.add_parser("keywords", help="show, edit or suggest keywords for a project")
    sp.add_argument("project")
    sp.add_argument("--add", default=None)
    sp.add_argument("--remove", default=None)
    sp.add_argument("--set", default=None)
    sp.add_argument("--suggest", action="store_true", help="suggest keywords from existing memory without saving")
    sp.add_argument("--limit", type=int, default=10)
    sp.set_defaults(func=cmd_keywords)

    sp = sub.add_parser("save", help="save a context item")
    sp.add_argument("--project", required=True)
    sp.add_argument("--title", required=True)
    sp.add_argument("--body", help="item text; omit or '-' to read stdin")
    sp.add_argument("--kind", default="note", help="decision | constraint | requirement | finding | question | implementation | idea | note")
    sp.add_argument("--status", default=None, help="override curated status, e.g. confirmed_decision, ai_suggestion")
    sp.add_argument("--tags", default="")
    sp.add_argument("--url", default="")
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

    sp = sub.add_parser("unshare", help="remove explicit sharing of an item")
    sp.add_argument("item")
    sp.add_argument("--to", default=None, help="only remove the share to this project (default: all)")
    sp.set_defaults(func=cmd_unshare)

    sp = sub.add_parser("shares", help="list shares")
    sp.add_argument("--project", default=None)
    sp.set_defaults(func=cmd_shares)

    sp = sub.add_parser("inbox", help="list low-confidence captures waiting for review")
    sp.add_argument("--limit", type=int, default=50)
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=cmd_inbox)

    sp = sub.add_parser("events", help="list raw capture events")
    sp.add_argument("--status", default=None, help="pending | processed | needs_review | filtered | duplicate | failed | all")
    sp.add_argument("--project", default=None)
    sp.add_argument("--limit", type=int, default=30)
    sp.add_argument("--offset", type=int, default=0)
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=cmd_events)

    sp = sub.add_parser("classify", help="assign an inbox event to a project or dismiss it")
    sp.add_argument("event")
    sp.add_argument("--project", default=None)
    sp.add_argument("--dismiss", action="store_true")
    sp.add_argument("--no-learn", action="store_true", help="do not record this correction for future classification")
    sp.add_argument("--note", default="")
    sp.set_defaults(func=cmd_classify)

    sp = sub.add_parser("process", help="process pending capture events")
    sp.add_argument("--limit", type=int, default=50)
    sp.set_defaults(func=cmd_process)

    sp = sub.add_parser("reprocess", help="reclassify and re-curate one event")
    sp.add_argument("event")
    sp.set_defaults(func=cmd_reprocess)

    sp = sub.add_parser("ingest", help="store a raw capture payload (JSON object or list) from file or stdin")
    sp.add_argument("--file", default=None)
    sp.add_argument("--no-process", action="store_true", help="store only; leave pending for later processing")
    sp.set_defaults(func=cmd_ingest)

    for name, source, func in (
        ("import-chatgpt", "chatgpt", cmd_import_chatgpt),
        ("import-claude", "claude", cmd_import_claude),
    ):
        sp = sub.add_parser(name, help=f"import conversations from a {source.title()} data export")
        sp.add_argument("file")
        sp.add_argument("--no-process", action="store_true")
        sp.add_argument("--limit", type=int, default=None)
        sp.add_argument("--verbose", action="store_true", help="include per-event results")
        sp.set_defaults(func=func)

    sp = sub.add_parser("settings", help="show or change capture/privacy settings")
    sp.add_argument("--pause", action="store_true")
    sp.add_argument("--resume", action="store_true")
    sp.add_argument("--source", action="append", default=[], metavar="NAME=on|off")
    sp.add_argument("--excluded", default=None, help="comma-separated excluded domains (replaces the list)")
    sp.add_argument("--redact", choices=["on", "off"], default=None)
    sp.add_argument("--auto-threshold", type=float, default=None)
    sp.add_argument("--auto-margin", type=float, default=None)
    sp.add_argument("--relevance-threshold", type=float, default=None)
    sp.add_argument("--reset", action="store_true", help="restore default settings (keeps API token)")
    sp.set_defaults(func=cmd_settings)

    sp = sub.add_parser("pause", help="pause automatic capture")
    sp.set_defaults(func=cmd_pause)

    sp = sub.add_parser("resume", help="resume automatic capture")
    sp.set_defaults(func=cmd_resume)

    sp = sub.add_parser("source", help="turn one automatic capture source on or off")
    sp.add_argument("name", help="web | youtube | ai_chat | manual")
    sp.add_argument("state", help="on | off")
    sp.set_defaults(func=cmd_source)

    sp = sub.add_parser("exclude", help="add or remove an excluded domain")
    sp.add_argument("domain")
    sp.add_argument("--remove", action="store_true")
    sp.set_defaults(func=cmd_exclude)

    sp = sub.add_parser("token", help="show, rotate, set or clear the API token")
    sp.add_argument("--rotate", action="store_true")
    sp.add_argument("--set", default=None, metavar="TOKEN")
    sp.add_argument("--clear", action="store_true")
    sp.set_defaults(func=cmd_token)

    sp = sub.add_parser("relations", help="list item relations (duplicate, contradicts, supersedes, related)")
    sp.add_argument("--project", default=None)
    sp.add_argument("--item", default=None)
    sp.add_argument("--relation", default=None)
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=cmd_relations)

    sp = sub.add_parser("relate", help="manually add a relation between two items in the same project")
    sp.add_argument("from_item")
    sp.add_argument("to_item")
    sp.add_argument("--relation", default="related")
    sp.add_argument("--confidence", type=float, default=0.8)
    sp.add_argument("--note", default="")
    sp.set_defaults(func=cmd_relate)

    sp = sub.add_parser("delete-item", help="delete one curated item")
    sp.add_argument("item")
    sp.set_defaults(func=cmd_delete_item)

    sp = sub.add_parser("delete-event", help="delete one raw capture event")
    sp.add_argument("event")
    sp.add_argument("--keep-items", action="store_true", help="keep curated items derived from the capture")
    sp.set_defaults(func=cmd_delete_event)

    sp = sub.add_parser("delete-project", help="delete a project with its items and shares")
    sp.add_argument("project")
    sp.set_defaults(func=cmd_delete_project)

    sp = sub.add_parser("export", help="export stored memory as JSON")
    sp.add_argument("--project", default=None)
    sp.add_argument("--output", "-o", default=None)
    sp.add_argument("--no-events", action="store_true")
    sp.set_defaults(func=cmd_export)

    sp = sub.add_parser("status", help="overview of projects, curated memory, conflicts and inbox")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=cmd_status)

    sp = sub.add_parser("inspect", help="show what is stored where")
    sp.set_defaults(func=cmd_inspect)

    sp = sub.add_parser("sync", help="optional S3 snapshot sync between machines (off unless CONTEXTBRIDGE_S3_BUCKET is set)")
    sp.add_argument("action", nargs="?", default="sync", choices=["sync", "push", "pull", "status"])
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
    try:
        args.func(store, args)
    except (ValueError, RuntimeError, FileNotFoundError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        raise SystemExit(2) from None


if __name__ == "__main__":
    main()
