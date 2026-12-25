"""HTTP API tests for the dashboard/capture server.

Starts a real ThreadingHTTPServer on an ephemeral loopback port and talks to it
with http.client. All tests use the deterministic hash embedder and need no
network access.
"""

from __future__ import annotations

import http.client
import json
import os
import sys
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from contextbridge import dashboard, pipeline  # noqa: E402
from contextbridge.dashboard import make_handler, serve  # noqa: E402
from contextbridge.embeddings import HashEmbedder  # noqa: E402
from contextbridge.events import EventRepository  # noqa: E402
from contextbridge.store import Store  # noqa: E402

APOLLO_KEYWORDS = "postgres, database, connection pool, fastapi, backend"
ORION_KEYWORDS = "react, zustand, frontend, css, state"


class ApiFixture:
    def __init__(self, store: Store) -> None:
        self.store = store
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(store))
        self.server.daemon_threads = True
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)

    def request(
        self,
        method: str,
        path: str,
        body=None,
        headers: dict | None = None,
        raw_body: bytes | str | None = None,
    ):
        hdrs = dict(headers or {})
        raw: bytes | None
        if raw_body is not None:
            raw = raw_body.encode("utf-8") if isinstance(raw_body, str) else raw_body
        elif body is not None:
            raw = json.dumps(body).encode("utf-8")
            hdrs.setdefault("Content-Type", "application/json")
        else:
            raw = None
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=15)
        try:
            conn.request(method, path, body=raw, headers=hdrs)
            resp = conn.getresponse()
            data = resp.read()
            status = resp.status
            resp_headers = {k.lower(): v for k, v in resp.getheaders()}
        finally:
            conn.close()
        parsed = None
        if data:
            try:
                parsed = json.loads(data.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                parsed = data
        return status, resp_headers, parsed


def chatgpt_export() -> list[dict]:
    return [
        {
            "id": "conv-pool",
            "title": "Postgres connection pool planning",
            "create_time": 1766224800,  # 2025-12-20T10:00:00Z
            "current_node": "node-assistant",
            "mapping": {
                "node-root": {"id": "node-root", "parent": None, "children": ["node-user"], "message": None},
                "node-user": {
                    "id": "node-user",
                    "parent": "node-root",
                    "children": ["node-assistant"],
                    "message": {
                        "author": {"role": "user"},
                        "content": {
                            "content_type": "text",
                            "parts": [
                                "We decided to cap the Postgres connection pool at 20 connections "
                                "because RDS allows 100 connections and we run four pods."
                            ],
                        },
                    },
                },
                "node-assistant": {
                    "id": "node-assistant",
                    "parent": "node-user",
                    "children": [],
                    "message": {
                        "author": {"role": "assistant"},
                        "content": {
                            "content_type": "text",
                            "parts": [
                                "You could use PgBouncer as an alternative to reduce Postgres connection pressure."
                            ],
                        },
                    },
                },
            },
        }
    ]


def claude_export() -> list[dict]:
    return [
        {
            "uuid": "claude-orion-1",
            "name": "React state for Orion",
            "created_at": "2026-12-01T10:00:00Z",
            "chat_messages": [
                {
                    "sender": "human",
                    "text": "We decided to use Zustand for the Orion frontend state.",
                },
                {
                    "sender": "assistant",
                    "text": "You could add Redux instead of Zustand for the frontend state.",
                },
            ],
        }
    ]


def ai_chat_payload() -> dict:
    return {
        "source": "chatgpt",
        "source_kind": "ai_conversation",
        "url": "https://chatgpt.com/c/abc",
        "title": "Postgres connection pool sizing",
        "metadata": {
            "turns": [
                {
                    "role": "user",
                    "text": "We decided to cap the Postgres connection pool at 20 connections "
                    "because RDS allows 100 and we run four pods.",
                },
                {
                    "role": "assistant",
                    "text": "Sure. You could use PgBouncer as an alternative to reduce Postgres "
                    "connection pressure. I also suggest adding an index on the orders table.",
                },
            ]
        },
        "occurred_at": "2026-12-20T10:00:00Z",
    }


def unrelated_page_payload(url: str = "https://docs.example.org/knitting", title: str = "Knitting patterns") -> dict:
    return {
        "source": "chrome-extension",
        "source_kind": "web_page",
        "url": url,
        "title": title,
        "content": "Rows of stitches and yarn colours make warm winter scarves. " * 8,
    }


class DashboardApiTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Path(self.tmp.name) / "api.db"
        self.store = Store(self.db, embedder=HashEmbedder())
        self.apollo = self.store.create_project("Apollo", "backend API and database", keywords=APOLLO_KEYWORDS)
        self.orion = self.store.create_project("Orion", "frontend web app", keywords=ORION_KEYWORDS)
        self.api = ApiFixture(self.store)

    def tearDown(self) -> None:
        self.api.close()
        self.tmp.cleanup()

    def call(self, method: str, path: str, body=None, headers=None, raw_body=None):
        return self.api.request(method, path, body=body, headers=headers, raw_body=raw_body)

    # ------------------------------------------------------------- basics

    def test_health_static_and_state(self) -> None:
        status, _, payload = self.call("GET", "/api/health")
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])
        self.assertFalse(payload["auth_required"])

        status, headers, payload = self.call("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn("text/html", headers["content-type"])
        self.assertIn(b"ContextBridge", payload)

        status, headers, payload = self.call("GET", "/static/app.js")
        self.assertEqual(status, 200)
        self.assertIn("javascript", headers["content-type"])

        for traversal in ("/static/..%2Fdb.py", "/static/..%5Cdb.py", "/static/%2e%2e%2fpipeline.py"):
            status, _, payload = self.call("GET", traversal)
            self.assertEqual(status, 404, traversal)
            self.assertEqual(payload["error"], "not found")

        status, _, payload = self.call("GET", "/api/state")
        self.assertEqual(status, 200)
        self.assertEqual({p["name"] for p in payload["projects"]}, {"Apollo", "Orion"})
        self.assertFalse(payload["settings"]["capture_paused"])
        self.assertEqual(payload["inbox"], [])
        self.assertEqual(payload["has_token"], False)
        self.assertEqual(payload["stats"]["projects"], 2)
        self.assertIn("embedder", payload["stats"])

        status, _, payload = self.call("GET", "/favicon.ico")
        self.assertEqual(status, 204)

    def test_projects_crud_and_policies(self) -> None:
        status, _, created = self.call(
            "POST",
            "/api/projects",
            {
                "name": "Nova",
                "description": "mobile app",
                "keywords": "swift, ios",
                "allowed_sources": ["web"],
            },
        )
        self.assertEqual(status, 201)
        self.assertEqual(created["name"], "Nova")
        self.assertEqual(created["keywords"], ["swift", "ios"])
        self.assertEqual(created["allowed_sources"], ["web"])

        status, _, payload = self.call("POST", "/api/projects", {"name": "apollo"})
        self.assertEqual(status, 400)
        self.assertIn("already exists", payload["error"])

        status, _, updated = self.call(
            "PATCH",
            "/api/projects/Nova",
            {
                "description": "iOS app",
                "auto_capture": False,
                "keywords": ["swift", "swiftui"],
                "allowed_sources": ["web", "ai_chat"],
            },
        )
        self.assertEqual(status, 200)
        self.assertEqual(updated["description"], "iOS app")
        self.assertFalse(updated["auto_capture"])
        self.assertEqual(updated["keywords"], ["swift", "swiftui"])

        status, _, payload = self.call("PATCH", "/api/projects/Nova", {"bogus": 1})
        self.assertEqual(status, 400)
        status, _, payload = self.call("PATCH", "/api/projects/Nova", {"allowed_sources": ["nope"]})
        self.assertEqual(status, 400)

        status, _, listed = self.call("GET", "/api/projects")
        self.assertEqual(status, 200)
        self.assertEqual({p["name"] for p in listed}, {"Apollo", "Orion", "Nova"})

        status, _, st = self.call("GET", "/api/projects/Nova/status")
        self.assertEqual(status, 200)
        self.assertEqual(st["project"]["name"], "Nova")
        self.assertIn("counts", st)

        status, _, payload = self.call("DELETE", "/api/projects/Nova")
        self.assertEqual(status, 200)
        self.assertTrue(payload["deleted"])
        self.assertEqual(payload["project"], "Nova")

        status, _, payload = self.call("GET", "/api/projects/Nova/status")
        self.assertEqual(status, 400)
        self.assertIn("unknown project", payload["error"])

    # ---------------------------------------------------- capture and curation

    def test_capture_events_items_search_share_relations(self) -> None:
        status, headers, result = self.call("POST", "/api/capture/events", ai_chat_payload())
        self.assertEqual(status, 201)
        self.assertTrue(result["accepted"])
        self.assertFalse(result["duplicate"])
        self.assertEqual(result["status"], "processed")
        self.assertEqual(result["event"]["project_id"], self.apollo["id"])
        self.assertGreaterEqual(len(result["items"]), 2)
        event_id = result["event"]["id"]
        item_ids = [i["id"] for i in result["items"]]

        # Re-sending the same capture is deduplicated, not stored twice.
        status, _, duplicate = self.call("POST", "/api/capture/events", ai_chat_payload())
        self.assertEqual(status, 200)
        self.assertTrue(duplicate["duplicate"])
        self.assertEqual(duplicate["event"]["id"], event_id)

        # Rejected captures are not stored.
        status, _, rejected = self.call("POST", "/api/capture/events", {"source": "web"})
        self.assertEqual(status, 200)
        self.assertFalse(rejected["accepted"])
        self.assertIn("empty capture", rejected["reason"])
        status, _, payload = self.call("POST", "/api/capture/events", {**ai_chat_payload(), "requested_project_id": "Nope"})
        self.assertEqual(status, 400)
        self.assertIn("unknown project", payload["error"])

        # Events list / filters / detail.
        status, _, events = self.call("GET", "/api/events")
        self.assertEqual(status, 200)
        self.assertEqual([e["id"] for e in events], [event_id])
        status, _, events = self.call("GET", "/api/events?project=Apollo")
        self.assertEqual([e["id"] for e in events], [event_id])
        status, _, events = self.call("GET", "/api/events?project=Orion")
        self.assertEqual(events, [])
        status, _, events = self.call("GET", "/api/events?status=inbox")
        self.assertEqual(events, [])

        status, _, detail = self.call("GET", f"/api/events/{event_id}")
        self.assertEqual(status, 200)
        self.assertEqual(detail["event"]["id"], event_id)
        self.assertEqual({i["id"] for i in detail["items"]}, set(item_ids))
        self.assertTrue(all(i["sources"] for i in detail["items"]))

        status, _, payload = self.call("GET", "/api/events/evt_missing")
        self.assertEqual(status, 404)

        # Project items endpoint.
        status, _, items = self.call("GET", "/api/projects/Apollo/items")
        self.assertEqual(status, 200)
        self.assertEqual({i["id"] for i in items}, set(item_ids))
        status, _, items = self.call("GET", "/api/projects/Apollo?include_superseded=1")
        self.assertEqual({i["id"] for i in items}, set(item_ids))

        # Item detail, search, patch.
        first_id = item_ids[0]
        status, _, detail = self.call("GET", f"/api/items/{first_id}")
        self.assertEqual(status, 200)
        self.assertEqual(detail["item"]["id"], first_id)
        self.assertEqual(detail["sources"][0]["event_id"], event_id)
        self.assertEqual(detail["shares"], [])

        status, _, hits = self.call("GET", "/api/search?project=Apollo&q=Postgres%20connection%20pool")
        self.assertEqual(status, 200)
        self.assertTrue(hits)
        status, _, hits = self.call("POST", "/api/search", {"project": "Apollo", "q": "Postgres connection pool", "limit": 5})
        self.assertEqual(status, 200)
        self.assertTrue(hits)
        status, _, payload = self.call("GET", "/api/search?project=Apollo")
        self.assertEqual(status, 400)
        status, _, hits = self.call("GET", "/api/search?project=Orion&q=Postgres%20connection%20pool")
        self.assertEqual(hits, [])

        sample = next(i for i in result["items"] if i["status"] == "confirmed_decision")
        status, _, patched = self.call("PATCH", f"/api/items/{sample['id']}", {"title": "Pool cap decision"})
        self.assertEqual(status, 200)
        self.assertEqual(patched["title"], "Pool cap decision")
        status, _, payload = self.call("PATCH", f"/api/items/{sample['id']}", {"unknown": 1})
        self.assertEqual(status, 400)
        status, _, payload = self.call("PATCH", "/api/items/itm_missing", {"title": "x"})
        self.assertEqual(status, 404)

        # Manual item via dashboard goes through the pipeline.
        status, _, manual = self.call(
            "POST",
            "/api/projects/Apollo/items",
            {
                "title": "Local development stack",
                "body": "We decided to use Docker Compose for local development of the Apollo backend.",
                "kind": "decision",
                "tags": ["capacity"],
            },
        )
        self.assertEqual(status, 201)
        self.assertEqual(manual["status"], "confirmed_decision")
        self.assertIn("capacity", manual["tags"])

        # Sharing and unsharing.
        status, _, share = self.call("POST", "/api/shares", {"item_id": first_id, "to_project": "Orion", "note": "db"})
        self.assertEqual(status, 201)
        self.assertEqual(share["to_project"], "Orion")
        status, _, shares = self.call("GET", "/api/shares")
        self.assertEqual(len(shares), 1)
        status, _, detail = self.call("GET", f"/api/items/{first_id}")
        self.assertEqual(detail["shares"], [{"to_project": "Orion", "note": "db"}])
        status, _, hits = self.call("GET", "/api/search?project=Orion&q=Postgres%20connection%20pool")
        self.assertTrue(hits)
        self.assertTrue(hits[0]["shared"])
        self.assertEqual(hits[0]["shared_from"], "Apollo")

        status, _, removed = self.call("POST", f"/api/items/{first_id}/unshare", {"to_project": "Orion"})
        self.assertEqual(status, 200)
        self.assertEqual(removed["removed"], 1)
        status, _, hits = self.call("GET", "/api/search?project=Orion&q=Postgres%20connection%20pool")
        self.assertEqual(hits, [])

        # Share again, then remove through DELETE /api/shares?item_id=...
        self.call("POST", "/api/shares", {"item_id": first_id, "to_project": "Orion"})
        status, _, removed = self.call("DELETE", f"/api/shares?item_id={first_id}")
        self.assertEqual(status, 200)
        self.assertEqual(removed["removed"], 1)
        status, _, shares = self.call("GET", "/api/shares")
        self.assertEqual(shares, [])

        # Manual relation create/list and cascade on item delete.
        status, _, relation = self.call(
            "POST",
            "/api/relations",
            {"from_item_id": first_id, "to_item_id": manual["id"], "relation": "related", "confidence": 0.4},
        )
        self.assertEqual(status, 201)
        self.assertEqual(relation["relation"], "related")
        status, _, rels = self.call("GET", "/api/relations?project=Apollo")
        self.assertTrue(any(r["id"] == relation["id"] for r in rels))
        status, _, rels = self.call("GET", "/api/relations?project=Orion")
        self.assertEqual(rels, [])
        status, _, rels = self.call("GET", f"/api/relations?item={first_id}")
        self.assertTrue(any(r["id"] == relation["id"] for r in rels))
        status, _, detail = self.call("GET", f"/api/items/{first_id}")
        self.assertTrue(any(r["id"] == relation["id"] for r in detail["relations"]))

        status, _, payload = self.call("DELETE", f"/api/items/{manual['id']}")
        self.assertEqual(status, 200)
        self.assertTrue(payload["deleted"])
        status, _, payload = self.call("DELETE", f"/api/items/{manual['id']}")
        self.assertEqual(status, 404)
        status, _, rels = self.call("GET", "/api/relations?project=Apollo")
        self.assertEqual(rels, [])

        # Deleting a project removes its events and items.
        status, _, payload = self.call("DELETE", "/api/projects/Apollo")
        self.assertEqual(status, 200)
        self.assertTrue(payload["deleted"])
        self.assertEqual(payload["events_deleted"], 2)
        self.assertGreaterEqual(payload["items_deleted"], 1)
        self.assertIsNone(self.store.get_item(first_id))
        self.assertIsNone(EventRepository(self.store).get(event_id))

    def test_inbox_classification_feedback_and_processing(self) -> None:
        status, _, first = self.call("POST", "/api/capture/events", unrelated_page_payload())
        self.assertEqual(status, 201)
        self.assertEqual(first["status"], "needs_review")
        event_id = first["event"]["id"]
        self.assertEqual(first["event"]["project_id"], None)
        self.assertIn("suggested_project", first["event"]["metadata"])
        self.assertIn("classification_scores", first["event"]["metadata"])

        status, _, inbox = self.call("GET", "/api/inbox")
        self.assertEqual(status, 200)
        self.assertEqual([e["id"] for e in inbox], [event_id])
        self.assertEqual(inbox[0]["status"], "needs_review")
        self.assertIn("suggested_project", inbox[0]["metadata_summary"])
        self.assertIn("classification_scores", inbox[0]["metadata_summary"])

        status, _, state = self.call("GET", "/api/state")
        self.assertEqual([e["id"] for e in state["inbox"]], [event_id])

        status, _, classified = self.call("POST", f"/api/inbox/{event_id}/classify", {"project": "Apollo"})
        self.assertEqual(status, 200)
        self.assertEqual(classified["event"]["status"], "processed")
        self.assertEqual(classified["event"]["project_id"], self.apollo["id"])
        self.assertTrue(classified["event"]["corrected"])
        self.assertTrue(classified["items"])
        self.assertIsNotNone(classified["feedback"])

        status, _, inbox = self.call("GET", "/api/inbox")
        self.assertEqual(inbox, [])
        status, _, detail = self.call("GET", f"/api/events/{event_id}")
        self.assertEqual(detail["event"]["status"], "processed")
        self.assertEqual({i["id"] for i in detail["items"]}, {i["id"] for i in classified["items"]})

        # A second, different unclassifiable page, dismissed through /api/events/.../classify.
        bread_page = {
            "source": "chrome-extension",
            "source_kind": "web_page",
            "url": "https://recipes.example.org/bread",
            "title": "Sourdough bread",
            "content": (
                "Flour, water, salt and yeast make a crusty sourdough loaf after a long slow "
                "fermentation in a warm kitchen. " * 6
            ),
        }
        status, _, second = self.call("POST", "/api/capture/events", bread_page)
        self.assertEqual(second["status"], "needs_review", second.get("event", {}).get("classification_reason"))
        second_id = second["event"]["id"]
        status, _, dismissed = self.call("POST", f"/api/events/{second_id}/classify", {"dismiss": True})
        self.assertEqual(status, 200)
        self.assertTrue(dismissed["dismissed"])
        self.assertEqual(dismissed["event"]["status"], "filtered")
        self.assertEqual(dismissed["items"], [])
        status, _, inbox = self.call("GET", "/api/inbox")
        self.assertEqual(inbox, [])

        # Feedback from the Apollo correction makes a similar page classify automatically.
        similar = {
            "source": "chrome-extension",
            "source_kind": "web_page",
            "url": "https://docs.example.org/knitting-part-2",
            "title": "Knitting patterns part two",
            "content": "Rows of stitches and yarn colours make warm winter scarves for the family. " * 8,
        }
        status, _, third = self.call("POST", "/api/capture/events", similar)
        self.assertEqual(third["status"], "processed")
        self.assertEqual(third["event"]["project_id"], self.apollo["id"])

        # Import without processing, then run the worker endpoint.
        export = chatgpt_export()
        status, _, imported = self.call(
            "POST", "/api/import/chatgpt", {"content": json.dumps(export), "process": False}
        )
        self.assertEqual(status, 200)
        self.assertEqual(imported["imported"], 1)
        self.assertEqual(imported["processed"], 0)
        pending_id = imported["events"][0]["event_id"]
        status, _, pending = self.call("GET", "/api/events?status=pending")
        self.assertEqual([e["id"] for e in pending], [pending_id])
        status, _, processed = self.call("POST", "/api/process", {"limit": 10})
        self.assertEqual(status, 200)
        self.assertEqual(len(processed["processed"]), 1)
        self.assertIn(processed["processed"][0]["status"], ("processed", "needs_review"))
        status, _, detail = self.call("GET", f"/api/events/{pending_id}")
        self.assertNotEqual(detail["event"]["status"], "pending")

    def test_import_endpoints(self) -> None:
        status, _, summary = self.call("POST", "/api/import/chatgpt", {"content": json.dumps(chatgpt_export())})
        self.assertEqual(status, 200)
        self.assertEqual(summary["source"], "chatgpt")
        self.assertEqual(summary["imported"], 1)
        self.assertEqual(summary["processed"], 1)
        self.assertEqual(summary["duplicates"], 0)
        self.assertGreaterEqual(summary["items"], 2)
        event_id = summary["events"][0]["event_id"]
        status, _, detail = self.call("GET", f"/api/events/{event_id}")
        self.assertEqual(detail["event"]["project_id"], self.apollo["id"])
        self.assertEqual(detail["event"]["url"], "https://chatgpt.com/c/conv-pool")
        statuses = {i["status"] for i in detail["items"]}
        self.assertIn("confirmed_decision", statuses)
        self.assertIn("ai_suggestion", statuses)
        self.assertTrue(all(i["source_app"] == "chatgpt" for i in detail["items"]))

        # Re-importing the same export is detected as duplicate.
        status, _, again = self.call("POST", "/api/import/chatgpt", {"conversations": chatgpt_export()})
        self.assertEqual(status, 200)
        self.assertEqual(again["duplicates"], 1)
        self.assertEqual(again["processed"], 0)

        # Claude export wrapped as a JSON string, with top-level conversations dict.
        claude_body = {"content": json.dumps({"conversations": claude_export()})}
        status, _, claude = self.call("POST", "/api/import/claude", claude_body)
        self.assertEqual(status, 200)
        self.assertEqual(claude["source"], "claude")
        self.assertEqual(claude["imported"], 1)
        self.assertEqual(claude["processed"], 1)
        claude_event = self.call("GET", f"/api/events/{claude['events'][0]['event_id']}")[2]
        self.assertEqual(claude_event["event"]["project_id"], self.orion["id"])
        self.assertEqual(claude_event["event"]["url"], "https://claude.ai/chat/claude-orion-1")
        self.assertTrue(all(i["source_app"] == "claude" for i in claude_event["items"]))

        # A single conversation object and a top-level list are accepted too.
        single = {
            "title": "Pool max from notes",
            "turns": [
                {
                    "role": "user",
                    "text": "We decided to cap the Postgres connection pool at 20 connections per pod for the backend.",
                }
            ],
        }
        status, _, single_summary = self.call("POST", "/api/import/chatgpt", single)
        self.assertEqual(status, 200)
        self.assertEqual(single_summary["imported"], 1)
        self.assertEqual(single_summary["processed"], 1)

        status, _, list_summary = self.call(
            "POST",
            "/api/import/chatgpt",
            [
                {
                    "title": "Pool max from notes",
                    "turns": [
                        {
                            "role": "user",
                            "text": "We decided to cap the Postgres connection pool at 20 connections per pod for the backend.",
                        }
                    ],
                }
            ],
        )
        self.assertEqual(status, 200)
        self.assertEqual(list_summary["imported"], 1)
        self.assertEqual(list_summary["duplicates"], 1)
        self.assertEqual(list_summary["processed"], 0)
        self.assertEqual(list_summary["items"], 0)

        # Malformed inputs report clean errors.
        status, _, payload = self.call("POST", "/api/import/chatgpt", {"content": "{not json"})
        self.assertEqual(status, 400)
        self.assertIn("content must be a JSON export string", payload["error"])
        status, _, payload = self.call("POST", "/api/import/claude", {"json": "{broken"})
        self.assertEqual(status, 400)
        self.assertIn("json must be a JSON export string", payload["error"])
        status, _, payload = self.call("POST", "/api/import/chatgpt", {"content": json.dumps({"unrelated": 1})})
        self.assertEqual(status, 200)
        self.assertEqual(payload["imported"], 0)
        self.assertEqual(payload["considered"], 0)

    # ------------------------------------------------- settings and security

    def test_settings_and_tokens_auth_flow(self) -> None:
        status, _, settings = self.call("GET", "/api/settings")
        self.assertEqual(status, 200)
        self.assertFalse(settings["capture_paused"])
        self.assertFalse(settings["api_token_set"])
        self.assertEqual(settings["token_source"], "none")
        self.assertEqual(settings["sources"], {"web": True, "youtube": True, "ai_chat": True, "manual": True})

        status, _, updated = self.call(
            "PATCH",
            "/api/settings",
            {
                "capture_paused": True,
                "sources": {"youtube": False},
                "excluded_domains": ["https://www.reddit.com/r/x", "reddit.com"],
                "auto_assign_threshold": 0.4,
            },
        )
        self.assertEqual(status, 200)
        self.assertTrue(updated["capture_paused"])
        self.assertFalse(updated["sources"]["youtube"])
        self.assertTrue(updated["sources"]["web"])
        self.assertEqual(updated["excluded_domains"], ["reddit.com"])
        self.assertEqual(updated["auto_assign_threshold"], 0.4)
        self.assertNotIn("api_token_hash", updated)
        self.assertFalse(updated["api_token_set"])

        status, _, payload = self.call("PATCH", "/api/settings", {"auto_assign_threshold": 5})
        self.assertEqual(status, 400)
        status, _, payload = self.call("PATCH", "/api/settings", {"unknown": 1})
        self.assertEqual(status, 400)
        status, _, payload = self.call("PATCH", "/api/settings", {"sources": {"web": "yes"}})
        self.assertEqual(status, 400)

        # Paused captures are rejected; manual saves still work while paused.
        status, _, paused = self.call("POST", "/api/capture/events", ai_chat_payload())
        self.assertEqual(status, 200)
        self.assertFalse(paused["accepted"])
        self.assertIn("paused", paused["reason"])
        status, _, saved = self.call(
            "POST", "/api/projects/Apollo/items", {"title": "Manual while paused", "body": "Note body", "kind": "note"}
        )
        self.assertEqual(status, 201)

        status, _, updated = self.call(
            "PATCH", "/api/settings", {"capture_paused": False, "sources": {"youtube": True}, "excluded_domains": ["reddit.com"]}
        )
        self.assertEqual(status, 200)
        excluded = self.call("POST", "/api/capture/events", {**unrelated_page_payload(), "url": "https://www.reddit.com/r/x"})
        self.assertEqual(excluded[0], 200)
        self.assertFalse(excluded[2]["accepted"])
        self.assertIn("excluded_domain", excluded[2]["reason"])
        self.call("PATCH", "/api/settings", {"excluded_domains": []})

        # Rotate a token: every /api/ route except health now needs it.
        status, _, rotated = self.call("POST", "/api/settings/token/rotate")
        self.assertEqual(status, 201)
        token = rotated["token"]
        self.assertTrue(token.startswith("cbt_"))
        self.assertEqual(self.store.verify_api_token(token), True)

        status, headers, payload = self.call("GET", "/api/state")
        self.assertEqual(status, 401)
        self.assertEqual(payload["error"], "unauthorized")
        self.assertEqual(headers.get("www-authenticate"), "Bearer")
        status, _, payload = self.call("GET", "/api/state", headers={"Authorization": "Bearer wrong-token"})
        self.assertEqual(status, 401)
        status, _, payload = self.call("GET", "/api/state", headers={"Authorization": f"Bearer {token}"})
        self.assertEqual(status, 200)
        status, _, payload = self.call("GET", "/api/state", headers={"X-ContextBridge-Token": token})
        self.assertEqual(status, 200)
        status, _, payload = self.call("GET", "/api/health")
        self.assertEqual(status, 200)
        self.assertTrue(payload["auth_required"])
        status, _, _ = self.call("GET", "/")
        self.assertEqual(status, 200)

        status, _, settings = self.call("GET", "/api/settings", headers={"Authorization": f"Bearer {token}"})
        self.assertTrue(settings["api_token_set"])
        self.assertEqual(settings["token_source"], "stored")
        self.assertNotIn(token, json.dumps(settings))

        # Capture requires the token as well.
        capture = self.call("POST", "/api/capture/events", ai_chat_payload())
        self.assertEqual(capture[0], 401)
        capture = self.call(
            "POST", "/api/capture/events", {**ai_chat_payload(), "title": "Authorized capture"}, headers={"X-ContextBridge-Token": token}
        )
        self.assertEqual(capture[0], 201)
        self.assertTrue(capture[2]["accepted"])

        status, _, payload = self.call("DELETE", "/api/settings/token")
        self.assertEqual(status, 401)
        status, _, payload = self.call("DELETE", "/api/settings/token", headers={"Authorization": f"Bearer {token}"})
        self.assertEqual(status, 200)
        self.assertTrue(payload["cleared"])
        status, _, payload = self.call("GET", "/api/state")
        self.assertEqual(status, 200)

        # Environment token takes precedence over everything.
        with mock.patch.dict(os.environ, {"CONTEXTBRIDGE_API_TOKEN": "env-token-123456"}):
            status, _, _ = self.call("GET", "/api/state")
            self.assertEqual(status, 401)
            status, _, _ = self.call("GET", "/api/state", headers={"Authorization": "Bearer env-token-123456"})
            self.assertEqual(status, 200)
            self.store.set_api_token("stored-token-123")
            status, _, _ = self.call("GET", "/api/state", headers={"Authorization": "Bearer stored-token-123"})
            self.assertEqual(status, 401)
            status, _, payload = self.call("GET", "/api/health")
            self.assertTrue(payload["auth_required"])
        self.store.clear_api_token()

        # require_token=True keeps working when no token is configured.
        status, _, payload = self.call("GET", "/api/state")
        self.assertEqual(status, 200)

    def test_cors_and_request_hardening(self) -> None:
        ext_origin = "chrome-extension://abcdefghijklmnop"
        status, headers, payload = self.call(
            "OPTIONS",
            "/api/capture/events",
            headers={
                "Origin": ext_origin,
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "content-type, authorization",
            },
        )
        self.assertEqual(status, 204)
        self.assertEqual(headers.get("access-control-allow-origin"), ext_origin)
        self.assertIn("Authorization", headers.get("access-control-allow-headers", ""))
        self.assertIn("POST", headers.get("access-control-allow-methods", ""))

        status, _, payload = self.call("OPTIONS", "/api/capture/events", headers={"Origin": "https://evil.example"})
        self.assertEqual(status, 403)
        self.assertEqual(payload["error"], "origin not allowed")

        # Disallowed origins cannot post, even with JSON content type.
        status, _, payload = self.call(
            "POST", "/api/capture/events", ai_chat_payload(), headers={"Origin": "https://evil.example"}
        )
        self.assertEqual(status, 403)

        # Extension, loopback and same-origin requests are allowed and get CORS headers.
        for origin in (ext_origin, "http://127.0.0.1:9999", f"http://127.0.0.1:{self.api.port}"):
            payload = {**ai_chat_payload(), "url": f"https://chatgpt.com/c/{abs(hash(origin))}", "title": f"Capture from {origin}"}
            status, headers, result = self.call("POST", "/api/capture/events", payload, headers={"Origin": origin})
            self.assertIn(status, (200, 201), (origin, result))
            self.assertTrue(result["accepted"], (origin, result))
            self.assertEqual(headers.get("access-control-allow-origin"), origin)

        # Form-like cross-origin posts (Sec-Fetch-Mode: no-cors) are blocked.
        status, _, payload = self.call(
            "POST",
            "/api/capture/events",
            ai_chat_payload(),
            headers={"Origin": ext_origin, "Sec-Fetch-Mode": "no-cors"},
        )
        self.assertEqual(status, 403)
        self.assertIn("cross-origin form posts", payload["error"])

        # JSON content type is required whenever a body is sent.
        status, _, payload = self.call(
            "POST", "/api/capture/events", raw_body=json.dumps(ai_chat_payload()), headers={"Content-Type": "text/plain"}
        )
        self.assertEqual(status, 415)
        self.assertIn("application/json", payload["error"])
        status, _, payload = self.call("POST", "/api/capture/events", raw_body=json.dumps(ai_chat_payload()))
        self.assertEqual(status, 415)
        status, _, payload = self.call(
            "POST", "/api/capture/events", raw_body="{not json", headers={"Content-Type": "application/json"}
        )
        self.assertEqual(status, 400)
        self.assertEqual(payload["error"], "invalid JSON body")
        status, _, payload = self.call(
            "POST", "/api/capture/events", raw_body="[]", headers={"Content-Type": "application/json"}
        )
        # Lists are rejected for endpoints that expect one JSON object.
        self.assertEqual(status, 400)
        self.assertEqual(payload["error"], "JSON object expected")

        # Missing resources / bad methods.
        status, _, payload = self.call("GET", "/api/nope")
        self.assertEqual(status, 404)
        status, _, payload = self.call("GET", "/api/items/itm_missing")
        self.assertEqual(status, 404)
        status, _, payload = self.call("GET", "/api/shares")
        self.assertEqual(status, 200)
        self.assertEqual(payload, [])
        status, _, payload = self.call("DELETE", "/api/shares")
        self.assertEqual(status, 400)
        status, _, payload = self.call("POST", "/api/relations", {"from_item_id": "a", "to_item_id": "b", "relation": "related"})
        self.assertEqual(status, 400)

        # Oversized bodies are rejected before parsing.
        with mock.patch.dict(os.environ, {"CONTEXTBRIDGE_MAX_BODY": "64"}):
            small = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(self.store))
            small.daemon_threads = True
            thread = threading.Thread(target=small.serve_forever, daemon=True)
            thread.start()
            try:
                conn = http.client.HTTPConnection("127.0.0.1", small.server_address[1], timeout=10)
                conn.request(
                    "POST",
                    "/api/capture/events",
                    body=json.dumps(ai_chat_payload()).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                )
                resp = conn.getresponse()
                body = json.loads(resp.read().decode("utf-8"))
                conn.close()
                self.assertEqual(resp.status, 413)
                self.assertIn("too large", body["error"])
            finally:
                small.shutdown()
                small.server_close()
                thread.join(timeout=5)

    def test_export_stats_and_reprocess_delete(self) -> None:
        status, _, result = self.call("POST", "/api/capture/events", ai_chat_payload())
        self.assertEqual(status, 201)
        event_id = result["event"]["id"]
        item_id = result["items"][0]["id"]

        status, _, exported = self.call("GET", "/api/export?project=Apollo")
        self.assertEqual(status, 200)
        self.assertEqual(exported["format"], "contextbridge-export")
        self.assertEqual(exported["scope"]["project"], "Apollo")
        self.assertTrue(any(i["id"] == item_id for i in exported["items"]))
        self.assertTrue(any(e["id"] == event_id for e in exported["events"]))
        self.assertNotIn("api_token_hash", json.dumps(exported))
        self.assertNotIn("cbt_", json.dumps(exported))

        status, _, exported = self.call("GET", "/api/export")
        self.assertEqual(exported["scope"]["project"], "all")
        status, _, exported = self.call("GET", "/api/projects/Apollo/export")
        self.assertEqual(exported["scope"]["project"], "Apollo")
        status, _, payload = self.call("GET", "/api/export?project=Nope")
        self.assertEqual(status, 400)

        status, _, stats = self.call("GET", "/api/stats")
        self.assertEqual(stats["projects"], 2)
        self.assertEqual(stats["capture_events"], 1)
        self.assertEqual(stats["items"], len(result["items"]))
        status, _, rels = self.call("GET", "/api/projects/Apollo/relations")
        self.assertEqual(status, 200)
        self.assertIsInstance(rels, list)

        # Reprocessing an already processed event is a no-op that returns its items.
        status, _, reprocessed = self.call("POST", f"/api/events/{event_id}/reprocess")
        self.assertEqual(status, 200)
        self.assertEqual(reprocessed["event"]["status"], "processed")
        self.assertEqual({i["id"] for i in reprocessed["items"]}, {i["id"] for i in result["items"]})
        status, _, payload = self.call("POST", "/api/events/evt_missing/reprocess")
        self.assertEqual(status, 400)

        # Deleting the event with delete_items=0 keeps the derived memory but drops provenance.
        status, _, deleted = self.call("DELETE", f"/api/events/{event_id}?delete_items=0")
        self.assertEqual(status, 200)
        self.assertTrue(deleted["deleted"])
        self.assertEqual(deleted["items_deleted"], 0)
        self.assertIsNone(EventRepository(self.store).get(event_id))
        item = self.store.get_item(item_id)
        self.assertIsNotNone(item)
        self.assertIsNone(item["source_event_id"])
        status, _, payload = self.call("DELETE", f"/api/events/{event_id}")
        self.assertEqual(status, 404)

        # Deleting with items removes both.
        second = self.call("POST", "/api/capture/events", {**ai_chat_payload(), "title": "Second capture"})
        second_event = second[2]["event"]["id"]
        second_items = [i["id"] for i in second[2]["items"]]
        status, _, deleted = self.call("DELETE", f"/api/events/{second_event}?delete_items=1")
        self.assertEqual(status, 200)
        self.assertEqual(deleted["items_deleted"], len(second_items))
        self.assertIsNone(self.store.get_item(second_items[0]))
        self.assertEqual(self.store.stats()["capture_events"], 0)


