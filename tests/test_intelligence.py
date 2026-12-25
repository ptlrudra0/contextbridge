"""Tests for the intelligence pipeline: privacy, extraction, classification,
curation (dedupe/contradiction/supersession), settings and data rights.

All tests use the deterministic hash embedder so they run offline.
"""

from __future__ import annotations

import json
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from contextbridge import extract, pipeline, privacy, relations, relevance  # noqa: E402
from contextbridge.embeddings import HashEmbedder  # noqa: E402
from contextbridge.events import EventRepository  # noqa: E402
from contextbridge.store import Store  # noqa: E402


class PipelineTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Path(self.tmp.name) / "test.db"
        self.store = Store(self.db, embedder=HashEmbedder())
        self.apollo = self.store.create_project(
            "Apollo", "backend API and database", keywords="postgres, database, connection pool, fastapi, backend"
        )
        self.orion = self.store.create_project(
            "Orion", "frontend web app", keywords="react, zustand, frontend, css, state"
        )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def chat(self, text: str, title="Postgres notes", url="https://chatgpt.com/c/1", when="2026-12-20T10:00:00Z"):
        return pipeline.ingest(
            self.store,
            {
                "source": "chatgpt",
                "source_kind": "ai_conversation",
                "url": url,
                "title": title,
                "metadata": {"turns": [{"role": "user", "text": text}]},
                "occurred_at": when,
            },
        )

    def page(self, url="https://docs.example.com/apollo", title="Apollo docs", content=None, when=None):
        payload = {
            "source": "chrome-extension",
            "source_kind": "web_page",
            "url": url,
            "title": title,
            "content": content or ("The Apollo backend uses Postgres database connections. " * 8),
        }
        if when:
            payload["occurred_at"] = when
        return pipeline.ingest(self.store, payload)


class TestPrivacy(unittest.TestCase):
    def test_sensitive_sites_and_paths_blocked(self) -> None:
        self.assertFalse(privacy.check_url("https://accounts.google.com/signin")[0])
        self.assertFalse(privacy.check_url("https://www.paypal.com/myaccount")[0])
        self.assertFalse(privacy.check_url("https://example.com/login")[0])
        self.assertEqual(privacy.check_url("https://example.com/login")[1], "sensitive_page")
        allowed, reason = privacy.check_url("https://docs.example.com/guide")
        self.assertTrue(allowed)
        self.assertEqual(reason, "ok")

    def test_excluded_domain_matches_subdomains(self) -> None:
        ok, reason = privacy.check_url("https://www.reddit.com/r/python", ["reddit.com"])
        self.assertFalse(ok)
        self.assertEqual(reason, "excluded_domain")
        self.assertTrue(privacy.check_url("https://notreddit.com/x", ["reddit.com"])[0])
        self.assertTrue(privacy.check_url("https://example.com/x", ["reddit.com"])[0])

    def test_canonical_url_drops_tracking_and_fragments(self) -> None:
        a = privacy.canonical_url("https://Example.com/page/?utm_source=x&b=2&a=1#frag")
        b = privacy.canonical_url("https://example.com/page?a=1&b=2")
        self.assertEqual(a, b)
        self.assertNotIn("utm_source", a)

    def test_secret_detection_and_redaction(self) -> None:
        samples = [
            "key sk-abcdefghijklmnopqrstuvwx here",
            "AKIAIOSFODNN7EXAMPLE",
            "token ghp_abcdefghijklmnopqrstuvwxyz0123456789",
            "card 4111 1111 1111 1111",
            "password: hunter2password",
            "-----BEGIN PRIVATE KEY-----\nabc\n-----END PRIVATE KEY-----",
        ]
        for sample in samples:
            self.assertTrue(privacy.contains_secret(sample), sample)
        self.assertFalse(privacy.contains_secret("a normal sentence about databases"))
        redacted, count = privacy.redact_secrets(samples[0])
        self.assertGreaterEqual(count, 1)
        self.assertNotIn("sk-abcdef", redacted)
        self.assertIn("[REDACTED]", redacted)
        nested = privacy.redact_object({"token": "AKIAIOSFODNN7EXAMPLE", "list": ["sk-abcdefghijklmnopqrstuvwx"]})
        self.assertEqual(nested["token"], "[REDACTED]")
        self.assertEqual(nested["list"][0], "[REDACTED]")


