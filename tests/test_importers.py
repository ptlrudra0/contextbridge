"""Tests for AI chat export importers (ChatGPT, Claude, generic JSON).

Imports are just another capture source: parsed conversations become normal
raw events and go through privacy, classification, extraction and curation.
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from contextbridge import importers, pipeline  # noqa: E402
from contextbridge.embeddings import HashEmbedder  # noqa: E402
from contextbridge.events import EventRepository  # noqa: E402
from contextbridge.store import Store  # noqa: E402

APOLLO_KEYWORDS = "postgres, database, connection pool, fastapi, backend"
ORION_KEYWORDS = "react, zustand, frontend, css, state"


def chatgpt_conversation() -> dict:
    return {
        "id": "conv-1",
        "title": "Postgres connection pool planning",
        "create_time": 1766224800.0,
        "current_node": "node-assistant",
        "mapping": {
            "node-root": {"id": "node-root", "parent": None, "children": ["node-system"], "message": None},
            "node-system": {
                "id": "node-system",
                "parent": "node-root",
                "children": ["node-user"],
                "message": {
                    "author": {"role": "system"},
                    "content": {"content_type": "text", "parts": ["You are a helpful assistant."]},
                },
            },
            "node-user": {
                "id": "node-user",
                "parent": "node-system",
                "children": ["node-assistant"],
                "message": {
                    "author": {"role": "user"},
                    "content": {
                        "content_type": "text",
                        "parts": [
                            "We decided to cap the Postgres connection pool at 20 connections",
                            "because RDS allows 100 connections and we run four pods.",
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
                            {"type": "text", "text": "You could use PgBouncer as an alternative to reduce connection pressure."}
                        ],
                    },
                },
            },
        },
    }


def claude_conversation() -> dict:
    return {
        "uuid": "claude-1",
        "name": "React state for Orion",
        "created_at": "2026-12-01T10:00:00Z",
        "chat_messages": [
            {
                "sender": "human",
                "text": "We decided to use Zustand for the Orion frontend state.",
            },
            {
                "sender": "assistant",
                "content": [
                    {"type": "text", "text": "You could add Redux instead of Zustand "},
                    {"type": "text", "text": "for the Orion frontend state."},
                ],
            },
        ],
    }


class ImporterTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / "importers.db", embedder=HashEmbedder())
        self.apollo = self.store.create_project("Apollo", "backend API and database", keywords=APOLLO_KEYWORDS)
        self.orion = self.store.create_project("Orion", "frontend web app", keywords=ORION_KEYWORDS)

    def tearDown(self) -> None:
        self.tmp.cleanup()


class TestChatGPTExport(ImporterTestCase):
    def test_mapping_walk_uses_current_node_and_skips_system(self) -> None:
        payload = importers.parse_chatgpt_conversation(chatgpt_conversation())
        self.assertIsNotNone(payload)
        assert payload is not None
        self.assertEqual(payload["source"], "chatgpt")
        self.assertEqual(payload["source_kind"], "ai_conversation")
        self.assertEqual(payload["url"], "https://chatgpt.com/c/conv-1")
        self.assertEqual(payload["title"], "Postgres connection pool planning")
        self.assertEqual(payload["occurred_at"], "2025-12-20T10:00:00+00:00")
        turns = payload["metadata"]["turns"]
        self.assertEqual([t["role"] for t in turns], ["user", "assistant"])
        self.assertIn("20 connections", turns[0]["text"])
        self.assertIn("RDS allows 100", turns[0]["text"])
        self.assertIn("PgBouncer", turns[1]["text"])
        self.assertEqual(payload["metadata"]["conversation_id"], "conv-1")
        self.assertEqual(payload["metadata"]["turn_count"], 2)
        self.assertEqual(payload["metadata"]["imported_from"], "chatgpt_export")

    def test_missing_or_stale_current_node_picks_newest_leaf(self) -> None:
        conv = {
            "id": "conv-branch",
            "title": "Branched conversation",
            "mapping": {
                "root": {"id": "root", "parent": None, "children": ["user"], "message": None},
                "user": {
                    "id": "user",
                    "parent": "root",
                    "children": ["old-assistant", "new-assistant"],
                    "message": {
                        "author": {"role": "user"},
                        "create_time": 10,
                        "content": {"content_type": "text", "parts": ["We decided to cap the Postgres pool at 20."]},
                    },
                },
                "old-assistant": {
                    "id": "old-assistant",
                    "parent": "user",
                    "children": [],
                    "message": {
                        "author": {"role": "assistant"},
                        "create_time": 100,
                        "content": {"content_type": "text", "parts": ["Old abandoned answer about MongoDB."]},
                    },
                },
                "new-assistant": {
                    "id": "new-assistant",
                    "parent": "user",
                    "children": [],
                    "message": {
                        "author": {"role": "assistant"},
                        "create_time": 200,
                        "content": {"content_type": "text", "parts": ["Newer answer suggesting PgBouncer."]},
                    },
                },
            },
        }
        payload = importers.parse_chatgpt_conversation(conv)
        assert payload is not None
        texts = [t["text"] for t in payload["metadata"]["turns"]]
        self.assertTrue(any("Newer answer" in t for t in texts))
        self.assertFalse(any("Old abandoned" in t for t in texts))
        # A stale current_node id falls back the same way.
        stale = {**conv, "current_node": "does-not-exist"}
        payload2 = importers.parse_chatgpt_conversation(stale)
        assert payload2 is not None
        self.assertEqual(payload2["metadata"]["turns"], payload["metadata"]["turns"])

    def test_current_node_selects_branch(self) -> None:
        conv = chatgpt_conversation()
        conv["mapping"]["node-old"] = {
            "id": "node-old",
            "parent": "node-user",
            "children": [],
            "message": {
                "author": {"role": "assistant"},
                "create_time": 9999999999,
                "content": {"content_type": "text", "parts": ["This other branch must not be used."]},
            },
        }
        conv["mapping"]["node-user"]["children"] = ["node-assistant", "node-old"]
        payload = importers.parse_chatgpt_conversation(conv)
        assert payload is not None
        texts = [t["text"] for t in payload["metadata"]["turns"]]
        self.assertTrue(any("PgBouncer" in t for t in texts))
        self.assertFalse(any("must not be used" in t for t in texts))

    def test_flattened_messages_fallback_and_empty_conversations(self) -> None:
        conv = {
            "title": "Flat export",
            "messages": [
                {"role": "user", "content": "We decided to keep the Postgres pool small."},
                {"role": "assistant", "content": "Sure, PgBouncer can help with connection pressure."},
                {"role": "system", "content": "ignored"},
            ],
        }
        payload = importers.parse_chatgpt_conversation(conv)
        assert payload is not None
        self.assertEqual(payload["title"], "Flat export")
        self.assertEqual(payload["metadata"]["turn_count"], 2)
        self.assertEqual(payload["metadata"]["turns"][0]["role"], "user")
        self.assertEqual(importers.parse_chatgpt_conversation({"title": "only system", "messages": []}), None)
        self.assertEqual(importers.parse_chatgpt_conversation("not a dict"), None)  # type: ignore[arg-type]
        no_user = {
            "title": "system only",
            "messages": [{"role": "system", "content": "You are helpful."}],
        }
        self.assertIsNone(importers.parse_chatgpt_conversation(no_user))

    def test_missing_id_uses_empty_url_and_update_time(self) -> None:
        conv = {
            "title": "No id",
            "update_time": "2026-01-02T03:04:05Z",
            "turns": [{"role": "user", "text": "We decided to use Postgres for the backend."}],
        }
        payload = importers.parse_chatgpt_conversation(conv)
        assert payload is not None
        self.assertEqual(payload["url"], "")
        self.assertEqual(payload["occurred_at"], "2026-01-02T03:04:05+00:00")


class TestClaudeExport(ImporterTestCase):
    def test_parse_claude_conversation(self) -> None:
        payload = importers.parse_claude_conversation(claude_conversation())
        assert payload is not None
        self.assertEqual(payload["source"], "claude")
        self.assertEqual(payload["source_kind"], "ai_conversation")
        self.assertEqual(payload["url"], "https://claude.ai/chat/claude-1")
        self.assertEqual(payload["title"], "React state for Orion")
        self.assertEqual(payload["occurred_at"], "2026-12-01T10:00:00+00:00")
        turns = payload["metadata"]["turns"]
        self.assertEqual([t["role"] for t in turns], ["user", "assistant"])
        self.assertIn("Zustand", turns[0]["text"])
        self.assertIn("Redux instead of Zustand", turns[1]["text"])
        self.assertEqual(payload["metadata"]["source_app"], "claude")
        self.assertEqual(payload["metadata"]["imported_from"], "claude_export")

    def test_claude_defaults_and_empty(self) -> None:
        payload = importers.parse_claude_conversation(
            {"id": "abc", "chat_messages": [{"sender": "human", "text": "Hello there"}]}
        )
        assert payload is not None
        self.assertEqual(payload["url"], "https://claude.ai/chat/abc")
        self.assertEqual(payload["title"], "Claude conversation")
        self.assertEqual(importers.parse_claude_conversation({"chat_messages": []}), None)
        self.assertEqual(importers.parse_claude_conversation({"chat_messages": [{"sender": "system", "text": "x"}]}), None)


class TestGenericExportAndParsing(ImporterTestCase):
    def test_load_maybe_json_variants(self) -> None:
        data = [{"a": 1}]
        self.assertEqual(importers.load_maybe_json(data), data)
        self.assertEqual(importers.load_maybe_json(json.dumps(data)), data)
        self.assertEqual(importers.load_maybe_json(""), [])
        self.assertEqual(importers.load_maybe_json("   "), [])
        path = Path(self.tmp.name) / "export.json"
        path.write_text(json.dumps({"conversations": data}), encoding="utf-8")
        self.assertEqual(importers.load_maybe_json(str(path)), {"conversations": data})
        # UTF-8 BOM in a JSON string is tolerated.
        self.assertEqual(importers.load_maybe_json("\ufeff[1, 2]"), [1, 2])
        with self.assertRaises(json.JSONDecodeError):
            importers.load_maybe_json("{broken")

    def test_generic_conversation_roles_and_wrappers(self) -> None:
        conv = {
            "title": "Gemini notes",
            "url": "https://gemini.google.com/app/xyz",
            "created_at": "2026-11-05T08:00:00Z",
            "turns": [
                {"author": "me", "text": "We decided to use Postgres for the backend."},
                {"author": "model", "content": [{"text": "You could consider PgBouncer too."}]},
                {"author": "system", "text": "ignored"},
            ],
        }
        payloads = importers.parse_export({"data": {"conversations": [conv, "skip me", {"title": "empty"}]}}, source="gemini")
        self.assertEqual(len(payloads), 1)
        payload = payloads[0]
        self.assertEqual(payload["source"], "gemini")
        self.assertEqual(payload["url"], "https://gemini.google.com/app/xyz")
        self.assertEqual(payload["title"], "Gemini notes")
        self.assertEqual([t["role"] for t in payload["metadata"]["turns"]], ["user", "assistant"])
        self.assertEqual(payload["occurred_at"], "2026-11-05T08:00:00+00:00")
        self.assertEqual(payload["metadata"]["imported_from"], "generic_json")

        # Every wrapper shape is recognised.
        self.assertEqual(len(importers.parse_export({"chats": [conv]}, source="gemini")), 1)
        self.assertEqual(len(importers.parse_export({"items": [conv]}, source="gemini")), 1)
        self.assertEqual(len(importers.parse_export({"conversations": [conv]}, source="gemini")), 1)
        self.assertEqual(len(importers.parse_export([conv], source="gemini")), 1)
        self.assertEqual(importers.parse_export([conv], source="chatgpt"), [])
        self.assertEqual(importers.parse_export({"unrelated": True}), [])
        self.assertEqual(importers.parse_export("[]"), [])

    def test_chatgpt_source_falls_back_to_claude_shape(self) -> None:
        payloads = importers.parse_export({"conversations": [claude_conversation()]}, source="chatgpt")
        self.assertEqual(len(payloads), 1)
        # The Claude-shaped conversation is recognised and keeps its real source.
        self.assertEqual(payloads[0]["source"], "claude")
        self.assertIn("Zustand", payloads[0]["metadata"]["turns"][0]["text"])

    def test_unix_and_iso_time_helpers(self) -> None:
        self.assertEqual(importers._iso_from_value(1766224800), "2025-12-20T10:00:00+00:00")
        self.assertEqual(importers._iso_from_value("2026-12-01T10:00:00Z"), "2026-12-01T10:00:00+00:00")
        self.assertEqual(importers._iso_from_value(0), "")
        self.assertEqual(importers._iso_from_value("not a date"), "")
        self.assertEqual(importers._iso_from_value(None), "")


class TestImportPipeline(ImporterTestCase):
    def test_import_goes_through_pipeline_and_dedupes(self) -> None:
        payloads = importers.parse_export({"conversations": [chatgpt_conversation()]}, source="chatgpt") + importers.parse_export(
            {"conversations": [claude_conversation()]}, source="claude"
        )
        summary = importers.import_conversations(self.store, payloads)
        self.assertEqual(summary["total"], 2)
        self.assertEqual(summary["considered"], 2)
        self.assertEqual(summary["imported"], 2)
        self.assertEqual(summary["processed"], 2)
        self.assertEqual(summary["inbox"], 0)
        self.assertEqual(summary["duplicates"], 0)
        self.assertEqual(summary["failed"], 0)
        self.assertEqual(summary["rejected"], 0)
        self.assertGreaterEqual(summary["items"], 4)
        self.assertEqual(summary["errors"], [])
        events = summary["events"]
        self.assertEqual(len(events), 2)
        chatgpt_event = next(e for e in events if e["project_id"] == self.apollo["id"])
        claude_event = next(e for e in events if e["project_id"] == self.orion["id"])
        self.assertEqual(chatgpt_event["status"], "processed")
        self.assertEqual(claude_event["status"], "processed")

        # Raw events keep the conversation turns and items keep provenance.
        raw = EventRepository(self.store).get(chatgpt_event["event_id"])
        assert raw is not None
        self.assertEqual(len(raw["metadata"]["turns"]), 2)
        raw_items = [self.store.get_item(i) for i in raw["item_ids"]]
        self.assertTrue(all(i is not None for i in raw_items))
        statuses = {i["status"] for i in raw_items if i}
        self.assertIn("confirmed_decision", statuses)
        self.assertIn("ai_suggestion", statuses)
        self.assertTrue(all(i["source_app"] == "chatgpt" for i in raw_items if i))
        claude_items = [self.store.get_item(i) for i in EventRepository(self.store).get(claude_event["event_id"])["item_ids"]]
        self.assertTrue(all(i["source_app"] == "claude" for i in claude_items if i))

        # Re-importing the same conversations is fully deduplicated.
        again = importers.import_conversations(self.store, payloads)
        self.assertEqual(again["imported"], 2)
        self.assertEqual(again["duplicates"], 2)
        self.assertEqual(again["processed"], 0)
        self.assertEqual(again["items"], 0)
        self.assertTrue(all(e.get("duplicate") for e in again["events"]))

    def test_limit_and_background_processing(self) -> None:
        payloads = importers.parse_export(
            {"conversations": [chatgpt_conversation(), claude_conversation()]}, source="chatgpt"
        )
        # The Claude-shaped conversation is still parsed via fallback.
        self.assertEqual(len(payloads), 2)
        limited = importers.import_conversations(self.store, payloads, limit=1)
        self.assertEqual(limited["considered"], 1)
        self.assertEqual(limited["imported"], 1)
        pending = importers.import_conversations(
            self.store, payloads[1:], process=False
        )
        self.assertEqual(pending["imported"], 1)
        self.assertEqual(pending["processed"], 0)
        raw = EventRepository(self.store).get(pending["events"][0]["event_id"])
        assert raw is not None
        self.assertEqual(raw["status"], "pending")
        processed = pipeline.process_pending(self.store)
        self.assertEqual(len(processed), 1)
        self.assertIn(processed[0]["status"], ("processed", "needs_review"))
        self.assertEqual(EventRepository(self.store).get(raw["id"])["status"], processed[0]["status"])

    def test_import_summary_counts_inbox_rejected_and_failures(self) -> None:
        unrelated = importers.parse_export(
            [
                {
                    "title": "Knitting circle notes",
                    "turns": [
                        {
                            "role": "user",
                            "text": "We talked about rows of stitches and yarn colours for warm winter scarves. " * 6,
                        }
                    ],
                }
            ],
            source="gemini",
        )
        summary = importers.import_conversations(self.store, unrelated)
        self.assertEqual(summary["imported"], 1)
        self.assertEqual(summary["inbox"], 1)
        self.assertEqual(summary["processed"], 0)
        self.assertEqual(summary["items"], 0)
        inbox_id = summary["events"][0]["event_id"]
        raw = EventRepository(self.store).get(inbox_id)
        assert raw is not None
        self.assertEqual(raw["status"], "needs_review")
        self.assertIn("suggested_project", raw["metadata"])
        # Correcting from the inbox turns it into memory in that project.
        corrected = pipeline.classify_event(self.store, inbox_id, "Apollo")
        self.assertEqual(corrected["event"]["status"], "processed")
        self.assertTrue(corrected["items"])

        # Paused capture rejects imports politely.
        self.store.update_settings({"capture_paused": True})
        blocked = importers.import_conversations(
            self.store, importers.parse_export({"conversations": [chatgpt_conversation()]}, "chatgpt")
        )
        self.assertEqual(blocked["imported"], 0)
        self.assertEqual(blocked["rejected"], 1)
        self.assertIn("paused", blocked["errors"][0])
        self.store.update_settings({"capture_paused": False})

        # Non-dict entries are rejected rather than crashing the batch.
        odd = importers.import_conversations(self.store, ["not a dict", 123])  # type: ignore[list-item]
        self.assertEqual(odd["rejected"], 2)
        self.assertEqual(odd["imported"], 0)

        # One failing conversation does not stop the rest of the batch.
        original = pipeline.ingest
        good = importers.parse_export({"conversations": [claude_conversation()]}, "claude")[0]
        boom = {**good, "title": "Boom"}

        def flaky(store, payload, process=True):
            if payload.get("title") == "Boom":
                raise RuntimeError("boom")
            return original(store, payload, process=process)

        with mock.patch.object(importers.pipeline, "ingest", side_effect=flaky):
            mixed = importers.import_conversations(self.store, [boom, good])
        self.assertEqual(mixed["failed"], 1)
        self.assertEqual(mixed["imported"], 1)
        self.assertEqual(mixed["processed"], 1)
        self.assertIn("Boom", mixed["errors"][0])
        self.assertIn("RuntimeError: boom", mixed["errors"][0])

    def test_import_redacts_secrets_and_respects_source_switch(self) -> None:
        conv = {
            "title": "Postgres pool with key",
            "turns": [
                {
                    "role": "user",
                    "text": "We decided to cap the Postgres connection pool at 20 connections. "
                    "Use api key sk-abcdefghijklmnopqrstuvwx for the test database.",
                }
            ],
        }
        summary = importers.import_conversations(self.store, importers.parse_export([conv], source="gemini"))
        self.assertEqual(summary["processed"], 1)
        raw = EventRepository(self.store).get(summary["events"][0]["event_id"])
        assert raw is not None
        self.assertNotIn("sk-abcdef", raw["content"])
        self.assertNotIn("sk-abcdef", json.dumps(raw["metadata"]))
        self.assertIn("[REDACTED]", raw["content"])
        item = self.store.get_item(raw["item_ids"][0])
        self.assertNotIn("sk-abcdef", item["body"])

        # AI chat source switch blocks imports like any live AI conversation.
        self.store.update_settings({"sources": {"ai_chat": False}})
        blocked = importers.import_conversations(
            self.store, importers.parse_export({"conversations": [chatgpt_conversation()]}, "chatgpt")
        )
        self.assertEqual(blocked["rejected"], 1)
        self.assertIn("ai_chat", blocked["errors"][0])

    def test_import_export_helper_returns_summary(self) -> None:
        summary = importers.import_export(self.store, {"conversations": [chatgpt_conversation()]}, source="chatgpt")
        self.assertEqual(summary["source"], "chatgpt")
        self.assertEqual(summary["imported"], 1)
        self.assertEqual(summary["processed"], 1)
        path = Path(self.tmp.name) / "chatgpt.json"
        path.write_text(json.dumps([chatgpt_conversation()]), encoding="utf-8")
        summary2 = importers.import_export(self.store, str(path), source="chatgpt")
        self.assertEqual(summary2["imported"], 1)
        self.assertEqual(summary2["duplicates"], 1)


if __name__ == "__main__":
    unittest.main()
