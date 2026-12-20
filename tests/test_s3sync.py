"""S3 sync tests.

boto3 talks to a small S3-compatible stub running in this process, so the real
client code path (put_object, get_object, head_object, manifest) is exercised
over HTTP. That proves the sync logic; it does not prove AWS itself - see the
README for what a real-bucket run still needs.
"""

from __future__ import annotations

import os
import tempfile
import threading
import unittest
from pathlib import Path

from contextbridge import s3sync
from contextbridge.store import Store

import sys

_DEMO = Path(__file__).resolve().parents[1] / "demo"
sys.path.insert(0, str(_DEMO))

from s3_stub import OBJECTS as _OBJECTS, make_server  # noqa: E402  (the demo stub)


class S3SyncTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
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
    def tearDownClass(cls):
        cls.server.shutdown()

    def setUp(self):
        _OBJECTS.clear()
        self.tmp = tempfile.mkdtemp(prefix="cb-s3-test-")
        os.environ["CONTEXTBRIDGE_S3_BUCKET"] = "cb-test"
        os.environ["CONTEXTBRIDGE_S3_PREFIX"] = "demo"

    def tearDown(self):
        os.environ.pop("CONTEXTBRIDGE_S3_BUCKET", None)

    # ------------------------------------------------------------------ tests

    def test_sync_is_off_without_a_bucket(self):
        os.environ.pop("CONTEXTBRIDGE_S3_BUCKET", None)
        self.assertIsNone(s3sync.SyncConfig.from_env())
        with self.assertRaises(RuntimeError):
            s3sync.push(str(Path(self.tmp) / "a.db"))
        self.assertFalse(s3sync.status()["enabled"])

    def test_push_then_pull_round_trip(self):
        # machine one: two projects, an item in each, one explicit share
        a_db = str(Path(self.tmp) / "a.db")
        a = Store(a_db)
        a.create_project("ContextBridge")
        a.create_project("Thesis")
        item = a.save_item("ContextBridge", "Pool size", "the pool is capped at 8 connections")
        other = a.save_item("Thesis", "Citations", "use IEEE style for the report")
        a.share_item(item["id"], "Thesis", note="relevant to the scaling section")

        pushed = s3sync.push(a_db)
        self.assertEqual(pushed["counts"], {"projects": 2, "items": 2, "shares": 1})
        self.assertEqual(_OBJECTS[f"/cb-test/demo/contextbridge.db"][:16], b"SQLite format 3\x00")

        # machine two: a fresh directory, nothing but the schema
        b_db = str(Path(self.tmp) / "b.db")
        pulled = s3sync.pull(b_db)
        self.assertEqual(pulled["projects_added"], 2)
        self.assertEqual(pulled["items_added"], 2)
        self.assertEqual(pulled["shares_added"], 1)
        self.assertEqual(pulled["local_after"], {"projects": 2, "items": 2, "shares": 1})

        b = Store(b_db)
        hits = b.search("ContextBridge", "pool capped connections")
        self.assertTrue(hits, "the pulled item should be searchable on the second machine")
        self.assertIn("pool is capped", hits[0]["body"])

        # the share survived and still points at the right project
        shared = b.project_items("Thesis")
        titles = {i["title"] for i in shared}
        self.assertIn("Pool size", titles)
        self.assertIn("Citations", titles)

        # a second pull is a no-op, not a duplicate
        again = s3sync.pull(b_db)
        self.assertEqual(
            (again["projects_added"], again["items_added"], again["shares_added"]), (0, 0, 0)
        )

    def test_merge_keeps_the_newer_copy_and_deletes_nothing(self):
        a_db = str(Path(self.tmp) / "a.db")
        a = Store(a_db)
        a.create_project("ContextBridge")
        a.save_item("ContextBridge", "Decision", "version one")
        s3sync.push(a_db)

        b_db = str(Path(self.tmp) / "b.db")
        s3sync.pull(b_db)
        b = Store(b_db)
        # machine two edits the same row, machine one adds a different one
        row = b.search("ContextBridge", "version one")[0]
        con = b._con()
        con.execute(
            "UPDATE items SET body = ?, updated_at = ? WHERE id = ?",
            ("version two", "2099-01-01T00:00:00+00:00", row["id"]),
        )
        con.commit()
        con.close()
        a.save_item("ContextBridge", "Later note", "added on machine one")
        s3sync.push(b_db)  # machine two publishes its edit

        merged = s3sync.pull(a_db)  # machine one pulls machine two's newer edit
        self.assertEqual(merged["items_updated"], 1)
        # the note that only exists locally is untouched and nothing is added
        self.assertEqual(merged["items_added"], 0)

        store = Store(a_db)
        titles = {i["title"]: i["body"] for i in store.project_items("ContextBridge")}
        self.assertEqual(titles["Decision"], "version two")
        self.assertIn("Later note", titles)

    def test_status_reports_the_remote_manifest(self):
        a_db = str(Path(self.tmp) / "a.db")
        a = Store(a_db)
        a.create_project("ContextBridge")
        a.save_item("ContextBridge", "Note", "hello")
        s3sync.push(a_db)
        out = s3sync.status()
        self.assertTrue(out["enabled"])
        self.assertEqual(out["manifest"]["counts"]["items"], 1)
        self.assertEqual(out["remote"]["bytes"], len(_OBJECTS["/cb-test/demo/contextbridge.db"]))


if __name__ == "__main__":
    unittest.main()