class TestExtraction(unittest.TestCase):
    def test_detect_kind_cues(self) -> None:
        self.assertEqual(extract.detect_kind("We decided to use SQLite for local storage.")[0], "decision")
        self.assertEqual(extract.detect_kind("The API must respond within 200ms.")[0], "constraint")
        self.assertEqual(extract.detect_kind("Found that batch size 64 is fastest.")[0], "finding")
        self.assertEqual(extract.detect_kind("We deployed the new ingestion worker yesterday.")[0], "implementation")
        self.assertEqual(extract.detect_kind("Open question: which region should host the database?")[0], "question")
        self.assertEqual(extract.detect_kind("Maybe we could try PgBouncer.")[0], "idea")
        self.assertIsNone(extract.detect_kind("The page has a blue header and a sidebar."))

    def test_boilerplate_is_filtered(self) -> None:
        self.assertTrue(extract.is_boilerplate("We use cookies to improve your experience on this site."))
        self.assertTrue(extract.is_boilerplate("Accept all cookies"))
        self.assertFalse(extract.is_boilerplate("We decided to cap the database pool at twenty connections."))

    def test_web_page_extraction_keeps_decision_and_summary(self) -> None:
        text = (
            "We use cookies to improve your experience.\n"
            "We decided to use Postgres with a connection pool capped at 20 connections per pod.\n"
            "The API must answer dashboard queries in under 300 milliseconds.\n"
        ) + " ".join(
            f"Section {i} explains how the Postgres database connection pool is configured for the backend API." for i in range(1, 25)
        )
        candidates = extract.extract_candidates(
            {"source": "chrome-extension", "source_kind": "web_page", "title": "Postgres guide", "content": text, "url": "https://example.com/guide", "metadata": {}}
        )
        kinds = {c["kind"] for c in candidates}
        self.assertIn("decision", kinds)
        self.assertIn("constraint", kinds)
        self.assertTrue(all("cookies" not in c["body"].lower() for c in candidates))
        self.assertTrue(any(c["kind"] == "finding" and "summary" in c["tags"] for c in candidates))

    def test_conversation_marks_assistant_as_ai_suggestion(self) -> None:
        candidates = extract.extract_candidates(
            {
                "source": "chatgpt",
                "source_kind": "ai_conversation",
                "title": "Pool sizing",
                "content": "",
                "url": "https://chatgpt.com/c/1",
                "metadata": {
                    "turns": [
                        {"role": "user", "text": "We decided to cap the Postgres connection pool at 20 connections. It must stay below 30 on each pod."},
                        {"role": "assistant", "text": "Sure. You could use PgBouncer as an alternative to reduce connection pressure. I suggest adding an index on orders."},
                    ]
                },
            }
        )
        statuses = {c["status"] for c in candidates}
        self.assertIn("confirmed_decision", statuses)
        self.assertIn("constraint", statuses)
        self.assertIn("ai_suggestion", statuses)
        self.assertTrue(any(c["source_url"] if c.get("source_url") else True for c in candidates))
        self.assertTrue(all(c["confidence"] <= 0.55 for c in candidates if c["status"] == "ai_suggestion"))

    def test_youtube_segments_have_timestamp_links(self) -> None:
        candidates = extract.extract_candidates(
            {
                "source": "youtube",
                "source_kind": "youtube_video",
                "url": "https://www.youtube.com/watch?v=abc123",
                "title": "Postgres talk",
                "content": "",
                "metadata": {
                    "segments": [
                        {"t": 12, "text": "Welcome to the talk about database performance."},
                        {"t": 75, "text": "The key trick is to cap the Postgres connection pool at 20 connections per pod."},
                        {"t": 200, "text": "We discovered that PgBouncer reduces connection overhead dramatically."},
                    ]
                },
            }
        )
        self.assertGreaterEqual(len(candidates), 2)
        titles = " ".join(c["title"] for c in candidates)
        self.assertIn("[01:15]", titles)
        self.assertIn("t=75s", " ".join(c.get("source_url", "") for c in candidates))
        self.assertEqual(extract.youtube_timestamp_url("https://youtu.be/abc?t=5", 70), "https://youtu.be/abc?t=70s")
        self.assertEqual(extract.format_timestamp(3725), "62:05")

    def test_transcript_metadata_fallback(self) -> None:
        candidates = extract.extract_candidates(
            {
                "source": "youtube",
                "source_kind": "youtube_video",
                "url": "https://www.youtube.com/watch?v=abc",
                "title": "Transcript video",
                "metadata": {"transcript": "[00:10] We learned that batching writes improves throughput by 3x.\n[02:00] The API must retry idempotently."},
                "content": "",
            }
        )
        self.assertTrue(candidates)
        self.assertTrue(any("00:10" in c["body"] for c in candidates))

    def test_manual_preserves_kind_status_and_tags(self) -> None:
        event = {
            "source": "mcp",
            "source_kind": "note",
            "title": "Pool limit",
            "content": "We decided to cap the pool at twenty.",
            "metadata": {"item_kind": "decision", "item_status": "confirmed_decision", "tags": ["capacity", "db"]},
        }
        cands = extract.extract_candidates(event)
        self.assertEqual(len(cands), 1)
        self.assertEqual(cands[0]["status"], "confirmed_decision")
        self.assertEqual(cands[0]["kind"], "decision")
        self.assertIn("capacity", cands[0]["tags"])
        self.assertIn("db", cands[0]["tags"])


