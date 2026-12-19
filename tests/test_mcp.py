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
    "save_context",
    "search_context",
    "get_context_pack",
    "share_context",
    "list_shares",
    "unshare_context",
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

            asyncio.run(run())


if __name__ == "__main__":
    unittest.main()
