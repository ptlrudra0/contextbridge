"""Local dashboard: four screens over the same SQLite file, no external deps."""

from __future__ import annotations

import json
import mimetypes
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from . import config
from .store import Store

STATIC_DIR = Path(__file__).parent / "static"


def make_handler(store: Store):
    class Handler(BaseHTTPRequestHandler):
        server_version = "ContextBridge/2.6"

        # ------------------------------------------------------------ helpers
        def _json(self, payload, status: int = 200) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _error(self, message: str, status: int = 400) -> None:
            self._json({"error": message}, status=status)

        def _file(self, path: Path) -> None:
            if not path.exists():
                self._error("not found", 404)
                return
            body = path.read_bytes()
            ctype = mimetypes.guess_type(str(path))[0] or "application/octet-stream"
            self.send_response(200)
            self.send_header("Content-Type", f"{ctype}; charset=utf-8" if ctype.startswith("text") else ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _body(self) -> dict:
            length = int(self.headers.get("Content-Length") or 0)
            if not length:
                return {}
            try:
                return json.loads(self.rfile.read(length) or b"{}")
            except json.JSONDecodeError:
                return {}

        def log_message(self, fmt, *args):  # quiet
            pass

        # --------------------------------------------------------------- GET
        def do_GET(self) -> None:
            url = urlparse(self.path)
            parts = [p for p in url.path.split("/") if p]
            qs = parse_qs(url.query)
            try:
                if url.path == "/" or url.path == "/index.html":
                    return self._file(STATIC_DIR / "app.html")
                if parts[:1] == ["static"] and len(parts) == 2:
                    return self._file(STATIC_DIR / parts[1])
                if url.path == "/api/state":
                    return self._json(
                        {
                            "projects": store.list_projects(),
                            "stats": store.stats(),
                            "shares": store.list_shares(),
                            "recent": store.recent_searches(6),
                        }
                    )
                if url.path == "/api/projects":
                    return self._json(store.list_projects())
                if len(parts) == 3 and parts[:1] == ["api"] and parts[1] == "projects":
                    return self._json(store.project_items(parts[2]))
                if url.path == "/api/search":
                    project = (qs.get("project") or [""])[0]
                    query = (qs.get("q") or [""])[0]
                    if not project or not query:
                        return self._error("project and q are required")
                    return self._json(store.search(project, query, limit=8))
                if url.path == "/api/shares":
                    return self._json(store.list_shares())
                if url.path == "/api/layers":
                    return self._json(
                        {
                            "layers": config.layers(),
                            "specs": {
                                name: {
                                    "label": spec["label"],
                                    "what": spec["what"],
                                    "never": spec["never"],
                                    "default": spec["default"],
                                }
                                for name, spec in config.LAYERS.items()
                            },
                            "active_project": config.active_project(),
                        }
                    )
                return self._error("not found", 404)
            except ValueError as exc:
                return self._error(str(exc), 400)
            except Exception as exc:  # keep the dashboard alive, report the error
                return self._error(f"{type(exc).__name__}: {exc}", 500)

        # -------------------------------------------------------------- POST
        def do_POST(self) -> None:
            url = urlparse(self.path)
            parts = [p for p in url.path.split("/") if p]
            data = self._body()
            try:
                if url.path == "/api/capture":
                    project = data.get("project", "")
                    title = data.get("title", "").strip()
                    body = data.get("body", "").strip()
                    source = data.get("url", "").strip()
                    if source: body += "\n\nSource: " + source
                    return self._json(store.save_item(project, title, body, kind="finding", tags=data.get("tags", "browser,captured")), 201)
                if url.path == "/api/activity":
                    project = data.get("project", "")
                    title = str(data.get("title", "Activity") or "Activity")[:180]
                    body = str(data.get("body", "") or "")[:12000]
                    source = str(data.get("source", "app") or "app")[:80]
                    tags = str(data.get("tags", "activity") or "activity")
                    if not body.strip():
                        return self._error("activity body is required")
                    if not project:
                        return self._error("project is required")
                    item = store.save_activity(project, title, body, source=source, tags=tags)
                    return self._json(item, 200 if item.get("duplicate") else 201)
                if url.path == "/api/layers":
                    return self._json(config.set_layer(data.get("name", ""), bool(data.get("enabled"))))
                if url.path == "/api/active-project":
                    project = store.require_project(data.get("project", ""))
                    config.set_active_project(project["id"], project["name"])
                    return self._json({"active_project": config.active_project()})
                if url.path == "/api/projects":
                    return self._json(
                        store.create_project(data.get("name", ""), data.get("description", "")),
                        201,
                    )
                if len(parts) == 4 and parts[:2] == ["api", "projects"] and parts[3] == "items":
                    return self._json(
                        store.save_item(
                            parts[2],
                            data.get("title", ""),
                            data.get("body", ""),
                            kind=data.get("kind", "note"),
                            tags=data.get("tags", ""),
                        ),
                        201,
                    )
                if url.path == "/api/shares":
                    return self._json(
                        store.share_item(
                            data.get("item_id", ""),
                            data.get("to_project", ""),
                            data.get("note", ""),
                        ),
                        201,
                    )
                return self._error("not found", 404)
            except ValueError as exc:
                return self._error(str(exc), 400)
            except Exception as exc:
                return self._error(f"{type(exc).__name__}: {exc}", 500)

        def do_DELETE(self) -> None:
            url = urlparse(self.path)
            parts = [p for p in url.path.split("/") if p]
            qs = parse_qs(url.query)
            try:
                if len(parts) == 4 and parts[:2] == ["api", "shares"] and parts[3] == "revoke":
                    return self._json(store.unshare_item(parts[2], (qs.get("to_project") or [""])[0]))
                return self._error("not found", 404)
            except ValueError as exc:
                return self._error(str(exc), 400)
            except Exception as exc:
                return self._error(f"{type(exc).__name__}: {exc}", 500)

    return Handler


def serve(store: Store, host: str = "127.0.0.1", port: int = 8765) -> None:
    httpd = ThreadingHTTPServer((host, port), make_handler(store))
    print(f"ContextBridge dashboard: http://{host}:{port}  (Ctrl+C to stop)")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nstopped")
    finally:
        httpd.server_close()