class TestSettingsAndTokens(PipelineTestCase):
    def test_settings_defaults_validation_and_merge(self) -> None:
        defaults = self.store.get_settings()
        self.assertFalse(defaults["capture_paused"])
        self.assertTrue(defaults["sources"]["web"])
        with self.assertRaises(ValueError):
            self.store.update_settings({"sources": {"ai_chat": "yes"}})
        with self.assertRaises(ValueError):
            self.store.update_settings({"nope": 1})
        with self.assertRaises(ValueError):
            self.store.update_settings({"auto_assign_threshold": 2})
        with self.assertRaises(ValueError):
            self.store.update_settings({"excluded_domains": ["bad domain/"]})
        updated = self.store.update_settings(
            {"capture_paused": True, "sources": {"youtube": False}, "excluded_domains": ["https://www.Reddit.com/r/x", "reddit.com"],
             "auto_assign_threshold": 0.4}
        )
        self.assertTrue(updated["capture_paused"])
        self.assertFalse(updated["sources"]["youtube"])
        self.assertTrue(updated["sources"]["web"])
        self.assertEqual(updated["excluded_domains"], ["reddit.com"])
        self.assertEqual(updated["auto_assign_threshold"], 0.4)
        reset = self.store.reset_settings()
        self.assertFalse(reset["capture_paused"])
        self.assertTrue(reset["sources"]["youtube"])

    def test_api_token_rotation_storage_and_env_override(self) -> None:
        self.assertFalse(self.store.has_api_token())
        token = self.store.rotate_api_token()
        self.assertTrue(token.startswith("cbt_"))
        self.assertTrue(self.store.has_api_token())
        self.assertTrue(self.store.verify_api_token(token))
        self.assertFalse(self.store.verify_api_token("wrong"))
        con = sqlite3.connect(self.db)
        stored = con.execute("SELECT value FROM settings WHERE key = 'api_token_hash'").fetchone()[0]
        con.close()
        self.assertNotIn(token, stored)
        self.assertNotIn("api_token_hash", self.store.get_settings())
        with mock.patch.dict(os.environ, {"CONTEXTBRIDGE_API_TOKEN": "env-secret-token"}):
            self.assertTrue(self.store.verify_api_token("env-secret-token"))
            self.assertFalse(self.store.verify_api_token(token))
        self.store.clear_api_token()
        self.assertFalse(self.store.has_api_token())

    def test_project_policy_updates(self) -> None:
        proj = self.store.update_project("Apollo", keywords=["payments", "stripe"], auto_capture=False, allowed_sources=["youtube", "web"])
        self.assertEqual(proj["keywords"], ["payments", "stripe"])
        self.assertFalse(proj["auto_capture"])
        self.assertEqual(proj["allowed_sources"], ["youtube", "web"])
        with self.assertRaises(ValueError):
            self.store.update_project("Apollo", allowed_sources=["bogus"])
        with self.assertRaises(ValueError):
            self.store.update_project("Apollo", unknown_field=1)
        listed = self.store.list_projects()
        self.assertFalse([p for p in listed if p["name"] == "Apollo"][0]["auto_capture"])


