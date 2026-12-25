"""End-to-end test: start the MCP server over stdio and drive it with the official client.

Run with:  python -m unittest tests.test_mcp -v
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

TOOL_NAMES = {
    "list_projects",
    "create_project",
    "update_project",
    "save_context",
    "search_context",
    "get_context_pack",
    "get_project_status",
    "list_relations",
    "share_context",
    "unshare_context",
    "list_shares",
    "ingest_activity",
    "list_inbox",
    "classify_activity",
    "delete_context",
}
PROMPT_NAMES = {"start_project_session", "capture_decision"}
STATIC_RESOURCES = {"contextbridge://guide", "contextbridge://projects", "contextbridge://inbox"}
RESOURCE_TEMPLATES = {
    "contextbridge://projects/{project}/memory",
    "contextbridge://projects/{project}/timeline",
}


def unwrap(result):
    structured = getattr(result, "structuredContent", None)
    if structured:
        return structured["result"] if set(structured) == {"result"} else structured
    items = []
    for block in result.content:
        text = getattr(block, "text", None)
        if text is None:
            continue
        try:
            items.append(json.loads(text))
        except json.JSONDecodeError:
            items.append(text)
    if len(items) == 1:
        return items[0]
    return items


def as_list(value) -> list:
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


class TestMcpEndToEnd(unittest.TestCase):
    def test_isolation_and_share_through_the_protocol(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "e2e.db"
            env = {
                **os.environ,
                "CONTEXTBRIDGE_DB": str(db),
                "CONTEXTBRIDGE_EMBEDDER": "hash",
                "PYTHONPATH": str(ROOT),
            }
            params = StdioServerParameters(
                command=sys.executable,
                args=["-m", "contextbridge.server"],
                env=env,
                cwd=str(ROOT),
            )

            async def run() -> None:
                async with stdio_client(params) as (read, write):
                    async with ClientSession(read, write) as session:
                        init = await session.initialize()
                        info = getattr(init, "server_info", None) or getattr(init, "serverInfo", None)
                        self.assertEqual(info.name, "ContextBridge")

                        tools = {t.name for t in (await session.list_tools()).tools}
                        self.assertEqual(tools, TOOL_NAMES)

                        for name in ("Apollo", "Orion"):
                            await session.call_tool("create_project", {"name": name})

                        item = unwrap(
                            await session.call_tool(
                                "save_context",
                                {
                                    "project": "Apollo",
                                    "title": "Postgres pool capped at 20 connections",
                                    "body": "RDS allows 100 connections and four pods run, so each pod opens twenty.",
                                    "kind": "decision",
                                },
                            )
                        )

                        apollo_hits = as_list(
                            unwrap(
                                await session.call_tool(
                                    "search_context",
                                    {"project": "Apollo", "query": "database connections pool"},
                                )
                            )
                        )
                        self.assertEqual(apollo_hits[0]["id"], item["id"])

                        orion_hits = as_list(
                            unwrap(
                                await session.call_tool(
                                    "search_context",
                                    {"project": "Orion", "query": "database connections pool"},
                                )
                            )
                        )
                        self.assertEqual(orion_hits, [])

                        await session.call_tool(
                            "share_context", {"item_id": item["id"], "to_project": "Orion"}
                        )
                        orion_after = as_list(
                            unwrap(
                                await session.call_tool(
                                    "search_context",
                                    {"project": "Orion", "query": "database connections pool"},
                                )
                            )
                        )
                        self.assertEqual(len(orion_after), 1)
                        self.assertTrue(orion_after[0]["shared"])
                        self.assertEqual(orion_after[0]["shared_from"], "Apollo")

                        pack = unwrap(
                            await session.call_tool(
                                "get_context_pack", {"project": "Orion", "topic": "connections"}
                            )
                        )
                        self.assertIn("shared from Apollo", str(pack))

                        # unshare removes the explicit visibility again.
                        await session.call_tool("unshare_context", {"item_id": item["id"]})
                        orion_gone = as_list(
                            unwrap(
                                await session.call_tool(
                                    "search_context",
                                    {"project": "Orion", "query": "database connections pool"},
                                )
                            )
                        )
                        self.assertEqual(orion_gone, [])

            asyncio.run(run())


def _resource_text(result) -> str:
    contents = getattr(result, "contents", None) or []
    return "\n".join(getattr(c, "text", "") or "" for c in contents)


def _prompt_text(result) -> str:
    parts = []
    for message in getattr(result, "messages", None) or []:
        content = getattr(message, "content", None)
        parts.append(getattr(content, "text", None) or str(content or ""))
    return "\n".join(parts)


class TestMcpIntelligenceSurface(unittest.TestCase):
    def test_tools_resources_and_prompts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "e2e-intel.db"
            env = {
                **os.environ,
                "CONTEXTBRIDGE_DB": str(db),
                "CONTEXTBRIDGE_EMBEDDER": "hash",
                "PYTHONPATH": str(ROOT),
            }
            params = StdioServerParameters(
                command=sys.executable,
                args=["-m", "contextbridge.server"],
                env=env,
                cwd=str(ROOT),
            )

            async def run() -> None:
                async with stdio_client(params) as (read, write):
                    async with ClientSession(read, write) as session:
                        await session.initialize()

                        listed_tools = {t.name for t in (await session.list_tools()).tools}
                        self.assertEqual(listed_tools, TOOL_NAMES)

                        projects = await session.list_resources()
                        self.assertTrue(STATIC_RESOURCES.issubset({str(r.uri) for r in projects.resources}))
                        templates = await session.list_resource_templates()
                        template_list = getattr(templates, "resource_templates", None) or getattr(templates, "resourceTemplates", [])
                        self.assertTrue(
                            RESOURCE_TEMPLATES.issubset(
                                {getattr(t, "uri_template", None) or getattr(t, "uriTemplate", "") for t in template_list}
                            )
                        )
                        prompts = await session.list_prompts()
                        self.assertTrue(PROMPT_NAMES.issubset({p.name for p in prompts.prompts}))

                        apollo = unwrap(
                            await session.call_tool(
                                "create_project",
                                {
                                    "name": "Apollo",
                                    "description": "backend API with SQLite storage",
                                    "keywords": "sqlite, backend, api, storage",
                                },
                            )
                        )
                        self.assertEqual(apollo["keywords"], ["sqlite", "backend", "api", "storage"])
                        await session.call_tool("create_project", {"name": "Orion", "description": "frontend"})

                        updated = unwrap(
                            await session.call_tool(
                                "update_project",
                                {"project": "Orion", "description": "frontend React app", "keywords": "react, css, frontend, state"},
                            )
                        )
                        self.assertEqual(updated["description"], "frontend React app")
                        self.assertIn("react", updated["keywords"])

                        decision = unwrap(
                            await session.call_tool(
                                "save_context",
                                {
                                    "project": "Apollo",
                                    "title": "Use SQLite for local storage",
                                    "body": "We decided to use SQLite so the backend API stays local-first.",
                                    "kind": "decision",
                                },
                            )
                        )
                        self.assertEqual(decision["status"], "confirmed_decision")
                        self.assertEqual(decision["project"], "Apollo")

                        suggestion = unwrap(
                            await session.call_tool(
                                "save_context",
                                {
                                    "project": "Apollo",
                                    "title": "Cache responses in Redis",
                                    "body": "Consider adding Redis caching in front of the API.",
                                    "kind": "idea",
                                    "status": "ai_suggestion",
                                },
                            )
                        )
                        self.assertEqual(suggestion["status"], "ai_suggestion")

                        # Explicit save of a conflicting decision produces a relation.
                        unwrap(
                            await session.call_tool(
                                "save_context",
                                {
                                    "project": "Apollo",
                                    "title": "Use Postgres for storage",
                                    "body": "We decided to use Postgres for storage instead of SQLite.",
                                    "kind": "decision",
                                },
                            )
                        )
                        rels = as_list(
                            unwrap(await session.call_tool("list_relations", {"project": "Apollo"}))
                        )
                        self.assertTrue(rels)
                        self.assertTrue(
                            any(r["relation"] in ("contradicts", "supersedes", "related") for r in rels)
                        )
                        only_from_decision = as_list(
                            unwrap(await session.call_tool("list_relations", {"item_id": decision["id"]}))
                        )
                        self.assertTrue(all(r["from_item_id"] == decision["id"] or r["to_item_id"] == decision["id"] for r in only_from_decision))

                        status = unwrap(await session.call_tool("get_project_status", {"project": "Apollo"}))
                        self.assertEqual(status["project"]["name"], "Apollo")
                        self.assertGreaterEqual(status["counts"]["items_active"], 2)
                        self.assertIn("decisions", status)

                        # Raw captured chat that matches Apollo gets processed.
                        matched = unwrap(
                            await session.call_tool(
                                "ingest_activity",
                                {
                                    "payload": {
                                        "source": "chatgpt",
                                        "source_kind": "ai_conversation",
                                        "url": "https://chatgpt.com/c/mcp-1",
                                        "title": "SQLite backend API storage plan",
                                        "metadata": {
                                            "turns": [
                                                {"role": "user", "text": "We decided to keep the backend API on SQLite for storage."},
                                                {"role": "assistant", "text": "Good. Use SQLite indexes on the backend API storage tables."},
                                            ]
                                        },
                                        "occurred_at": "2026-12-20T10:00:00Z",
                                    }
                                },
                            )
                        )
                        self.assertTrue(matched["accepted"])
                        self.assertEqual(matched["status"], "processed")
                        self.assertEqual(matched["event"]["project_id"], apollo["id"])

                        # Unmatched capture goes to the review inbox.
                        unmatched = unwrap(
                            await session.call_tool(
                                "ingest_activity",
                                {
                                    "payload": {
                                        "source": "chrome-extension",
                                        "source_kind": "web_page",
                                        "url": "https://unrelated.example.org/knitting",
                                        "title": "Knitting patterns",
                                        "content": "Rows of stitches and yarn colours for winter scarves. " * 10,
                                    }
                                },
                            )
                        )
                        self.assertEqual(unmatched["status"], "needs_review")
                        self.assertIsNone(unmatched["event"]["project_id"])

                        inbox = as_list(unwrap(await session.call_tool("list_inbox", {"limit": 10})))
                        self.assertEqual([e["id"] for e in inbox], [unmatched["event"]["id"]])
                        self.assertIn("suggested_project", inbox[0])
                        self.assertIn("classification_scores", inbox[0])

                        filed = unwrap(
                            await session.call_tool(
                                "classify_activity",
                                {"event_id": unmatched["event"]["id"], "project": "Apollo", "note": "knitting demo"},
                            )
                        )
                        self.assertEqual(filed["status"], "processed")
                        self.assertTrue(filed["learned"])
                        self.assertIsNotNone(filed["feedback_id"])
                        self.assertEqual(len(filed["items"]), 1)
                        self.assertEqual(as_list(unwrap(await session.call_tool("list_inbox", {}))), [])

                        # Share, verify, unshare.
                        await session.call_tool("share_context", {"item_id": decision["id"], "to_project": "Orion"})
                        orion_hits = as_list(
                            unwrap(
                                await session.call_tool(
                                    "search_context", {"project": "Orion", "query": "SQLite local storage"}
                                )
                            )
                        )
                        self.assertTrue(any(h["id"] == decision["id"] for h in orion_hits))
                        unshared = unwrap(
                            await session.call_tool(
                                "unshare_context", {"item_id": decision["id"], "to_project": "Orion"}
                            )
                        )
                        self.assertGreaterEqual(unshared["removed"], 1)
                        self.assertEqual(unwrap(await session.call_tool("list_shares", {})), [])

                        # Resources.
                        guide = _resource_text(await session.read_resource("contextbridge://guide"))
                        self.assertIn("confirmed_decision", guide)
                        proj_text = _resource_text(await session.read_resource("contextbridge://projects"))
                        self.assertEqual({p["name"] for p in json.loads(proj_text)}, {"Apollo", "Orion"})
                        memory = _resource_text(
                            await session.read_resource(f"contextbridge://projects/{apollo['id']}/memory")
                        )
                        self.assertIn("Use SQLite for local storage", memory)
                        self.assertIn("AI suggestions", memory)
                        timeline = _resource_text(
                            await session.read_resource("contextbridge://projects/{project}/timeline".replace("{project}", apollo["id"]))
                        )
                        self.assertIn("recent captures", timeline)
                        inbox_text = _resource_text(await session.read_resource("contextbridge://inbox"))
                        self.assertEqual(json.loads(inbox_text), [])

                        # Prompts.
                        start = await session.get_prompt(
                            "start_project_session", {"project": "Apollo", "topic": "storage"}
                        )
                        start_text = _prompt_text(start)
                        self.assertIn("Use SQLite for local storage", start_text)
                        self.assertIn("storage", start_text.lower())

                        cap = await session.get_prompt(
                            "capture_decision",
                            {"project": "Apollo", "decision": "Use WAL mode for SQLite", "reason": "Better concurrency"},
                        )
                        cap_text = _prompt_text(cap)
                        self.assertIn("save_context", cap_text)
                        self.assertIn("Use WAL mode for SQLite", cap_text)

                        # Delete curated item and raw event (data rights).
                        deleted_item = unwrap(
                            await session.call_tool("delete_context", {"item_id": suggestion["id"]})
                        )
                        self.assertTrue(deleted_item["item_deleted"])
                        self.assertEqual(
                            as_list(
                                unwrap(
                                    await session.call_tool(
                                        "search_context", {"project": "Apollo", "query": "Redis caching"}
                                    )
                                )
                            ),
                            [],
                        )
                        deleted_event = unwrap(
                            await session.call_tool(
                                "delete_context", {"event_id": unmatched["event"]["id"], "delete_items": True}
                            )
                        )
                        self.assertTrue(deleted_event["event_deleted"])
                        self.assertGreaterEqual(deleted_event["items_deleted"], 1)
                        # Deleting the only seeded event leaves the explicit decisions intact.
                        remaining = as_list(
                            unwrap(
                                await session.call_tool(
                                    "search_context", {"project": "Apollo", "query": "SQLite local storage"}
                                )
                            )
                        )
                        self.assertTrue(any(h["id"] == decision["id"] for h in remaining))

            asyncio.run(run())


if __name__ == "__main__":
    unittest.main()