class DashboardConfigurationTests(unittest.TestCase):
    def test_serve_refuses_public_bind_without_token(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp) / "t.db", embedder=HashEmbedder())
            with mock.patch.dict(os.environ, {}, clear=False):
                os.environ.pop("CONTEXTBRIDGE_ALLOW_INSECURE", None)
                os.environ.pop("CONTEXTBRIDGE_API_TOKEN", None)
                with self.assertRaises(RuntimeError) as ctx:
                    serve(store, host="0.0.0.0", port=0, worker=False)
            self.assertIn("API token", str(ctx.exception))

    def test_require_token_flag_and_origin_allowlist(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp) / "t.db", embedder=HashEmbedder())
            server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(store))
            port = server.server_address[1]
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                api = ApiFixture.__new__(ApiFixture)
                api.port = port
                status, _, _ = api.request("GET", "/api/state")
                self.assertEqual(status, 200)
                with mock.patch.dict(
                    os.environ,
                    {"CONTEXTBRIDGE_PUBLIC_ORIGIN": "https://cb.example.com/"},
                ):
                    status, headers, _ = api.request(
                        "OPTIONS", "/api/capture/events", headers={"Origin": "https://cb.example.com"}
                    )
                    self.assertEqual(status, 204)
                    self.assertEqual(headers.get("access-control-allow-origin"), "https://cb.example.com")
                    status, _, _ = api.request(
                        "POST", "/api/projects", {"name": "x"}, headers={"Origin": "https://cb.example.com"}
                    )
                    self.assertEqual(status, 201)
                    status, _, _ = api.request(
                        "OPTIONS", "/api/capture/events", headers={"Origin": "https://other.example.com"}
                    )
                    self.assertEqual(status, 403)
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=5)

            # require_token=True requires auth once a token exists.
            store.set_api_token("stored-token-xyz")
            server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(store, require_token=True))
            port = server.server_address[1]
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                api = ApiFixture.__new__(ApiFixture)
                api.port = port
                status, _, _ = api.request("GET", "/api/state")
                self.assertEqual(status, 401)
                status, _, _ = api.request(
                    "GET", "/api/state", headers={"Authorization": "Bearer stored-token-xyz"}
                )
                self.assertEqual(status, 200)
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=5)


if __name__ == "__main__":
    unittest.main()