class TestClassificationAndInbox(PipelineTestCase):
    def test_ai_conversation_auto_classified_with_distinct_statuses(self) -> None:
        result = pipeline.ingest(
            self.store,
            {
                "source": "chatgpt",
                "source_kind": "ai_conversation",
                "url": "https://chatgpt.com/c/abc",
                "title": "Postgres connection pool sizing",
                "metadata": {
                    "turns": [
                        {"role": "user", "text": "We decided to cap the Postgres connection pool at 20 connections because RDS allows 100 and we run four pods."},
                        {"role": "assistant", "text": "Sure. You could use PgBouncer as an alternative to reduce Postgres connection pressure. I also suggest adding an index on the orders table."},
                    ]
                },
                "occurred_at": "2026-12-20T10:00:00Z",
            },
        )
        self.assertTrue(result["accepted"])
        self.assertEqual(result["status"], "processed")
        self.assertEqual(result["event"]["project_id"], self.apollo["id"])
        self.assertGreaterEqual(len(result["items"]), 2)
        statuses = {i["status"] for i in result["items"]}
        self.assertIn("confirmed_decision", statuses)
        self.assertIn("ai_suggestion", statuses)
        # Every created item carries provenance back to the raw event.
        event_id = result["event"]["id"]
        for item in result["items"]:
            self.assertEqual(item["source_event_id"], event_id)
            self.assertEqual(item["source_url"], "https://chatgpt.com/c/abc")
            self.assertIn("chatgpt", item["source_app"].lower())
            self.assertEqual(self.store.list_item_sources(item["id"])[0]["event_id"], event_id)
        # Raw history keeps the original utterances.
        raw = EventRepository(self.store).get(event_id)
        self.assertIn("four pods", raw["content"])
        self.assertEqual(len(raw["metadata"]["turns"]), 2)
        # Orion sees nothing.
        self.assertEqual(self.store.search("Orion", "Postgres connection pool"), [])

    def test_low_confidence_goes_to_inbox_then_feedback_teaches_classifier(self) -> None:
        # Content that does not match either project's keywords/items -> inbox.
        first = pipeline.ingest(
            self.store,
            {
                "source": "chrome-extension",
                "source_kind": "web_page",
                "url": "https://docs.example.com/apollo-migrations",
                "title": "Apollo migration runbook",
                "content": "This runbook explains the zero downtime Postgres migration procedure. " * 6,
            },
        )
        self.assertEqual(first["status"], "needs_review")
        self.assertIsNone(first["event"]["project_id"])
        self.assertEqual(first["items"], [])
        inbox = pipeline.list_inbox(self.store)
        self.assertEqual([e["id"] for e in inbox], [first["event"]["id"]])

        corrected = pipeline.classify_event(self.store, first["event"]["id"], "Apollo")
        self.assertEqual(corrected["event"]["status"], "processed")
        self.assertEqual(corrected["event"]["project_id"], self.apollo["id"])
        self.assertTrue(corrected["event"]["corrected"])
        self.assertEqual(len(corrected["items"]), 1)
        self.assertIsNotNone(corrected["feedback"])
        self.assertEqual(corrected["feedback"]["project_id"], self.apollo["id"])
        self.assertEqual(pipeline.list_inbox(self.store), [])

        # A similar page from the same docs site now lands in Apollo automatically.
        second = pipeline.ingest(
            self.store,
            {
                "source": "chrome-extension",
                "source_kind": "web_page",
                "url": "https://docs.example.com/apollo-migrations-part-2",
                "title": "Apollo migration runbook part 2",
                "content": "Another zero downtime Postgres migration runbook for the Apollo database. " * 6,
            },
        )
        self.assertEqual(second["status"], "processed")
        self.assertEqual(second["event"]["project_id"], self.apollo["id"])

    def test_dismissing_inbox_event_keeps_raw_history_filtered(self) -> None:
        r = self.page(url="https://unrelated.example.org/knitting", title="Knitting patterns", content="Rows of stitches and yarn colours. " * 10)
        self.assertEqual(r["status"], "needs_review")
        dismissed = pipeline.classify_event(self.store, r["event"]["id"], None)
        self.assertTrue(dismissed["dismissed"])
        self.assertEqual(dismissed["event"]["status"], "filtered")
        self.assertTrue(dismissed["event"]["corrected"])
        self.assertEqual(pipeline.list_inbox(self.store), [])
        self.assertIsNotNone(EventRepository(self.store).get(r["event"]["id"]))

    def test_pause_source_switch_and_exclusions(self) -> None:
        self.store.update_settings({"capture_paused": True})
        blocked = self.page()
        self.assertFalse(blocked["accepted"])
        self.assertEqual(blocked["reason"], "capture is paused")
        self.assertIsNone(blocked["event"])
        # Manual saves are explicit and still work while automatic capture is paused.
        saved = pipeline.save_manual(self.store, "Apollo", "Manual note", "We decided to keep connection pool small.", kind="decision")
        self.assertEqual(saved["status"], "confirmed_decision")

        self.store.update_settings({"capture_paused": False, "sources": {"web": False}})
        self.assertEqual(self.page()["reason"], "source category 'web' is disabled in settings")
        # AI chat is still enabled.
        self.assertEqual(self.chat("We decided to use Postgres for the backend database.")["status"], "processed")
        self.store.update_settings({"sources": {"web": True}, "excluded_domains": ["reddit.com"]})
        excluded = self.page(url="https://www.reddit.com/r/postgres", title="Reddit thread")
        self.assertFalse(excluded["accepted"])
        self.assertIn("excluded_domain", excluded["reason"])

    def test_manual_capture_bypasses_pause_and_exclusions_but_not_sensitive_pages(self) -> None:
        self.store.update_settings(
            {"capture_paused": True, "sources": {"web": False}, "excluded_domains": ["reddit.com"]}
        )
        manual = pipeline.ingest(
            self.store,
            {
                "source": "chrome-extension",
                "source_kind": "web_page",
                "url": "https://www.reddit.com/r/postgres",
                "title": "Apollo Postgres thread",
                "content": "The Apollo backend Postgres database connection pool notes. " * 8,
                "metadata": {"manual_capture": True},
                "context": {"manual": True},
            },
        )
        self.assertTrue(manual["accepted"], manual)
        self.assertEqual(manual["status"], "processed", manual)
        self.assertTrue(manual["items"])
        self.assertEqual(manual["event"]["metadata"]["manual_capture"], True)

        # Explicit captures still never store sign-in or payment pages.
        for url, reason in (
            ("https://accounts.google.com/signin", "sensitive_site"),
            ("https://example.com/login", "sensitive_page"),
        ):
            blocked = pipeline.ingest(
                self.store,
                {
                    "source": "chrome-extension",
                    "source_kind": "web_page",
                    "url": url,
                    "title": "Sensitive " + reason,
                    "content": "The Apollo Postgres database notes. " * 8,
                    "metadata": {"manual_capture": True},
                },
            )
            self.assertFalse(blocked["accepted"])
            self.assertIn(reason, blocked["reason"])
            self.assertIsNone(blocked["event"])

    def test_secrets_redacted_before_storage(self) -> None:
        result = self.page(
            url="https://example.com/apollo-notes",
            title="Apollo key notes",
            content="Use this Apollo Postgres connection pool config with api key sk-abcdefghijklmnopqrstuvwx and password: supersecret123 for testing. " * 3,
        )
        self.assertTrue(result["accepted"])
        self.assertNotIn("sk-abcdef", result["event"]["content"])
        self.assertNotIn("supersecret123", result["event"]["content"])
        self.assertIn("[REDACTED]", result["event"]["content"])
        for item in result["items"]:
            self.assertNotIn("sk-abcdef", item["body"])
            self.assertNotIn("supersecret123", item["body"])

    def test_project_policies_respected(self) -> None:
        self.store.update_project("Apollo", auto_capture=False)
        self.store.update_project("Orion", allowed_sources=["youtube"])
        r = self.page()
        self.assertEqual(r["status"], "needs_review")
        self.assertIn("no project accepts automatic capture", r["event"]["classification_reason"])
        self.store.update_project("Apollo", auto_capture=True, allowed_sources=["youtube"])
        r2 = self.page(url="https://example.com/another", title="Another Apollo page")
        self.assertEqual(r2["status"], "needs_review")
        # Allowing only ai_chat for Apollo lets the chat through.
        self.store.update_project("Apollo", allowed_sources=["ai_chat"])
        r3 = self.chat("We decided to use Postgres for the Apollo backend database.")
        self.assertEqual(r3["status"], "processed")
        self.assertEqual(r3["event"]["project_id"], self.apollo["id"])

    def test_threshold_settings_change_outcome(self) -> None:
        self.store.update_settings({"auto_assign_threshold": 0.99, "auto_assign_margin": 0.5})
        r = self.chat("We decided to use Postgres for the Apollo backend database.")
        self.assertEqual(r["status"], "needs_review")
        self.store.update_settings({"auto_assign_threshold": 0.2, "auto_assign_margin": 0.01})
        r2 = pipeline.process_event(self.store, r["event"]["id"])
        self.assertEqual(r2["event"]["status"], "processed")


