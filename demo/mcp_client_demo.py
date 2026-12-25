"""A scripted MCP client run against ContextBridge, using the official MCP SDK client.

This is the proof transcript: two projects, distinct decisions saved in each,
a query that stays inside its project, then an explicit share and the same
query picking the shared item up.

    python demo/mcp_client_demo.py --db /tmp/contextbridge-demo.db --log demo/transcript.txt
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = Path(__file__).resolve().parents[1]


class Transcript:
    def __init__(self, path: str | None):
        self.lines: list[str] = []
        self.path = Path(path) if path else None

    def say(self, text: str = "") -> None:
        print(text)
        self.lines.append(text)

    def flush(self) -> None:
        if self.path:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text("\n".join(self.lines) + "\n", encoding="utf-8")


def payload(result) -> object:
    """MCP tool results come back as content blocks; ours carry JSON.

    A tool returning a list produces one text block per item, so collect them all.
    """
    structured = getattr(result, "structuredContent", None)
    if structured:
        if isinstance(structured, dict) and set(structured) == {"result"}:
            return structured["result"]
        return structured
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


def hits(result) -> list:
    """Same, but always a list - a single hit arrives as one block."""
    data = payload(result)
    if data is None:
        return []
    return data if isinstance(data, list) else [data]


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", default="/tmp/contextbridge-demo.db")
    parser.add_argument("--log", default=None)
    args = parser.parse_args()

    db_path = Path(args.db)
    for suffix in ("", "-wal", "-shm"):
        Path(str(db_path) + suffix).unlink(missing_ok=True)

    t = Transcript(args.log)
    env = {**os.environ, "CONTEXTBRIDGE_DB": str(db_path), "PYTHONPATH": str(ROOT)}
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "contextbridge.server"],
        env=env,
        cwd=str(ROOT),
    )

    t.say("ContextBridge demo - MCP client transcript")
    t.say(f"client: official MCP Python SDK | transport: stdio | db: {db_path}")
    t.say("")

    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            init = await session.initialize()
            info = getattr(init, "server_info", None) or getattr(init, "serverInfo", None)
            t.say(f"server: {info.name} v{info.version or '0.1.0'}")
            t.say(f"protocol: {init.protocolVersion if hasattr(init, 'protocolVersion') else init.protocol_version}")
            t.say("")

            tools = await session.list_tools()
            t.say(f"tools exposed ({len(tools.tools)}):")
            for tool in tools.tools:
                t.say(f"  - {tool.name}: {(tool.description or '').splitlines()[0]}")
            t.say("")

            t.say("== 1. two projects, separate memories ==")
            for name, description in [
                ("Apollo", "Backend API for the team planning app"),
                ("Orion", "Web client for the same product"),
            ]:
                project = payload(await session.call_tool("create_project", {"name": name, "description": description}))
                t.say(f"create_project({name}) -> {project['id']}")

            saved = []
            for project, title, body, kind in [
                (
                    "Apollo",
                    "Postgres pool capped at 20 connections per pod",
                    "Each API pod opens at most 20 connections: the RDS db.t4g.small instance allows 100 "
                    "and we run four pods, so 80 leaves headroom for migrations and admin sessions.",
                    "decision",
                ),
                (
                    "Apollo",
                    "Access tokens expire after 15 minutes",
                    "Short-lived access tokens with a 30-day refresh token, because the security review "
                    "flagged long-lived sessions on shared lab machines.",
                    "constraint",
                ),
                (
                    "Orion",
                    "Client state in Zustand, not Redux",
                    "The team is two people and the bundle budget is tight; Zustand covers the three "
                    "stores we need without the Redux boilerplate.",
                    "decision",
                ),
            ]:
                item = payload(
                    await session.call_tool(
                        "save_context",
                        {"project": project, "title": title, "body": body, "kind": kind},
                    )
                )
                saved.append(item)
                t.say(f"save_context({project}, {title!r}) -> {item['id']}")

            t.say("")
            t.say("== 2. search inside Apollo ==")
            q1 = "how many database connections can we open"
            t.say(f'search_context("Apollo", {q1!r})')
            for hit in hits(await session.call_tool("search_context", {"project": "Apollo", "query": q1})):
                t.say(f"  {hit['score']:.3f}  {hit['title']}  [{hit['kind']}]")
            t.say("")

            t.say("== 3. the same question in Orion stays empty (isolation) ==")
            hits_orion = hits(await session.call_tool("search_context", {"project": "Orion", "query": q1}))
            if hits_orion:
                t.say(f"  UNEXPECTED: {len(hits_orion)} hit(s) leaked: {[h['title'] for h in hits_orion]}")
            else:
                t.say("  0 results - Apollo's pool decision is not visible from Orion")
            t.say("")

            t.say("== 4. Orion's own memory still works ==")
            q2 = "how should we manage client state"
            for hit in hits(await session.call_tool("search_context", {"project": "Orion", "query": q2})):
                t.say(f"  {hit['score']:.3f}  {hit['title']}  [{hit['kind']}]")
            t.say("")

            t.say("== 5. explicit share: the pool decision -> Orion ==")
            shared = payload(
                await session.call_tool(
                    "share_context",
                    {
                        "item_id": saved[0]["id"],
                        "to_project": "Orion",
                        "note": "Orion's settings screen shows the pool limit to admins",
                    },
                )
            )
            t.say(f"share_context({saved[0]['id']}, Orion) -> {shared['from_project']} to {shared['to_project']}")
            t.say("")

            t.say("== 6. same query in Orion now returns the shared item, marked ==")
            for hit in hits(await session.call_tool("search_context", {"project": "Orion", "query": q1})):
                mark = f"  [shared from {hit['shared_from']}]" if hit["shared"] else ""
                t.say(f"  {hit['score']:.3f}  {hit['title']}  [{hit['kind']}]{mark}")
            t.say("")

            t.say("== 7. Apollo still does not see Orion's item ==")
            for hit in hits(await session.call_tool("search_context", {"project": "Apollo", "query": "client state management"})):
                t.say(f"  {hit['score']:.3f}  {hit['title']}  [{hit['kind']}]")
            t.say("")

            t.say("== 8. context pack for a fresh session ==")
            pack = payload(await session.call_tool("get_context_pack", {"project": "Orion", "topic": "storage limits"}))
            for line in str(pack).splitlines():
                t.say(f"  {line}")

    t.flush()
    print(f"\ntranscript written to {t.path}" if t.path else "")


if __name__ == "__main__":
    asyncio.run(main())
