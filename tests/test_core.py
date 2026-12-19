"""Core tests: isolation, sharing, context packs, indexing.

Run with:  python -m unittest discover -s tests -v
Uses the hash embedder so the tests need no model download.
"""

from __future__ import annotations

import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from contextbridge.embeddings import HashEmbedder  # noqa: E402
from contextbridge.store import Store  # noqa: E402


class StoreTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Path(self.tmp.name) / "test.db"
        self.store = Store(self.db, embedder=HashEmbedder())

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def seed(self) -> None:
        self.store.create_project("Apollo", "backend")
        self.store.create_project("Orion", "frontend")
        self.apollo_item = self.store.save_item(
            "Apollo",
            "Postgres pool capped at 20 connections",
            "RDS allows 100 connections and four pods run, so each pod opens twenty.",
            kind="decision",
        )
        self.orion_item = self.store.save_item(
            "Orion",
            "Client state in Zustand",
            "Two developers, tight bundle budget, Redux boilerplate not worth it.",
            kind="decision",
        )


class TestProjects(StoreTestCase):
    def test_create_and_list(self) -> None:
        project = self.store.create_project("Apollo", "backend")
        self.assertEqual(project["name"], "Apollo")
        listed = self.store.list_projects()
        self.assertEqual(len(listed), 1)
        self.assertEqual(listed[0]["item_count"], 0)

    def test_duplicate_name_rejected_case_insensitively(self) -> None:
        self.store.create_project("Apollo")
        with self.assertRaises(ValueError):
            self.store.create_project("apollo")

    def test_unknown_project_raises(self) -> None:
        with self.assertRaises(ValueError):
            self.store.save_item("Nope", "title", "body")


class TestIsolation(StoreTestCase):
    def test_search_never_crosses_projects(self) -> None:
        self.seed()
        hits = self.store.search("Orion", "database connections pool", limit=10)
        titles = [h["title"] for h in hits]
        self.assertNotIn(self.apollo_item["title"], titles)
        self.assertTrue(all(h["project"] == "Orion" for h in hits))

    def test_search_finds_own_item(self) -> None:
        self.seed()
        hits = self.store.search("Apollo", "database connections pool", limit=10)
        self.assertEqual(hits[0]["title"], self.apollo_item["title"])
        self.assertFalse(hits[0]["shared"])

    def test_empty_project_returns_nothing(self) -> None:
        self.seed()
        self.store.create_project("Empty")
        self.assertEqual(self.store.search("Empty", "database connections"), [])

    def test_context_pack_is_scoped(self) -> None:
        self.seed()
        pack = self.store.context_pack("Apollo")
        self.assertIn("Postgres pool", pack)
        self.assertNotIn("Zustand", pack)


class TestSharing(StoreTestCase):
    def test_share_makes_item_visible_and_marked(self) -> None:
        self.seed()
        self.store.share_item(self.apollo_item["id"], "Orion", note="settings screen")
        hits = self.store.search("Orion", "database connections pool", limit=10)
        shared = [h for h in hits if h["id"] == self.apollo_item["id"]]
        self.assertEqual(len(shared), 1)
        self.assertTrue(shared[0]["shared"])
        self.assertEqual(shared[0]["shared_from"], "Apollo")

    def test_share_does_not_leak_back(self) -> None:
        self.seed()
        self.store.share_item(self.apollo_item["id"], "Orion")
        hits = self.store.search("Apollo", "Zustand client state", limit=10)
        self.assertNotIn(self.orion_item["id"], [h["id"] for h in hits])

    def test_share_to_own_project_rejected(self) -> None:
        self.seed()
        with self.assertRaises(ValueError):
            self.store.share_item(self.apollo_item["id"], "Apollo")

    def test_shares_are_idempotent(self) -> None:
        self.seed()
        self.store.share_item(self.apollo_item["id"], "Orion", note="first")
        self.store.share_item(self.apollo_item["id"], "Orion", note="second")
        shares = self.store.list_shares("Orion")
        self.assertEqual(len(shares), 1)
        self.assertEqual(shares[0]["note"], "second")

    def test_unshare_revokes_visibility_but_keeps_source_item(self) -> None:
        self.seed()
        self.store.share_item(self.apollo_item["id"], "Orion")
        result = self.store.unshare_item(self.apollo_item["id"], "Orion")
        self.assertTrue(result["revoked"])
        orion_hits = self.store.search("Orion", "database connections pool")
        self.assertNotIn(self.apollo_item["id"], [hit["id"] for hit in orion_hits])
        apollo_hits = self.store.search("Apollo", "database connections pool")
        self.assertIn(self.apollo_item["id"], [hit["id"] for hit in apollo_hits])
        self.assertEqual(self.store.list_shares(), [])

    def test_unshare_missing_share_is_rejected(self) -> None:
        self.seed()
        with self.assertRaises(ValueError):
            self.store.unshare_item(self.apollo_item["id"], "Orion")


class TestIndexing(StoreTestCase):
    def test_reindex_when_model_changes(self) -> None:
        self.seed()
        con = sqlite3.connect(self.db)
        con.execute("UPDATE embeddings SET model = 'old-model'")
        con.commit()
        con.close()
        self.assertEqual(self.store.ensure_index(), 2)

    def test_vectors_are_normalised(self) -> None:
        self.seed()
        con = sqlite3.connect(self.db)
        rows = con.execute("SELECT dim, norm FROM embeddings").fetchall()
        con.close()
        self.assertTrue(all(dim == 256 for dim, _ in rows))
        self.assertTrue(all(abs(norm - 1.0) < 1e-6 for _, norm in rows))



class TestAutomaticCaptureDeduplication(unittest.TestCase):
    def test_identical_activity_is_saved_once(self):
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp) / "capture.db", embedder=HashEmbedder())
            project = store.create_project("Capture test")
            first = store.save_activity(project["id"], "Page: Example", "Useful page text", "web-auto:example.com", "automatic")
            second = store.save_activity(project["id"], "Page: Example", "Useful page text", "web-auto:example.com", "automatic")
            self.assertFalse(first["duplicate"])
            self.assertTrue(second["duplicate"])
            self.assertEqual(len(store.project_items(project["id"])), 1)

    def test_different_text_is_not_deduplicated(self):
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp) / "capture.db", embedder=HashEmbedder())
            project = store.create_project("Capture test")
            first = store.save_activity(project["id"], "Page: One", "First body", "web-auto:example.com", "automatic")
            second = store.save_activity(project["id"], "Page: Two", "Second body", "web-auto:example.com", "automatic")
            self.assertFalse(first["duplicate"])
            self.assertFalse(second["duplicate"])
            self.assertEqual(len(store.project_items(project["id"])), 2)


if __name__ == "__main__":
    unittest.main()