class TestCuration(PipelineTestCase):
    def test_fingerprint_dedupe_and_corroboration(self) -> None:
        url = "https://chatgpt.com/c/1?utm_source=share"
        a = self.chat("We decided to cap the Postgres connection pool at 20 connections because RDS allows 100 connections.", url=url)
        dup = self.chat("We decided to cap the Postgres connection pool at 20 connections because RDS allows 100 connections.", url="https://chatgpt.com/c/1?utm_campaign=other")
        self.assertTrue(dup["duplicate"])
        self.assertEqual(dup["event"]["id"], a["event"]["id"])
        self.assertEqual(len(self.store.project_items("Apollo")), 1)

        # Same decision captured from another source/document -> corroborated, not duplicated.
        b = self.chat(
            "We decided to cap the Postgres connection pool at 20 connections because RDS allows 100 connections.",
            title="Postgres pool decision from retro",
            url="https://example.com/retro",
        )
        self.assertFalse(b["duplicate"])
        self.assertIn("0 created, 1 corroborated", b["reason"])
        active = self.store.project_items("Apollo")
        self.assertEqual(len(active), 1)
        self.assertEqual(active[0]["id"], a["items"][0]["id"])
        sources = self.store.list_item_sources(active[0]["id"])
        self.assertEqual(len(sources), 2)
        self.assertEqual({s["url"] for s in sources}, {"https://chatgpt.com/c/1?utm_source=share", "https://example.com/retro"})

    def test_newer_decision_supersedes_older_decision(self) -> None:
        first = self.chat(
            "We decided to cap the Postgres connection pool at 20 connections because RDS allows 100 connections.",
            url="https://chatgpt.com/c/1",
            when="2026-12-20T10:00:00Z",
        )
        old_item = first["items"][0]
        second = self.chat(
            "We decided to cap the Postgres connection pool at 50 connections because RDS now allows 250 connections.",
            title="Updated connection pool decision",
            url="https://chatgpt.com/c/2",
            when="2026-12-21T10:00:00Z",
        )
        self.assertEqual(second["status"], "processed")
        new_item = second["items"][0]
        self.assertNotEqual(old_item["id"], new_item["id"])
        old_after = self.store.get_item(old_item["id"])
        self.assertEqual(old_after["superseded_by"], new_item["id"])
        active_ids = [i["id"] for i in self.store.project_items("Apollo")]
        self.assertEqual(active_ids, [new_item["id"]])
        all_items = self.store.project_items("Apollo", include_superseded=True)
        self.assertEqual(len(all_items), 2)
        # Search hides archived memory by default but can include it.
        default_hits = self.store.search("Apollo", "Postgres connection pool 20", limit=10)
        self.assertNotIn(old_item["id"], [h["id"] for h in default_hits])
        archived_hits = self.store.search("Apollo", "Postgres connection pool 20", limit=10, include_superseded=True)
        self.assertIn(old_item["id"], [h["id"] for h in archived_hits])
        rels = self.store.list_relations("Apollo")
        self.assertEqual([r["relation"] for r in rels], ["supersedes"])
        self.assertEqual(rels[0]["from_item_id"], new_item["id"])
        self.assertEqual(rels[0]["to_item_id"], old_item["id"])
        pack = self.store.context_pack("Apollo")
        self.assertIn("50 connections", pack)
        self.assertNotIn("at 20 connections", pack)
        self.assertIn("superseded item(s) archived", pack)
        status = self.store.project_status("Apollo")
        self.assertEqual(status["counts"]["items_active"], 1)
        self.assertEqual(status["counts"]["items_superseded"], 1)
        self.assertEqual(status["decisions"][0]["id"], new_item["id"])

    def test_ai_suggestion_never_supersedes_authoritative_memory(self) -> None:
        first = self.chat("We decided to use Postgres as the primary database for the Apollo backend.", url="https://chatgpt.com/c/1")
        decision = first["items"][0]
        self.assertEqual(decision["status"], "confirmed_decision")
        suggestion = pipeline.ingest(
            self.store,
            {
                "source": "chatgpt",
                "source_kind": "ai_conversation",
                "url": "https://chatgpt.com/c/2",
                "title": "Database alternatives",
                "metadata": {
                    "turns": [
                        {"role": "assistant", "text": "You could use MongoDB instead of Postgres as the primary database for Apollo backend."}
                    ]
                },
                "occurred_at": "2026-12-22T10:00:00Z",
            },
        )
        self.assertEqual(suggestion["status"], "processed")
        ai_item = suggestion["items"][0]
        self.assertEqual(ai_item["status"], "ai_suggestion")
        decision_after = self.store.get_item(decision["id"])
        self.assertEqual(decision_after["superseded_by"], "")
        self.assertEqual(decision_after["status"], "confirmed_decision")
        self.assertEqual(self.store.get_item(ai_item["id"])["superseded_by"], "")
        rels = self.store.list_relations("Apollo", relation="contradicts")
        self.assertTrue(rels)
        self.assertEqual(rels[0]["from_item_id"], ai_item["id"])
        self.assertEqual(rels[0]["to_item_id"], decision["id"])
        # Both are still active; the pack separates the unverified suggestion.
        active = self.store.project_items("Apollo")
        self.assertEqual({i["id"] for i in active}, {decision["id"], ai_item["id"]})
        pack = self.store.context_pack("Apollo")
        self.assertIn("AI suggestions (unverified)", pack)
        self.assertIn("Current memory", pack)
        status = self.store.project_status("Apollo")
        self.assertEqual(status["counts"]["conflicts"], 1)

    def test_older_conflicting_capture_does_not_override_newer_decision(self) -> None:
        newer = self.chat(
            "We decided to use Postgres as the primary database for the Apollo backend.",
            url="https://chatgpt.com/c/new",
            when="2026-12-22T10:00:00Z",
        )
        newer_item = newer["items"][0]
        older = pipeline.ingest(
            self.store,
            {
                "source": "chrome-extension",
                "source_kind": "web_page",
                "url": "https://docs.example.com/legacy-db",
                "title": "Apollo legacy database decision",
                "content": "We decided to use MySQL as the primary database for the Apollo backend. " * 3,
                "occurred_at": "2026-12-01T10:00:00Z",
                "requested_project_id": "Apollo",
            },
        )
        self.assertIn(older["status"], ("processed", "needs_review"))
        # Force explicit project to guarantee curation in Apollo.
        if older["status"] != "processed":
            corrected = pipeline.classify_event(self.store, older["event"]["id"], "Apollo")
        else:
            corrected = older
        self.assertEqual(corrected["status"], "processed")
        old_item = corrected["items"][0]
        self.assertEqual(self.store.get_item(newer_item["id"])["superseded_by"], "")
        self.assertEqual(self.store.get_item(old_item["id"])["superseded_by"], "")
        rels = self.store.list_relations("Apollo", relation="contradicts")
        self.assertTrue(rels)
        self.assertEqual({rels[0]["from_item_id"], rels[0]["to_item_id"]}, {old_item["id"], newer_item["id"]})

    def test_relations_are_project_scoped_and_cascade(self) -> None:
        apollo_item = pipeline.save_manual(
            self.store, "Apollo", "Primary database", "We decided to use Postgres as the primary database for Apollo backend.", kind="decision"
        )
        orion_item = pipeline.save_manual(
            self.store, "Orion", "Frontend state", "We decided to use Zustand for the Orion frontend state.", kind="decision"
        )
        with self.assertRaises(ValueError):
            self.store.add_relation(apollo_item["id"], orion_item["id"], "related", 0.5)
        with self.assertRaises(ValueError):
            self.store.add_relation(apollo_item["id"], apollo_item["id"], "related")
        # Manually related within Apollo, then item deletion cascades the relation.
        extra = pipeline.save_manual(self.store, "Apollo", "Pool note", "We decided to cap the Postgres connection pool at 20 connections.", kind="decision")
        rel = self.store.add_relation(apollo_item["id"], extra["id"], "related", 0.4, "manual")
        self.assertEqual(rel["relation"], "related")
        self.assertEqual(len(self.store.list_relations("Apollo", item_id=apollo_item["id"])), 1)
        self.assertEqual(self.store.list_relations("Orion"), [])
        self.assertTrue(self.store.delete_item(extra["id"]))
        self.assertEqual(self.store.list_relations("Apollo"), [])

    def test_manual_duplicate_save_returns_same_item(self) -> None:
        first = pipeline.save_manual(self.store, "Apollo", "Pool cap", "We decided to cap the Postgres connection pool at 20 connections.", kind="decision")
        second = pipeline.save_manual(self.store, "Apollo", "Pool cap", "We decided to cap the Postgres connection pool at 20 connections.", kind="decision")
        self.assertEqual(first["id"], second["id"])
        self.assertEqual(len(self.store.project_items("Apollo")), 1)
        self.assertEqual(first["status"], "confirmed_decision")


