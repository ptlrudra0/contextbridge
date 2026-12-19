"""MCP server: exposes ContextBridge to any MCP client over stdio.

Run it directly (``python -m contextbridge.server``) or through the CLI
(``contextbridge mcp``). Clients such as Claude Desktop and Cursor start this
process themselves; see ``demo/claude_desktop_config.json``.
"""

from __future__ import annotations

import os

try:  # mcp 2.x
    from mcp.server.mcpserver import MCPServer as _Server
except ImportError:  # mcp 1.x
    from mcp.server.fastmcp import FastMCP as _Server

from . import __version__
from .cloud import make_store

_INSTRUCTIONS = """ContextBridge is a project-aware memory layer.

Every saved context item belongs to exactly one project. Searches run inside a
project and only see that project's items plus items another project has
explicitly shared in. When you start work on a project, call list_projects,
then get_context_pack for the project you are working in. Save decisions,
constraints and findings with save_context as they happen. Use share_context
only when the user asks for an item to be visible in another project."""


def build_server(db_path: str | None = None) -> _Server:
    store = make_store(db_path or os.environ.get("CONTEXTBRIDGE_DB"))
    try:  # mcp 2.x advertises a version in serverInfo; 1.x has no such field
        mcp = _Server("ContextBridge", instructions=_INSTRUCTIONS, version=__version__)
    except TypeError:
        mcp = _Server("ContextBridge", instructions=_INSTRUCTIONS)

    @mcp.tool()
    def list_projects() -> list[dict]:
        """List every project with how many items it holds and its share counts."""
        return store.list_projects()

    @mcp.tool()
    def create_project(name: str, description: str = "") -> dict:
        """Create a project. Memory is partitioned per project, so create one per piece of work."""
        return store.create_project(name, description)

    @mcp.tool()
    def save_context(
        project: str,
        title: str,
        body: str,
        kind: str = "note",
        tags: str = "",
    ) -> dict:
        """Save one context item into a project.

        Args:
            project: project name or id
            title: short label, e.g. "Chose SQLite over Postgres"
            body: the full context - the decision, the reason, the constraint
            kind: decision | constraint | finding | note
            tags: comma-separated tags
        """
        return store.save_item(project, title, body, kind=kind, tags=tags)

    @mcp.tool()
    def search_context(project: str, query: str, limit: int = 5) -> list[dict]:
        """Semantic search inside one project. Never returns another project's items unless shared in."""
        return store.search(project, query, limit=limit)

    @mcp.tool()
    def get_context_pack(project: str, topic: str = "", limit: int = 8) -> str:
        """Return a markdown context pack for a session: the project's most relevant items.

        Call this when a session starts, with topic set to what the session is about.
        """
        return store.context_pack(project, topic or None, limit=limit)

    @mcp.tool()
    def share_context(item_id: str, to_project: str, note: str = "") -> dict:
        """Explicitly share one item into another project. Only do this when the user asks."""
        return store.share_item(item_id, to_project, note)

    @mcp.tool()
    def unshare_context(item_id: str, to_project: str) -> dict:
        """Revoke an explicit share. The original item remains in its source project."""
        return store.unshare_item(item_id, to_project)

    @mcp.tool()
    def list_shares(project: str = "") -> list[dict]:
        """List explicit shares, optionally filtered to one project."""
        return store.list_shares(project or None)

    return mcp


def main() -> None:
    build_server().run("stdio")


if __name__ == "__main__":
    main()
