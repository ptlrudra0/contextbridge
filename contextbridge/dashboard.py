"""Local/self-hosted dashboard and JSON API over the SQLite store.

The dashboard ships as static HTML/JS with no external dependencies. The same
HTTP server exposes the capture API used by the browser extension and the
importers. For self-hosted deployments the API is protected with a bearer token
(stored hashed, or supplied through ``CONTEXTBRIDGE_API_TOKEN``).
"""

from __future__ import annotations

import json
import mimetypes
import os
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

from . import importers, pipeline
from .events import EventRepository
from .store import Store

STATIC_DIR = Path(__file__).parent / "static"
LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1", "0:0:0:0:0:0:0:1"}


class ApiError(Exception):
    def __init__(self, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


def _env_true(name: str) -> bool:
    return str(os.environ.get(name, "")).strip().lower() in ("1", "true", "yes", "on")


def _allowed_origins() -> list[str]:
    out: list[str] = []
    for name in ("CONTEXTBRIDGE_ALLOWED_ORIGINS", "CONTEXTBRIDGE_PUBLIC_ORIGIN"):
        raw = os.environ.get(name, "")
        for item in raw.split(","):
            value = item.strip().rstrip("/").lower()
            if value and value not in out:
                out.append(value)
    return out


def _event_brief(event: dict, excerpt_limit: int = 1400) -> dict:
    meta = event.get("metadata") or {}
    content = event.get("content") or ""
    brief = {
        "id": event.get("id"),
        "source": event.get("source"),
        "source_kind": event.get("source_kind"),
        "url": event.get("url"),
        "title": event.get("title"),
        "occurred_at": event.get("occurred_at"),
        "captured_at": event.get("captured_at"),
        "requested_project_id": event.get("requested_project_id"),
        "project_id": event.get("project_id"),
        "status": event.get("status"),
        "relevance": event.get("relevance"),
        "confidence": event.get("confidence"),
        "classification_reason": event.get("classification_reason"),
        "attempts": event.get("attempts"),
        "error": event.get("error"),
        "processed_at": event.get("processed_at"),
        "item_ids": event.get("item_ids") or [],
        "corrected": bool(event.get("corrected")),
        "content_excerpt": content[:excerpt_limit],
        "content_length": len(content),
        "excerpt": (content[:280] + "…") if len(content) > 280 else content,
        "metadata_summary": {
            "source_app": meta.get("source_app") if isinstance(meta, dict) else None,
            "imported_from": meta.get("imported_from") if isinstance(meta, dict) else None,
            "turns": len(meta.get("turns") or []) if isinstance(meta, dict) and isinstance(meta.get("turns"), list) else 0,
            "segments": len(meta.get("segments") or []) if isinstance(meta, dict) and isinstance(meta.get("segments"), list) else 0,
            "redactions": meta.get("redactions", 0) if isinstance(meta, dict) else 0,
            "suggested_project": meta.get("suggested_project") if isinstance(meta, dict) else None,
            "classification_scores": meta.get("classification_scores") if isinstance(meta, dict) else None,
        },
    }
    return brief


def make_handler(store: Store, require_token: bool | None = None):
    auth_mode = require_token
    max_body = int(os.environ.get("CONTEXTBRIDGE_MAX_BODY", 32 * 1024 * 1024))

    def auth_required() -> bool:
        if auth_mode is not None:
            return bool(auth_mode) and (store.has_api_token() or _env_true("CONTEXTBRIDGE_REQUIRE_TOKEN"))
        return store.has_api_token() or _env_true("CONTEXTBRIDGE_REQUIRE_TOKEN")

    class Handler(BaseHTTPRequestHandler):
        server_version = "ContextBridge/1.0"

        # ------------------------------------------------------------ helpers
        def log_message(self, fmt, *args):  # quiet
            pass

        def _origin(self) -> str:
            return (self.headers.get("Origin") or "").strip()

        def _origin_allowed(self, origin: str) -> bool:
            if not origin:
                return False
            value = origin.rstrip("/").lower()
            try:
                parsed = urlparse(value)
            except Exception:
                return False
            scheme = (parsed.scheme or "").lower()
            host = (parsed.hostname or "").lower()
            if scheme in ("chrome-extension", "moz-extension", "safari-web-extension"):
                return True
            if scheme in ("http", "https") and host in LOOPBACK_HOSTS:
                return True
            own_host = (self.headers.get("Host") or "").strip().lower()
            if scheme in ("http", "https") and own_host and parsed.netloc.lower() == own_host:
                return True
            return value in _allowed_origins()

        def _send_cors(self) -> None:
            origin = self._origin()
            if origin and self._origin_allowed(origin):
                self.send_header("Access-Control-Allow-Origin", origin)
                self.send_header("Vary", "Origin")
            elif origin:
                self.send_header("Vary", "Origin")

        def _json(self, payload, status: int = 200, extra_headers: dict | None = None) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self._send_cors()
            for key, value in (extra_headers or {}).items():
                self.send_header(key, value)
            self.end_headers()
            self.wfile.write(body)

        def _error(self, message: str, status: int = 400, extra_headers: dict | None = None) -> None:
            self._json({"error": message}, status=status, extra_headers=extra_headers)

        def _file(self, path: Path) -> None:
            try:
                resolved = path.resolve()
                static_root = STATIC_DIR.resolve()
                if static_root not in resolved.parents and resolved != static_root:
                    return self._error("not found", 404)
                if not resolved.is_file():
                    return self._error("not found", 404)
                body = resolved.read_bytes()
            except OSError:
                return self._error("not found", 404)
            ctype = mimetypes.guess_type(str(resolved))[0] or "application/octet-stream"
            self.send_response(200)
            self.send_header(
                "Content-Type",
                f"{ctype}; charset=utf-8" if ctype.startswith("text") or ctype.endswith("javascript") else ctype,
            )
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-cache")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(body)

        def _read_body(self, allow_list: bool = False):
            length_header = self.headers.get("Content-Length")
            try:
                length = int(length_header or 0)
            except ValueError:
                raise ApiError("invalid Content-Length", 400)
            if length > max_body:
                raise ApiError("request body too large", 413)
            if length == 0:
                return {}
            ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
            if ctype != "application/json":
                raise ApiError("Content-Type must be application/json", 415)
            raw = self.rfile.read(length)
            try:
                data = json.loads(raw.decode("utf-8") or "{}")
            except (UnicodeDecodeError, json.JSONDecodeError):
                raise ApiError("invalid JSON body", 400)
            if isinstance(data, list) and not allow_list:
                raise ApiError("JSON object expected", 400)
            if not isinstance(data, (dict, list)):
                raise ApiError("JSON object expected", 400)
            return data

        def _require_dict(self, data, allow_list: bool = False) -> dict:
            if allow_list and isinstance(data, list):
                return {"conversations": data}
            if not isinstance(data, dict):
                raise ApiError("JSON object expected", 400)
            return data

        def _check_mutating_request(self) -> None:
            origin = self._origin()
            if origin and not self._origin_allowed(origin):
                raise ApiError("origin not allowed", 403)
            if origin:
                mode = (self.headers.get("Sec-Fetch-Mode") or "").lower()
                if mode == "no-cors":
                    raise ApiError("cross-origin form posts are not allowed", 403)

        def _check_auth(self) -> None:
            if not auth_required():
                return
            token = ""
            auth = self.headers.get("Authorization") or ""
            if auth.lower().startswith("bearer "):
                token = auth[7:].strip()
            if not token:
                token = (self.headers.get("X-ContextBridge-Token") or "").strip()
            if not store.verify_api_token(token):
                raise ApiError("unauthorized", 401)

        def _dispatch(self, method: str) -> None:
            url = urlparse(self.path)
            path = unquote(url.path)
            parts = [p for p in path.split("/") if p]
            qs = parse_qs(url.query)
            try:
                if method == "OPTIONS":
                    return self._options()
                if method == "GET" and (path in ("/", "/index.html") or (len(parts) == 2 and parts[0] == "static")):
                    if len(parts) == 2:
                        return self._file(STATIC_DIR / parts[1])
                    return self._file(STATIC_DIR / "app.html")
                if method == "GET" and path == "/favicon.ico":
                    self.send_response(204)
                    self.end_headers()
                    return
                if method == "GET" and path == "/api/health":
                    return self._json(
                        {
                            "ok": True,
                            "service": "contextbridge",
                            "auth_required": auth_required(),
                            "version": 1,
                        }
                    )
                if path.startswith("/api/"):
                    self._check_auth()
                if method == "GET":
                    return self._get(path, parts, qs)
                if method in ("POST", "PATCH", "DELETE"):
                    self._check_mutating_request()
                    if method == "POST":
                        return self._post(path, parts, qs)
                    if method == "PATCH":
                        return self._patch(path, parts, qs)
                    return self._delete(path, parts, qs)
                return self._error("method not allowed", 405)
            except ApiError as exc:
                extra = {"WWW-Authenticate": "Bearer"} if exc.status == 401 else None
                self._json({"error": exc.message}, status=exc.status, extra_headers=extra)
            except ValueError as exc:
                self._error(str(exc), 400)
            except Exception as exc:  # keep the dashboard alive, report the error
                self._error(f"{type(exc).__name__}: {exc}", 500)

        def _options(self) -> None:
            origin = self._origin()
            if origin and not self._origin_allowed(origin):
                return self._error("origin not allowed", 403)
            self.send_response(204)
            if origin:
                self.send_header("Access-Control-Allow-Origin", origin)
                self.send_header("Vary", "Origin")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, PATCH, DELETE, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization, X-ContextBridge-Token")
            self.send_header("Access-Control-Max-Age", "600")
            self.send_header("Content-Length", "0")
            self.end_headers()

        # --------------------------------------------------------------- GET
        def _get(self, path: str, parts: list[str], qs: dict) -> None:
            if path == "/api/state":
                stats = store.stats()
                return self._json(
                    {
                        "projects": store.list_projects(),
                        "stats": stats,
                        "shares": store.list_shares(),
                        "recent": store.recent_searches(8),
                        "inbox": pipeline.list_inbox(store, limit=100),
                        "settings": store.get_settings(),
                        "has_token": store.has_api_token(),
                    }
                )
            if path == "/api/projects":
                return self._json(store.list_projects())
            if path == "/api/inbox":
                limit = int((qs.get("limit") or ["50"])[0])
                events = pipeline.list_inbox(store, limit=limit)
                return self._json([_event_brief(e) for e in events])
            if path == "/api/events":
                limit = int((qs.get("limit") or ["50"])[0])
                offset = int((qs.get("offset") or ["0"])[0])
                status = (qs.get("status") or [None])[0] or None
                project = (qs.get("project") or [None])[0] or None
                if status == "all":
                    status = None
                events = EventRepository(store).list(status=status, project=project, limit=limit, offset=offset)
                return self._json([_event_brief(e) for e in events])
            if path == "/api/settings":
                return self._json(self._settings_payload())
            if path == "/api/shares":
                return self._json(store.list_shares())
            if path == "/api/relations":
                project = (qs.get("project") or [None])[0] or None
                item_id = (qs.get("item") or [None])[0] or None
                relation = (qs.get("relation") or [None])[0] or None
                return self._json(store.list_relations(project=project, item_id=item_id, relation=relation))
            if path == "/api/search":
                project = (qs.get("project") or [""])[0]
                query = (qs.get("q") or [""])[0]
                if not project or not query:
                    raise ApiError("project and q are required", 400)
                kinds = [k for k in (qs.get("kinds") or []) if k] or None
                statuses = [s for s in (qs.get("statuses") or []) if s] or None
                include_superseded = (qs.get("include_superseded") or ["0"])[0] in ("1", "true", "yes")
                return self._json(
                    store.search(
                        project,
                        query,
                        limit=int((qs.get("limit") or ["8"])[0]),
                        kinds=kinds,
                        statuses=statuses,
                        include_superseded=include_superseded,
                    )
                )
            if path == "/api/export":
                project = (qs.get("project") or [None])[0] or None
                return self._json(store.export_data(project))
            if path == "/api/stats":
                return self._json(store.stats())
            if len(parts) >= 3 and parts[:2] == ["api", "projects"]:
                project = parts[2]
                if len(parts) == 3:
                    include_shared = (qs.get("include_shared") or ["1"])[0] not in ("0", "false")
                    include_superseded = (qs.get("include_superseded") or ["0"])[0] in ("1", "true", "yes")
                    return self._json(
                        store.project_items(project, include_shared=include_shared, include_superseded=include_superseded)
                    )
                if len(parts) == 4 and parts[3] == "items":
                    return self._json(store.project_items(project, include_superseded=True))
                if len(parts) == 4 and parts[3] == "status":
                    return self._json(store.project_status(project))
                if len(parts) == 4 and parts[3] == "relations":
                    return self._json(store.list_relations(project))
                if len(parts) == 4 and parts[3] == "export":
                    return self._json(store.export_data(project))
            if len(parts) == 3 and parts[:2] == ["api", "items"]:
                item = store.get_item(parts[2])
                if not item:
                    raise ApiError("item not found", 404)
                payload = {
                    "item": item,
                    "sources": store.list_item_sources(item["id"]),
                    "relations": store.list_relations(item_id=item["id"]),
                }
                con = store._con()
                try:
                    rows = con.execute(
                        "SELECT to_project_id, note FROM shares WHERE item_id = ?", (item["id"],)
                    ).fetchall()
                    names = []
                    for row in rows:
                        proj = store.get_project(row["to_project_id"])
                        names.append({"to_project": proj["name"] if proj else row["to_project_id"], "note": row["note"]})
                finally:
                    con.close()
                payload["shares"] = names
                return self._json(payload)
            if len(parts) == 3 and parts[:2] == ["api", "events"]:
                event = EventRepository(store).get(parts[2])
                if not event:
                    raise ApiError("event not found", 404)
                items = []
                for item_id in event.get("item_ids") or []:
                    item = store.get_item(item_id)
                    if item:
                        items.append({**item, "sources": store.list_item_sources(item_id), "relations": store.list_relations(item_id=item_id)})
                return self._json({"event": event, "items": items})
            raise ApiError("not found", 404)

        def _settings_payload(self) -> dict:
            settings = store.get_settings()
            env = bool(os.environ.get("CONTEXTBRIDGE_API_TOKEN"))
            con = store._con()
            try:
                stored = bool(
                    con.execute("SELECT 1 FROM settings WHERE key = 'api_token_hash'").fetchone()
                )
            finally:
                con.close()
            settings["api_token_set"] = store.has_api_token()
            settings["token_source"] = "env" if env else ("stored" if stored else "none")
            return settings

        # -------------------------------------------------------------- POST
        def _post(self, path: str, parts: list[str], qs: dict) -> None:
            data = self._read_body(allow_list=True)
            if path == "/api/projects":
                body = self._require_dict(data)
                project = store.create_project(
                    body.get("name", ""),
                    body.get("description", ""),
                    keywords=body.get("keywords"),
                    auto_capture=body.get("auto_capture", True),
                    allowed_sources=body.get("allowed_sources"),
                )
                return self._json(project, 201)
            if len(parts) == 4 and parts[:2] == ["api", "projects"] and parts[3] == "items":
                body = self._require_dict(data)
                item = pipeline.save_manual(
                    store,
                    parts[2],
                    body.get("title", ""),
                    body.get("body", ""),
                    kind=body.get("kind", "note"),
                    tags=body.get("tags", ""),
                    status=body.get("status") or None,
                    source="dashboard",
                    source_app="ContextBridge dashboard",
                    url=body.get("url", "") or "",
                    occurred_at=body.get("occurred_at") or None,
                )
                return self._json(item, 201)
            if path == "/api/shares":
                body = self._require_dict(data)
                share = store.share_item(body.get("item_id", ""), body.get("to_project", ""), body.get("note", ""))
                return self._json(share, 201)
            if path == "/api/unshare":
                body = self._require_dict(data)
                return self._json(store.unshare_item(body.get("item_id", ""), body.get("to_project") or None))
            if len(parts) == 4 and parts[:2] == ["api", "items"] and parts[3] == "unshare":
                body = self._require_dict(data)
                return self._json(store.unshare_item(parts[2], body.get("to_project") or None))
            if path == "/api/capture/events":
                body = self._require_dict(data)
                result = pipeline.ingest(store, body)
                return self._json(result, 201 if result.get("accepted") and not result.get("duplicate") else 200)
            if len(parts) == 4 and parts[:2] == ["api", "events"] and parts[3] == "reprocess":
                result = pipeline.process_event(store, parts[2])
                return self._json(result)
            if len(parts) == 4 and parts[:2] == ["api", "events"] and parts[3] == "classify":
                body = self._require_dict(data)
                disabled = body.get("dismiss") is True or body.get("project") is None
                result = pipeline.classify_event(
                    store,
                    parts[2],
                    None if disabled else body.get("project"),
                    learn=body.get("learn", True) is not False,
                    note=str(body.get("note") or ""),
                )
                return self._json(result)
            if len(parts) == 4 and parts[:2] == ["api", "inbox"] and parts[3] == "classify":
                body = self._require_dict(data)
                disabled = body.get("dismiss") is True or body.get("project") is None
                result = pipeline.classify_event(
                    store,
                    parts[2],
                    None if disabled else body.get("project"),
                    learn=body.get("learn", True) is not False,
                    note=str(body.get("note") or ""),
                )
                return self._json(result)
            if path == "/api/relations":
                body = self._require_dict(data)
                try:
                    confidence = float(body.get("confidence") if body.get("confidence") is not None else 0.5)
                except (TypeError, ValueError):
                    raise ApiError("confidence must be a number", 400)
                relation = store.add_relation(
                    str(body.get("from_item_id") or ""),
                    str(body.get("to_item_id") or ""),
                    str(body.get("relation") or "related"),
                    confidence,
                    str(body.get("note") or ""),
                )
                return self._json(relation, 201)
            if path == "/api/process":
                body = self._require_dict(data)
                return self._json({"processed": pipeline.process_pending(store, limit=int(body.get("limit") or 50))})
            if path in ("/api/import/chatgpt", "/api/import/claude"):
                source = path.rsplit("/", 1)[-1]
                result = self._import(source, data)
                return self._json(result, 200)
            if path == "/api/settings/token/rotate":
                token = store.rotate_api_token()
                return self._json(
                    {"token": token, "note": "Store this token now; it will not be shown in full again."},
                    201,
                )
            if path == "/api/search" and isinstance(data, dict):
                project = data.get("project", "")
                query = data.get("q", "")
                return self._json(store.search(project, query, limit=int(data.get("limit") or 8)))
            raise ApiError("not found", 404)

        def _import(self, source: str, data) -> dict:
            process = True
            limit = None
            payload = data
            if isinstance(data, dict):
                if "process" in data:
                    process = data.get("process") is not False
                if "limit" in data and data.get("limit"):
                    limit = int(data["limit"])
                if "content" in data and isinstance(data.get("content"), str):
                    try:
                        payload = json.loads(data["content"])
                    except json.JSONDecodeError:
                        raise ApiError("content must be a JSON export string", 400)
                elif "json" in data and isinstance(data.get("json"), str):
                    try:
                        payload = json.loads(data["json"])
                    except json.JSONDecodeError:
                        raise ApiError("json must be a JSON export string", 400)
                elif not any(k in data for k in ("conversations", "chats", "items", "data")):
                    payload = [data]
            return importers.import_export(store, payload, source=source, process=process, limit=limit)

        # ------------------------------------------------------------- PATCH
        def _patch(self, path: str, parts: list[str], qs: dict) -> None:
            body = self._require_dict(self._read_body())
            if path == "/api/settings":
                store.update_settings(body)
                return self._json(self._settings_payload())
            if len(parts) == 3 and parts[:2] == ["api", "projects"]:
                allowed = {"name", "description", "keywords", "auto_capture", "allowed_sources"}
                fields = {k: v for k, v in body.items() if k in allowed}
                unknown = set(body) - allowed
                if unknown:
                    raise ApiError(f"cannot update field(s): {', '.join(sorted(unknown))}", 400)
                return self._json(store.update_project(parts[2], **fields))
            if len(parts) == 3 and parts[:2] == ["api", "items"]:
                if not store.get_item(parts[2]):
                    raise ApiError("item not found", 404)
                try:
                    item = store.update_item(parts[2], **body)
                except ValueError as exc:
                    raise ApiError(str(exc), 400)
                if item is None:
                    raise ApiError("item not found", 404)
                return self._json(item)
            raise ApiError("not found", 404)

        # ------------------------------------------------------------ DELETE
        def _delete(self, path: str, parts: list[str], qs: dict) -> None:
            if path == "/api/settings/token":
                store.clear_api_token()
                return self._json({"cleared": True})
            if len(parts) == 3 and parts[:2] == ["api", "projects"]:
                return self._json(store.delete_project(parts[2]))
            if len(parts) == 3 and parts[:2] == ["api", "items"]:
                if not store.delete_item(parts[2]):
                    raise ApiError("item not found", 404)
                return self._json({"deleted": True, "item_id": parts[2]})
            if len(parts) == 3 and parts[:2] == ["api", "events"]:
                delete_items = (qs.get("delete_items") or ["1"])[0] not in ("0", "false", "no")
                result = pipeline.delete_event(store, parts[2], delete_items=delete_items)
                if not result.get("deleted"):
                    raise ApiError("event not found", 404)
                return self._json(result)
            if path == "/api/shares":
                item_id = (qs.get("item_id") or [""])[0]
                if not item_id:
                    raise ApiError("item_id is required", 400)
                to_project = (qs.get("to_project") or [None])[0] or None
                return self._json(store.unshare_item(item_id, to_project))
            raise ApiError("not found", 404)

        # ----------------------------------------------------- HTTP methods
        def do_GET(self) -> None:
            self._dispatch("GET")

        def do_POST(self) -> None:
            self._dispatch("POST")

        def do_PATCH(self) -> None:
            self._dispatch("PATCH")

        def do_DELETE(self) -> None:
            self._dispatch("DELETE")

        def do_OPTIONS(self) -> None:
            self._dispatch("OPTIONS")

    return Handler


def _worker_loop(store: Store, interval: float, stop: threading.Event) -> None:
    while not stop.wait(interval):
        try:
            pipeline.process_pending(store, limit=20)
        except Exception:
            pass


def serve(
    store: Store,
    host: str = "127.0.0.1",
    port: int = 8765,
    require_token: bool | None = None,
    worker: bool = True,
) -> None:
    public = host not in LOOPBACK_HOSTS and host not in ("localhost", "::1")
    if public and not store.has_api_token() and not _env_true("CONTEXTBRIDGE_REQUIRE_TOKEN"):
        if not _env_true("CONTEXTBRIDGE_ALLOW_INSECURE"):
            raise RuntimeError(
                "refusing to listen on a non-loopback address without an API token. "
                "Set CONTEXTBRIDGE_API_TOKEN or run `contextbridge token rotate`, "
                "or set CONTEXTBRIDGE_ALLOW_INSECURE=1 for an intentionally open demo."
            )
    httpd = ThreadingHTTPServer((host, port), make_handler(store, require_token=require_token))
    httpd.daemon_threads = True
    stop = threading.Event()
    if worker:
        interval = float(os.environ.get("CONTEXTBRIDGE_WORKER_INTERVAL", "5"))
        if interval > 0:
            threading.Thread(
                target=_worker_loop, args=(store, interval, stop), daemon=True, name="contextbridge-worker"
            ).start()
    print(f"ContextBridge dashboard: http://{host}:{port}  (Ctrl+C to stop)")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nstopped")
    finally:
        stop.set()
        httpd.server_close()