class TestYouTubeAndDataRights(PipelineTestCase):
    def test_youtube_end_to_end(self) -> None:
        r = pipeline.ingest(
            self.store,
            {
                "source": "youtube",
                "source_kind": "youtube_video",
                "url": "https://www.youtube.com/watch?v=abc123",
                "title": "Postgres performance talk",
                "metadata": {
                    "segments": [
                        {"t": 12, "text": "Welcome to the talk about database performance."},
                        {"t": 75, "text": "The key trick is to cap the Postgres connection pool at 20 connections per pod."},
                        {"t": 200, "text": "We discovered that PgBouncer reduces connection overhead dramatically."},
                    ]
                },
            },
        )
        self.assertEqual(r["status"], "processed")
        self.assertEqual(r["event"]["project_id"], self.apollo["id"])
        self.assertGreaterEqual(len(r["items"]), 2)
        self.assertTrue(all(i["status"] == "sourced_finding" for i in r["items"]))
        self.assertTrue(any("t=75s" in i["source_url"] for i in r["items"]))
        self.assertTrue(any("[01:15]" in i["title"] for i in r["items"]))
        self.assertTrue(any("t=75s" in s["url"] for i in r["items"] for s in self.store.list_item_sources(i["id"])))

    def test_export_delete_and_unshare(self) -> None:
        a = self.chat("We decided to use Postgres as the primary database for the Apollo backend.", url="https://chatgpt.com/c/a", title="Apollo database")
        b = self.chat("We decided to use Zustand for the Orion frontend state.", url="https://chatgpt.com/c/b", title="Orion frontend state")
        apollo_item = a["items"][0]
        orion_item = b["items"][0]
        self.assertEqual(a["event"]["project_id"], self.apollo["id"])
        self.assertEqual(b["event"]["project_id"], self.orion["id"])
        share = self.store.share_item(apollo_item["id"], "Orion", "see db choice")
        self.assertEqual(share["to_project"], "Orion")
        exported = self.store.export_data("Apollo")
        self.assertEqual(exported["scope"]["project"], "Apollo")
        self.assertTrue(any(i["id"] == apollo_item["id"] for i in exported["items"]))
        self.assertFalse(any(i["id"] == orion_item["id"] for i in exported["items"]))
        self.assertTrue(any(e["id"] == a["event"]["id"] for e in exported["events"]))
        self.assertFalse(any(e["id"] == b["event"]["id"] for e in exported["events"]))
        self.assertNotIn("api_token_hash", json.dumps(exported))
        self.assertTrue(any(s["id"] == share["share_id"] for s in exported["shares"]))

        unshared = self.store.unshare_item(apollo_item["id"], "Orion")
        self.assertEqual(unshared["removed"], 1)
        self.assertEqual(self.store.list_shares("Orion"), [])
        # Sharing again and unsharing with unknown target raises.
        self.store.share_item(apollo_item["id"], "Orion")
        with self.assertRaises(ValueError):
            self.store.unshare_item(apollo_item["id"], "Nope")
        self.assertEqual(self.store.unshare_item(apollo_item["id"])["removed"], 1)

        deleted = pipeline.delete_event(self.store, a["event"]["id"])
        self.assertTrue(deleted["deleted"])
        self.assertEqual(deleted["items_deleted"], 1)
        self.assertIsNone(self.store.get_item(apollo_item["id"]))
        self.assertIsNone(EventRepository(self.store).get(a["event"]["id"]))

        removed = self.store.delete_project("Orion")
        self.assertTrue(removed["deleted"])
        self.assertGreaterEqual(removed["items_deleted"], 1)
        self.assertGreaterEqual(removed["events_deleted"], 1)
        self.assertEqual([p["name"] for p in self.store.list_projects()], ["Apollo"])

    def test_hybrid_search_filters_and_isolation(self) -> None:
        a = self.chat("We decided to use Postgres as the primary database for the Apollo backend.", url="https://chatgpt.com/c/a")
        note = pipeline.save_manual(self.store, "Apollo", "Deployment checklist", "Production deployment steps for the backend API.", kind="note")
        self.store.create_project("Empty")
        hits = self.store.search("Apollo", "Postgres database", kinds=["decision"])
        self.assertEqual([h["id"] for h in hits], [a["items"][0]["id"]])
        hits_note = self.store.search("Apollo", "deployment steps", kinds=["note"])
        self.assertEqual([h["id"] for h in hits_note], [note["id"]])
        self.assertTrue(hits_note[0]["lexical_score"] > 0)
        self.assertEqual(self.store.search("Empty", "Postgres database"), [])
        self.store.share_item(a["items"][0]["id"], "Empty")
        shared_hits = self.store.search("Empty", "Postgres database")
        self.assertEqual(len(shared_hits), 1)
        self.assertTrue(shared_hits[0]["shared"])
        self.assertEqual(shared_hits[0]["shared_from"], "Apollo")
        # Sharing in the other direction must not leak Orion/Apollo items.
        self.assertEqual(self.store.search("Apollo", "Zustand frontend state"), [])


