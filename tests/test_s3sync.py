"""S3 snapshot sync tests against the local in-process S3 stub.

boto3 talks to the stub over HTTP, so the real client code path (put_object,
get_object, head_object, manifest) is exercised. This proves the sync logic,
not AWS itself - a live bucket still needs the user's account; see
docs/AWS_DEPLOYMENT.md.
"""

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "demo"))

from contextbridge import pipeline, s3sync  # noqa: E402
from contextbridge.embeddings import HashEmbedder  # noqa: E402
from contextbridge.events import EventRepository  # noqa: E402
from contextbridge.store import Store  # noqa: E402
from s3_stub import OBJECTS as _OBJECTS, make_server  # noqa: E402


def _object_bytes(suffix: str) -> bytes:
    for key, body in _OBJECTS.items():
        if key.endswith(suffix):
            return body
    raise AssertionError(f"no stub object ending with {suffix!r}; have {sorted(_OBJECTS)}")


class S3SyncTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.server = make_server(0)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        os.environ.setdefault("AWS_ACCESS_KEY_ID", "test")
        os.environ.setdefault("AWS_SECRET_ACCESS_KEY", "test")
        os.environ["CONTEXTBRIDGE_S3_ENDPOINT"] = f"http://127.0.0.1:{cls.port}"
        os.environ["CONTEXTBRIDGE_S3_REGION"] = "us-east-1"
        os.environ["CONTEXTBRIDGE_EMBEDDER"] = "hash"

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()

    def setUp(self) -> None:
        _OBJECTS.clear()
        self.tmp = tempfile.TemporaryDirectory()
        os.environ["CONTEXTBRIDGE_S3_BUCKET"] = "cb-test"
        os.environ["CONTEXTBRIDGE_S3_PREFIX"] = "demo"

    def tearDown(self) -> None:
        os.environ.pop("CONTEXTBRIDGE_S3_BUCKET", None)
        self.tmp.cleanup()

    def db(self, name: str) -> str:
        return str(Path(self.tmp.name) / name)

    def store(self, name: str) -> Store:
        return Store(self.db(name), embedder=HashEmbedder())

    # ------------------------------------------------------------------ tests

    def test_sync_is_off_without_a_bucket(self) -> None:
        os.environ.pop("CONTEXTBRIDGE_S3_BUCKET", None)
        self.assertIsNone(s3sync.SyncConfig.from_env())
        with self.assertRaises(RuntimeError):
            s3sync.push(self.db("a.db"))
        with self.assertRaises(RuntimeError):
            s3sync.pull(self.db("a.db"))
        out = s3sync.status()
        self.assertFalse(out["enabled"])
        self.assertIn("CONTEXTBRIDGE_S3_BUCKET", out["hint"])

    def test_full_round_trip_including_new_tables_and_privacy(self) -> None:
        a_db = self.db("a.db")
        a = Store(a_db, embedder=HashEmbedder())
        apollo = a.create_project(
            "ContextBridge", "project memory", keywords="sqlite, projects, memory, isolation",
            allowed_sources="web, ai_chat",
        )
        thesis = a.create_project("Thesis", "report")
        a.set_api_token("super-secret-token-value-123")
        secret_hash = sqlite3.connect(a_db).execute(
            "SELECT value FROM settings WHERE key = 'api_token_hash'"
        ).fetchone()[0]
        a.update_settings({"capture_paused": False, "excluded_domains": ["bank.example.com"]})

        decision = pipeline.save_manual(
            a, "ContextBridge", "Pool size capped",
            "We decided the SQLite connection pool is capped at 8 for project memory.",
            kind="decision", status="confirmed_decision",
        )
        replacement = pipeline.save_manual(
            a, "ContextBridge", "Use Postgres instead",
            "We decided the SQLite connection pool is replaced by Postgres for project memory.",
            kind="decision", status="confirmed_decision",
        )
        self.assertEqual(a.get_item(decision["id"])["superseded_by"], replacement["id"])
        inbox = pipeline.ingest(
            a,
            {
                "source": "chrome-extension", "source_kind": "web_page",
                "url": "https://unrelated.example.org/knitting", "title": "Knitting patterns",
                "content": "Rows of stitches and yarn colours for winter scarves. " * 10,
            },
        )
        self.assertEqual(inbox["status"], "needs_review")
        pipeline.classify_event(a, inbox["event"]["id"], "ContextBridge", note="memory notes")
        a.share_item(replacement["id"], "Thesis", note="relevant to scaling")

        # Local-only history that must never be uploaded in a snapshot.
        a.search("ContextBridge", "secret-search-query-pool")
        con = sqlite3.connect(a_db)
        self.assertGreater(con.execute("SELECT COUNT(*) FROM searches").fetchone()[0], 0)
        self.assertGreater(con.execute("SELECT COUNT(*) FROM embeddings").fetchone()[0], 0)
        con.close()

        pushed = s3sync.push(a_db)
        self.assertEqual(pushed["action"], "push")
        expected_counts = {
            "projects": 2,
            "capture_events": 3,
            "classification_feedback": 1,
        }
        for key, value in expected_counts.items():
            self.assertEqual(pushed["counts"][key], value, key)
        self.assertGreaterEqual(pushed["counts"]["items"], 3)
        self.assertGreaterEqual(pushed["counts"]["item_sources"], 3)
        self.assertGreaterEqual(pushed["counts"]["item_relations"], 1)
        self.assertEqual(pushed["counts"]["shares"], 1)

        remote_bytes = _object_bytes("/demo/contextbridge.db")
        self.assertTrue(remote_bytes.startswith(b"SQLite format 3\x00"))
        self.assertNotIn(secret_hash.encode(), remote_bytes)
        self.assertNotIn(b"super-secret-token-value-123", remote_bytes)
        self.assertNotIn(b"secret-search-query-pool", remote_bytes)

        remote_copy = Path(self.tmp.name) / "remote-copy.db"
        remote_copy.write_bytes(remote_bytes)
        con = sqlite3.connect(str(remote_copy))
        try:
            self.assertEqual(con.execute("SELECT COUNT(*) FROM searches").fetchone()[0], 0)
            self.assertEqual(con.execute("SELECT COUNT(*) FROM embeddings").fetchone()[0], 0)
            self.assertEqual(con.execute("SELECT COUNT(*) FROM event_embeddings").fetchone()[0], 0)
            self.assertEqual(
                con.execute("SELECT COUNT(*) FROM settings WHERE key = 'api_token_hash'").fetchone()[0],
                0,
            )
            self.assertEqual(con.execute("SELECT COUNT(*) FROM capture_events").fetchone()[0], 3)
        finally:
            con.close()

        # Second machine: fresh database, nothing but the schema.
        b_db = self.db("b.db")
        pulled = s3sync.pull(b_db)
        self.assertEqual(pulled["projects_added"], 2)
        self.assertEqual(pulled["events_added"], 3)
        self.assertEqual(pulled["shares_added"], 1)
        self.assertGreaterEqual(pulled["items_added"], 3)
        self.assertEqual(pulled["item_sources_added"], pushed["counts"]["item_sources"])
        self.assertEqual(pulled["relations_added"], pushed["counts"]["item_relations"])
        self.assertEqual(pulled["feedback_added"], 1)
        self.assertTrue(pulled["reindex_needed"])
        self.assertEqual(pulled["local_after"]["capture_events"], 3)

        b = Store(b_db, embedder=HashEmbedder())
        # The API token never travels; preferences without a token do.
        self.assertFalse(b.has_api_token())
        self.assertEqual(b.get_settings()["excluded_domains"], ["bank.example.com"])
        b_apollo = b.require_project("ContextBridge")
        self.assertEqual(b_apollo["keywords"], ["sqlite", "projects", "memory", "isolation"])
        self.assertEqual(b_apollo["allowed_sources"], ["web", "ai_chat"])
        self.assertEqual(b_apollo["id"], apollo["id"])
        self.assertEqual(b.require_project("Thesis")["id"], thesis["id"])

        b.ensure_index()
        hits = b.search("ContextBridge", "SQLite connection pool replaced Postgres project memory")
        self.assertTrue(hits)
        self.assertIn("Postgres", hits[0]["body"])
        self.assertEqual(b.get_item(decision["id"])["status"], "confirmed_decision")
        shared_titles = {i["title"] for i in b.project_items("Thesis")}
        self.assertIn("Use Postgres instead", shared_titles)
        self.assertEqual(b.get_item(decision["id"])["superseded_by"], replacement["id"])

        events = EventRepository(b).list(limit=50)
        self.assertEqual(len(events), 3)
        self.assertTrue(all(e["project_id"] == apollo["id"] for e in events))
        self.assertTrue(any(e["corrected"] for e in events if e["status"] == "processed"))
        sources = b.list_item_sources(decision["id"])
        self.assertTrue(sources and sources[0]["event_id"])
        self.assertEqual(len(b.list_relations("ContextBridge")), pushed["counts"]["item_relations"])
        self.assertTrue(b.list_relations("ContextBridge")[0]["from_title"])

        # A second pull is a no-op, not a duplicate.
        again = s3sync.pull(b_db)
        for key in (
            "projects_added", "events_added", "events_mapped", "items_added",
            "items_updated", "shares_added", "item_sources_added", "relations_added",
            "feedback_added", "settings_added",
        ):
            self.assertEqual(again[key], 0, key)
        self.assertFalse(again["reindex_needed"])

    def test_merge_keeps_newer_copy_and_local_only_rows(self) -> None:
        a_db = self.db("a.db")
        a = Store(a_db, embedder=HashEmbedder())
        a.create_project("ContextBridge")
        original = a.save_item("ContextBridge", "Decision", "version one")
        s3sync.push(a_db)

        b_db = self.db("b.db")
        s3sync.pull(b_db)
        b = Store(b_db, embedder=HashEmbedder())
        b.ensure_index()
        row = b.search("ContextBridge", "version one")[0]
        con = b._con()
        try:
            con.execute(
                "UPDATE items SET body = ?, updated_at = ? WHERE id = ?",
                ("version two edited on machine b", "2099-01-01T00:00:00+00:00", row["id"]),
            )
            con.commit()
        finally:
            con.close()
        b_local = b.save_item("ContextBridge", "B only note", "created on machine b")
        b.ensure_index()
        a.save_item("ContextBridge", "A only note", "created on machine a")
        s3sync.push(b_db)  # machine b publishes its edit and its local note

        merged = s3sync.pull(a_db)  # machine a pulls b's changes
        self.assertEqual(merged["items_updated"], 1)
        self.assertEqual(merged["items_added"], 1)
        self.assertEqual(merged["projects_added"], 0)
        self.assertTrue(merged["reindex_needed"])

        a2 = Store(a_db, embedder=HashEmbedder())
        a2.ensure_index()
        titles = {i["title"]: i["body"] for i in a2.project_items("ContextBridge")}
        self.assertEqual(titles["Decision"], "version two edited on machine b")
        self.assertIn("A only note", titles)
        self.assertIn("B only note", titles)
        self.assertEqual(a2.get_item(original["id"])["body"], "version two edited on machine b")
        self.assertTrue(a2.get_item(b_local["id"]))
        hits = a2.search("ContextBridge", "version two edited machine b")
        self.assertEqual(hits[0]["title"], "Decision")

    def test_status_reports_the_remote_manifest(self) -> None:
        a_db = self.db("a.db")
        a = Store(a_db, embedder=HashEmbedder())
        a.create_project("ContextBridge")
        a.save_item("ContextBridge", "Note", "hello")
        s3sync.push(a_db)
        out = s3sync.status()
        self.assertTrue(out["enabled"])
        self.assertEqual(out["bucket"], "cb-test")
        self.assertEqual(out["prefix"], "demo")
        self.assertEqual(out["manifest"]["counts"]["items"], 1)
        self.assertEqual(out["manifest"]["counts"]["capture_events"], 0)
        self.assertIn("settings.api_token_hash", out["manifest"]["excludes"])
        self.assertEqual(out["remote"]["bytes"], len(_object_bytes("/demo/contextbridge.db")))
        self.assertNotIn("remote_error", out)

    def test_cli_sync_push_pull_reindexes(self) -> None:
        a_db = self.db("cli-a.db")
        a = Store(a_db, embedder=HashEmbedder())
        a.create_project("ContextBridge", "sync demo", keywords="sync, snapshot, s3, sqlite")
        pipeline.save_manual(
            a, "ContextBridge", "S3 snapshot decision",
            "We decided to store sync snapshots in S3 with token hashes removed.",
            kind="decision",
        )
        env = {
            **os.environ,
            "CONTEXTBRIDGE_EMBEDDER": "hash",
            "CONTEXTBRIDGE_S3_BUCKET": "cb-test",
            "CONTEXTBRIDGE_S3_PREFIX": "demo",
            "CONTEXTBRIDGE_S3_ENDPOINT": f"http://127.0.0.1:{self.port}",
            "CONTEXTBRIDGE_S3_REGION": "us-east-1",
            "AWS_ACCESS_KEY_ID": "test",
            "AWS_SECRET_ACCESS_KEY": "test",
            "PYTHONUTF8": "1",
            "PYTHONIOENCODING": "utf-8",
        }
        env.pop("CONTEXTBRIDGE_DB", None)

        def run(db: str, *args: str) -> dict:
            proc = subprocess.run(
                [sys.executable, "-m", "contextbridge.cli", "--db", db, *args],
                cwd=str(ROOT), env=env, capture_output=True, text=True, encoding="utf-8", timeout=120,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            return json.loads(proc.stdout)

        pushed = run(a_db, "sync", "push")
        self.assertEqual(pushed["counts"]["items"], 1)
        status = run(a_db, "sync", "status")
        self.assertTrue(status["enabled"])
        self.assertEqual(status["manifest"]["counts"]["items"], 1)

        b_db = self.db("cli-b.db")
        pulled = run(b_db, "sync", "pull")
        self.assertEqual(pulled["items_added"], 1)
        self.assertEqual(pulled["events_added"], 1)
        self.assertEqual(pulled["reindexed"], 1)
        b = Store(b_db, embedder=HashEmbedder())
        hits = b.search("ContextBridge", "S3 snapshot decision token hashes removed")
        self.assertTrue(hits)
        self.assertEqual(hits[0]["title"], "S3 snapshot decision")
        # Pull on an empty local database should not crash; CLI handles it.
        self.assertEqual(hits[0]["status"], "confirmed_decision")


if __name__ == "__main__":
    unittest.main()
