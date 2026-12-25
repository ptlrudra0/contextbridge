"""Tests for the command line (subprocess-level, per fresh temp database).

Run with:  python -m unittest tests.test_cli -v
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class CliTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db = str(Path(self.tmp.name) / "cli.db")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def run_cli(self, *args: str, stdin: str | None = None, env_extra: dict | None = None) -> subprocess.CompletedProcess:
        env = os.environ.copy()
        env["CONTEXTBRIDGE_EMBEDDER"] = "hash"
        env["PYTHONUTF8"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        env.pop("CONTEXTBRIDGE_API_TOKEN", None)
        env.pop("CONTEXTBRIDGE_DB", None)
        if env_extra:
            env.update(env_extra)
        return subprocess.run(
            [sys.executable, "-m", "contextbridge.cli", "--db", self.db, *args],
            cwd=str(ROOT),
            input=stdin,
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=env,
            timeout=120,
        )

    def ok(self, *args: str, stdin: str | None = None, env_extra: dict | None = None) -> str:
        proc = self.run_cli(*args, stdin=stdin, env_extra=env_extra)
        if proc.returncode != 0:
            self.fail(f"CLI failed ({proc.returncode}): {' '.join(args)}\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")
        return proc.stdout

    def ok_json(self, *args: str, stdin: str | None = None, env_extra: dict | None = None):
        return json.loads(self.ok(*args, stdin=stdin, env_extra=env_extra))

    # ------------------------------------------------------------ legacy flow

    def test_projects_save_search_pack_share_unshare_inspect(self) -> None:
        self.assertIn("no projects yet", self.ok("projects"))
        apollo = self.ok_json(
            "new-project", "Apollo", "-d", "backend API", "--keywords", "sqlite, schema, api, apollo"
        )
        self.assertEqual(apollo["name"], "Apollo")
        self.assertEqual(apollo["keywords"], ["sqlite", "schema", "api", "apollo"])
        orion = self.ok_json("new-project", "Orion", "-d", "frontend web app")
        self.assertEqual(orion["description"], "frontend web app")

        listing = self.ok("projects")
        self.assertIn("Apollo", listing)
        self.assertIn("Orion", listing)
        self.assertIn("keywords:", listing)

        saved = self.ok_json(
            "save", "--project", "Apollo", "--title", "Use SQLite for local storage",
            "--kind", "decision",
            "--body", "We decided to use SQLite so the app stays local-first and offline.",
            "--tags", "storage, decision", "--url", "https://example.com/adr/1",
        )
        self.assertEqual(saved["project"], "Apollo")
        self.assertEqual(saved["kind"], "decision")
        self.assertEqual(saved["status"], "confirmed_decision")
        self.assertIn("sqlite", saved["body"].lower())

        # stdin body
        streamed = self.ok_json(
            "save", "--project", "Apollo", "--title", "Schema notes", "--body", "-",
            stdin="The schema stores projects and items in separate tables for isolation.",
        )
        self.assertIn("isolation", streamed["body"].lower())

        found = self.ok("search", "sqlite local storage", "--project", "Apollo")
        self.assertIn("Use SQLite for local storage", found)
        self.assertNotIn("Schema notes", found)
        empty = self.ok("search", "sqlite", "--project", "Orion")
        self.assertIn("no matches", empty)

        pack = self.ok("pack", "--project", "Apollo", "--topic", "storage")
        self.assertIn("Apollo", pack)
        self.assertIn("SQLite", pack)

        share = self.ok_json("share", "--item", saved["id"], "--to", "Orion", "--note", "cross-project API contract")
        self.assertEqual(share["to_project"], "Orion")
        shares = self.ok("shares", "--project", "Orion")
        self.assertIn("Apollo -> Orion", shares)
        self.assertIn("Use SQLite for local storage", shares)
        # Now visible in Orion search via explicit share, still labelled.
        shared_search = self.ok("search", "sqlite", "--project", "Orion")
        self.assertIn("shared from Apollo", shared_search)

        unshared = self.ok_json("unshare", saved["id"])
        self.assertGreaterEqual(unshared["removed"], 1)
        self.assertIn("no shares yet", self.ok("shares", "--project", "Orion"))
        self.assertIn("no matches", self.ok("search", "sqlite", "--project", "Orion"))

        inspect = self.ok("inspect")
        self.assertIn("Apollo", inspect)
        self.assertIn("Use SQLite for local storage", inspect)

    def test_project_policy_and_keywords(self) -> None:
        self.ok("new-project", "Apollo", "-d", "backend")
        self.ok("new-project", "Orion", "-d", "frontend")
        self.ok("save", "--project", "Apollo", "--title", "Connection pool", "--body", "Postgres connection pool size fixed at twenty for FastAPI backend.")

        self.assertEqual(self.ok("keywords", "Apollo").strip(), "(no keywords)")
        self.ok("keywords", "Apollo", "--add", "postgres, fastapi")
        self.ok("keywords", "Apollo", "--add", "backend, pool")
        suggestion = self.ok("keywords", "Apollo", "--suggest")
        self.assertIn("suggested keywords", suggestion)
        removed = self.ok_json("keywords", "Apollo", "--remove", "pool")
        self.assertNotIn("pool", removed["keywords"])
        replaced = self.ok_json("keywords", "Apollo", "--set", "postgres, fastapi, backend, database")
        self.assertEqual(replaced["keywords"], ["postgres", "fastapi", "backend", "database"])

        updated = self.ok_json(
            "project-policy", "Apollo", "--rename", "Apollo API", "--description", "renamed backend",
            "--auto-capture", "off", "--sources", "youtube, ai_chat",
        )
        self.assertEqual(updated["name"], "Apollo API")
        self.assertEqual(updated["description"], "renamed backend")
        self.assertFalse(updated["auto_capture"])
        self.assertEqual(updated["allowed_sources"], ["youtube", "ai_chat"])

        cleared = self.ok_json("project-policy", "Apollo API", "--auto-capture", "on", "--sources", "all")
        self.assertTrue(cleared["auto_capture"])
        self.assertEqual(cleared["allowed_sources"], [])

        bad = self.run_cli("project-policy", "Apollo API", "--auto-capture", "maybe")
        self.assertEqual(bad.returncode, 2)
        self.assertIn("error:", bad.stderr)

    # ---------------------------------------------------------------- events

    def test_ingest_inbox_classify_and_events(self) -> None:
        self.ok("new-project", "Apollo", "-d", "backend", "--keywords", "postgres, database, fastapi, backend")
        page = {
            "source": "chrome-extension",
            "source_kind": "web_page",
            "url": "https://unrelated.example.org/knitting",
            "title": "Knitting patterns",
            "content": "Rows of stitches and yarn colours. " * 10,
        }
        ingested = self.ok_json("ingest", stdin=json.dumps(page))
        self.assertEqual(ingested["accepted"], 1)
        result = ingested["results"][0]
        self.assertEqual(result["status"], "needs_review")
        event_id = result["event_id"]

        # Duplicate ingest is reported, not stored twice.
        again = self.ok_json("ingest", stdin=json.dumps(page))
        self.assertEqual(again["duplicates"], 1)
        self.assertTrue(again["results"][0]["duplicate"])
        self.assertEqual(again["results"][0]["event_id"], event_id)

        inbox_json = self.ok_json("inbox", "--json")
        self.assertIn(event_id, [e["id"] for e in inbox_json])
        inbox_text = self.ok("inbox")
        self.assertIn("needs_review", inbox_text)
        self.assertIn("Knitting patterns", inbox_text)

        events_text = self.ok("events", "--status", "needs_review")
        self.assertIn(event_id, events_text)
        events_json = self.ok_json("events", "--status", "all", "--json")
        self.assertTrue(any(e["id"] == event_id for e in events_json))

        # Classify without target or --dismiss errors out.
        bad = self.run_cli("classify", event_id)
        self.assertEqual(bad.returncode, 2)
        self.assertIn("error:", bad.stderr)

        filed = self.ok_json("classify", event_id, "--project", "Apollo", "--note", "about the backend")
        self.assertEqual(filed["event"]["status"], "processed")
        self.assertTrue(filed["event"]["project_id"])
        self.assertEqual(len(filed["items"]), 1)
        self.assertIsNotNone(filed["feedback"])
        self.assertEqual(self.ok_json("inbox", "--json"), [])

        # A second unrelated page can be dismissed straight to filtered history.
        page2 = dict(page, url="https://unrelated.example.org/crochet", title="Crochet basics", content="Hooks and yarn loops. " * 12)
        r2 = self.ok_json("ingest", "--no-process", stdin=json.dumps(page2))["results"][0]
        self.assertEqual(r2["status"], "pending")
        self.assertTrue(r2["event_id"])
        # --no-process stores a pending event; process it with `process`.
        processed = self.ok_json("process")
        self.assertEqual(processed["processed"], 1)
        self.assertEqual(processed["results"][0]["status"], "needs_review")
        e2 = processed["results"][0]["event_id"]
        dismissed = self.ok_json("classify", e2, "--dismiss")
        self.assertTrue(dismissed["dismissed"])
        self.assertEqual(dismissed["event"]["status"], "filtered")
        self.assertEqual(self.ok_json("inbox", "--json"), [])

        # Raw history remains.
        all_events = self.ok_json("events", "--status", "all", "--json")
        self.assertTrue(any(e["id"] == e2 and e["status"] == "filtered" for e in all_events))

        # Reprocess an event (re-curates it).
        reprocessed = self.ok_json("reprocess", event_id)
        self.assertEqual(reprocessed["event"]["id"], event_id)
        self.assertTrue(reprocessed["items"])

        # Delete raw event but keep curated items, then delete an item.
        item_id = reprocessed["items"][0]["id"]
        deleted_event = self.ok_json("delete-event", event_id, "--keep-items")
        self.assertTrue(deleted_event["deleted"])
        self.assertEqual(deleted_event["items_deleted"], 0)
        items_after = self.ok_json("export", "--project", "Apollo", "--no-events")["items"]
        self.assertTrue(any(it["id"] == item_id for it in items_after))
        deleted_item = self.ok_json("delete-item", item_id)
        self.assertTrue(deleted_item["deleted"])

    # -------------------------------------------------------------- settings

    def test_settings_privacy_and_token_commands(self) -> None:
        settings = self.ok_json("settings")
        self.assertFalse(settings["capture_paused"])
        self.assertTrue(settings["sources"]["web"])
        self.assertEqual(settings["excluded_domains"], [])
        self.assertTrue(settings["redact_secrets"])

        paused = self.ok_json("settings", "--pause")
        self.assertTrue(paused["capture_paused"])
        resumed = self.ok_json("settings", "--resume", "--source", "youtube=off", "--source", "web=off",
                               "--excluded", "bank.example.com, reddit.com", "--redact", "off")
        self.assertFalse(resumed["capture_paused"])
        self.assertFalse(resumed["sources"]["youtube"])
        self.assertFalse(resumed["sources"]["web"])
        self.assertTrue(resumed["sources"]["ai_chat"])
        self.assertEqual(resumed["excluded_domains"], ["bank.example.com", "reddit.com"])
        self.assertFalse(resumed["redact_secrets"])

        self.assertIn("capture paused: True", self.ok("pause"))
        self.assertTrue(self.ok_json("settings")["capture_paused"])
        self.assertIn("capture paused: False", self.ok("resume"))

        sources = self.ok_json("source", "youtube", "on")
        self.assertTrue(sources["youtube"])
        self.assertFalse(sources["web"])

        excluded = self.ok_json("exclude", "https://www.Bank.Example.com/path")
        self.assertIn("bank.example.com", excluded["excluded_domains"])
        self.assertEqual(excluded["excluded_domains"].count("bank.example.com"), 1)
        excluded2 = self.ok_json("exclude", "bank.example.com", "--remove")
        self.assertNotIn("bank.example.com", excluded2["excluded_domains"])
        self.assertIn("reddit.com", excluded2["excluded_domains"])

        bad = self.run_cli("source", "nope", "on")
        self.assertEqual(bad.returncode, 2)
        self.assertIn("error:", bad.stderr)

        # Paused automatic capture rejects ingest, manual save still works.
        self.ok("pause")
        rejected = self.ok_json("ingest", stdin=json.dumps({"source": "chrome-extension", "source_kind": "web_page", "url": "https://example.com/a", "title": "A", "content": "Some long page text about nothing in particular. " * 8}))
        self.assertEqual(rejected["rejected"], 1)
        self.assertFalse(rejected["results"][0]["accepted"])
        self.assertIn("paused", rejected["results"][0]["reason"])
        self.ok("new-project", "Apollo", "-d", "backend")
        manual = self.ok_json("save", "--project", "Apollo", "--title", "Decision while paused", "--body", "We chose to keep working manually while automatic capture is paused.")
        self.assertEqual(manual["title"], "Decision while paused")

        token_before = self.ok_json("token")
        self.assertFalse(token_before["has_token"])
        self.assertEqual(token_before["token_source"], "none")
        rotated = self.ok_json("token", "--rotate")
        self.assertTrue(rotated["token"])
        self.assertEqual(rotated["token_source"], "stored")
        after = self.ok_json("token")
        self.assertTrue(after["has_token"])
        self.assertEqual(after["token_source"], "stored")
        self.assertEqual(self.ok_json("token", "--set", "my-own-token-123456"), {"ok": True, "token_source": "stored"})
        cleared = self.ok_json("token", "--clear")
        self.assertTrue(cleared["cleared_stored_token"])
        self.assertFalse(self.ok_json("token")["has_token"])
        # Environment token takes precedence for reporting.
        env_token = self.ok_json("token", env_extra={"CONTEXTBRIDGE_API_TOKEN": "env-token-abc"})
        self.assertEqual(env_token["token_source"], "env")
        bad = self.run_cli("token", "--rotate", "--clear")
        self.assertEqual(bad.returncode, 2)

        reset = self.ok_json("settings", "--reset")
        self.assertFalse(reset["capture_paused"])
        self.assertTrue(reset["sources"]["web"])
        self.assertEqual(reset["excluded_domains"], [])

    # ---------------------------------------------------------------- imports

    def test_import_chatgpt_and_claude(self) -> None:
        self.ok("new-project", "Apollo", "-d", "backend database API", "--keywords", "postgres, database, fastapi, backend, connection pool")
        chatgpt = [
            {
                "title": "Postgres connection pool",
                "create_time": 1766000000,
                "mapping": {
                    "root": {"id": "root", "message": None, "parent": None, "children": ["m1"]},
                    "m1": {
                        "id": "m1",
                        "parent": "root",
                        "children": ["m2"],
                        "message": {"id": "m1", "author": {"role": "user"}, "create_time": 1766000001,
                                    "content": {"content_type": "text", "parts": ["We need to size the Postgres connection pool for the FastAPI backend."]}},
                    },
                    "m2": {
                        "id": "m2",
                        "parent": "m1",
                        "children": [],
                        "message": {"id": "m2", "author": {"role": "assistant"}, "create_time": 1766000002,
                                    "content": {"content_type": "text", "parts": ["For the backend, keep the Postgres pool at 20 connections and tune the database timeout."]}},
                    },
                },
            }
        ]
        file1 = Path(self.tmp.name) / "chatgpt.json"
        file1.write_text(json.dumps(chatgpt), encoding="utf-8")
        imported = self.ok_json("import-chatgpt", str(file1))
        self.assertEqual(imported["imported"], 1)
        self.assertEqual(imported["total"], 1)
        self.assertGreaterEqual(imported["processed"] + imported["inbox"], 1)
        self.assertNotIn("events", imported)
        verbose = self.ok_json("import-chatgpt", str(file1), "--verbose")
        self.assertEqual(verbose["events"][0]["duplicate"], True)
        self.assertEqual(verbose["imported"], 1)

        claude = [
            {
                "uuid": "conv-1",
                "name": "FastAPI backend design",
                "created_at": "2026-12-01T10:00:00Z",
                "updated_at": "2026-12-01T10:05:00Z",
                "chat_messages": [
                    {"uuid": "u1", "sender": "human", "created_at": "2026-12-01T10:00:00Z",
                     "text": "How should the FastAPI backend handle database migrations?",
                     "content": [{"type": "text", "text": "How should the FastAPI backend handle database migrations?"}]},
                    {"uuid": "a1", "sender": "assistant", "created_at": "2026-12-01T10:01:00Z",
                     "text": "Use Alembic migrations against the Postgres database in the backend CI pipeline.",
                     "content": [{"type": "text", "text": "Use Alembic migrations against the Postgres database in the backend CI pipeline."}]},
                ],
            }
        ]
        file2 = Path(self.tmp.name) / "claude.json"
        file2.write_text(json.dumps(claude), encoding="utf-8")
        imported2 = self.ok_json("import-claude", str(file2), "--no-process")
        self.assertEqual(imported2["imported"], 1)
        self.assertEqual(imported2["inbox"], 0)
        self.assertEqual(imported2["processed"], 0)
        self.assertEqual(self.ok_json("process")["processed"], 1)

        file3 = Path(self.tmp.name) / "bad.json"
        file3.write_text(json.dumps({"conversations": []}), encoding="utf-8")
        empty = self.ok_json("import-chatgpt", str(file3))
        self.assertEqual(empty["total"], 0)

    # --------------------------------------------------- relations/export/status

    def test_relations_export_and_status(self) -> None:
        self.ok("new-project", "Apollo", "-d", "backend", "--keywords", "sqlite, api, schema, apollo")
        a = self.ok_json("save", "--project", "Apollo", "--title", "Use SQLite", "--kind", "decision", "--body", "We decided to use SQLite for local storage.")
        b = self.ok_json("save", "--project", "Apollo", "--title", "Add an index", "--kind", "implementation", "--body", "Added a SQLite index on the items table for faster lookups.")
        rel = self.ok_json("relate", a["id"], b["id"], "--relation", "related", "--confidence", "0.9", "--note", "storage work")
        self.assertEqual(rel["relation"], "related")
        rels = self.ok("relations", "--project", "Apollo")
        self.assertIn("Use SQLite", rels)
        self.assertIn("--related-->", rels)
        rels_filtered = self.ok_json("relations", "--item", a["id"], "--relation", "related", "--json")
        self.assertEqual(len(rels_filtered), 1)

        bad = self.run_cli("relate", a["id"], a["id"], "--relation", "related")
        self.assertEqual(bad.returncode, 2)

        export = self.ok_json("export", "--project", "Apollo")
        self.assertEqual(export["scope"]["project"], "Apollo")
        self.assertEqual(len(export["items"]), 2)
        self.assertIn("events", export)
        out_path = Path(self.tmp.name) / "export.json"
        self.assertIn("exported 2 items", self.ok("export", "--project", "Apollo", "--output", str(out_path)))
        loaded = json.loads(out_path.read_text(encoding="utf-8"))
        self.assertEqual(len(loaded["items"]), 2)
        bare = self.ok_json("export", "--project", "Apollo", "--no-events")
        self.assertEqual(bare["events"], [])

        status_text = self.ok("status")
        self.assertIn("database", status_text)
        self.assertIn("Apollo", status_text)
        self.assertIn("Use SQLite", status_text)
        status_json = self.ok_json("status", "--json")
        self.assertEqual(status_json["stats"]["projects"], 1)
        self.assertEqual(status_json["projects"][0]["project"]["name"], "Apollo")

    # ------------------------------------------------------------------ errors

    def test_errors_exit_nonzero_with_clear_message(self) -> None:
        for args in (
            ("search", "x", "--project", "Missing"),
            ("save", "--project", "Missing", "--title", "T", "--body", "B"),
            ("delete-project", "Missing"),
            ("delete-item", "itm_missing"),
            ("share", "--item", "itm_missing", "--to", "Missing"),
        ):
            proc = self.run_cli(*args)
            self.assertEqual(proc.returncode, 2, f"expected exit 2 for {args}, got {proc.returncode}: {proc.stderr}")
            self.assertIn("error:", proc.stderr)
            self.assertEqual(proc.stdout.strip(), "")

        no_target = self.run_cli("save", "--project", "Missing", "--title", "T")
        self.assertEqual(no_target.returncode, 2)

    def test_delete_project_removes_its_memory(self) -> None:
        p = self.ok_json("new-project", "Temp", "-d", "temporary")
        self.ok_json("save", "--project", "Temp", "--title", "Note", "--body", "Some temporary note.")
        deleted = self.ok_json("delete-project", "Temp")
        self.assertTrue(deleted["deleted"])
        self.assertEqual(self.ok_json("status", "--json")["stats"]["projects"], 0)
        self.assertEqual(p["name"], "Temp")


if __name__ == "__main__":
    unittest.main()