class TestMigrationAndLegacy(unittest.TestCase):
    def test_old_database_upgrades_in_place(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "old.db"
            con = sqlite3.connect(path)
            con.executescript(
                """
                CREATE TABLE projects (id TEXT PRIMARY KEY, name TEXT NOT NULL UNIQUE COLLATE NOCASE,
                    description TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL);
                CREATE TABLE items (id TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
                    kind TEXT NOT NULL DEFAULT 'note', title TEXT NOT NULL, body TEXT NOT NULL,
                    tags TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
                CREATE TABLE embeddings (item_id TEXT PRIMARY KEY REFERENCES items(id) ON DELETE CASCADE,
                    model TEXT NOT NULL, dim INTEGER NOT NULL, norm REAL NOT NULL, vector BLOB NOT NULL);
                CREATE TABLE shares (id TEXT PRIMARY KEY, item_id TEXT NOT NULL, from_project_id TEXT NOT NULL,
                    to_project_id TEXT NOT NULL, note TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL,
                    UNIQUE (item_id, to_project_id));
                CREATE TABLE searches (id TEXT PRIMARY KEY, project_id TEXT NOT NULL, query TEXT NOT NULL,
                    result_count INTEGER NOT NULL, created_at TEXT NOT NULL);
                INSERT INTO projects VALUES ('prj_old','Legacy','old project','2026-01-01T00:00:00+00:00');
                INSERT INTO items VALUES ('itm_old','prj_old','decision','Old choice','We chose SQLite for local storage.','db','2026-01-01T00:00:00+00:00','2026-01-01T00:00:00+00:00');
                """
            )
            con.commit()
            con.close()
            store = Store(path, embedder=HashEmbedder())
            item = store.get_item("itm_old")
            self.assertEqual(item["status"], "confirmed_decision")
            self.assertEqual(item["project"], "Legacy")
            self.assertEqual(item["source_url"], "")
            self.assertEqual(item["confidence"], 1.0)
            hits = store.search("Legacy", "SQLite local storage")
            self.assertEqual(hits[0]["id"], "itm_old")
            project = store.get_project("Legacy")
            self.assertTrue(project["auto_capture"])
            self.assertEqual(project["keywords"], [])
            settings = store.get_settings()
            self.assertFalse(settings["capture_paused"])
            con = sqlite3.connect(path)
            cols = {row[1] for row in con.execute("PRAGMA table_info(items)")}
            tables = {row[0] for row in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            con.close()
            self.assertTrue({"status", "source_event_id", "source_url", "source_app", "confidence", "superseded_by", "occurred_at"} <= cols)
            self.assertTrue({"capture_events", "event_embeddings", "item_sources", "item_relations", "classification_feedback", "settings"} <= tables)
            # Reopening an already-migrated db is a no-op.
            again = Store(path, embedder=HashEmbedder())
            self.assertEqual(again.get_item("itm_old")["status"], "confirmed_decision")

    def test_project_status_and_context_pack_sections(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp) / "t.db", embedder=HashEmbedder())
            store.create_project("Apollo", "backend", keywords="postgres, connection pool, database, backend")
            store.create_project("Orion", "frontend", keywords="react, frontend, css")
            pipeline.ingest(
                store,
                {
                    "source": "chatgpt",
                    "source_kind": "ai_conversation",
                    "url": "https://chatgpt.com/c/x",
                    "title": "Postgres connection pool",
                    "metadata": {
                        "turns": [
                            {"role": "user", "text": "We decided to cap the Postgres connection pool at 20 connections. Open question: should we add PgBouncer too?"},
                            {"role": "assistant", "text": "Maybe you could use PgBouncer as an alternative to reduce connection pressure."},
                        ]
                    },
                },
            )
            status = store.project_status("Apollo")
            self.assertEqual(status["project"]["name"], "Apollo")
            self.assertIn("items_active", status["counts"])
            self.assertTrue(status["decisions"], status["counts"])
            self.assertTrue(status["open_questions"] or status["possible_ideas"] or status["ai_suggestions"])
            self.assertIn("keywords_suggestion", status)
            pack = store.context_pack("Apollo")
            self.assertIn("Current memory", pack)
            self.assertIn("Open questions and ideas", pack)
            self.assertIn("AI suggestions (unverified)", pack)
            # Orion has nothing; its pack stays empty and never shows Apollo memory.
            orion_pack = store.context_pack("Orion")
            self.assertIn("Nothing stored", orion_pack)
            self.assertNotIn("Postgres", orion_pack)


if __name__ == "__main__":
    unittest.main()
