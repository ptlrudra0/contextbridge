"""Seed a demo database so the dashboard and screenshots have realistic content.

    python demo/seed_dashboard.py --db /tmp/contextbridge-dashboard.db
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from contextbridge.store import Store  # noqa: E402

PROJECTS = [
    (
        "Apollo",
        "Backend API for the team planning app",
        [
            (
                "decision",
                "Postgres pool capped at 20 connections per pod",
                "Each API pod opens at most 20 connections: the RDS db.t4g.small instance allows 100 "
                "and we run four pods, so 80 leaves headroom for migrations and admin sessions.",
                "storage, aws",
            ),
            (
                "constraint",
                "Access tokens expire after 15 minutes",
                "Short-lived access tokens with a 30-day refresh token, because the security review "
                "flagged long-lived sessions on shared lab machines.",
                "auth",
            ),
            (
                "decision",
                "Migrations run as a one-off ECS task, not on app boot",
                "Booting migrations on every replica raced and locked the schema. A single ECS task "
                "runs before the service rollout, so the schema moves once.",
                "deploy",
            ),
            (
                "finding",
                "p95 latency fell 180 ms once the feed query stopped N+1",
                "The feed fetched authors per row. One join and a 20-item page dropped p95 from "
                "410 ms to 230 ms on the same instance size.",
                "performance",
            ),
            (
                "note",
                "Nightly SQLite backup goes to S3",
                "A cron on the box pushes the dashboard database to a private bucket with a 14-day "
                "lifecycle rule. No cost worth mentioning at this size.",
                "aws, backup",
            ),
        ],
    ),
    (
        "Orion",
        "Web client for the same product",
        [
            (
                "decision",
                "Client state in Zustand, not Redux",
                "The team is two people and the bundle budget is tight; Zustand covers the three "
                "stores we need without the Redux boilerplate.",
                "frontend",
            ),
            (
                "constraint",
                "Bundle budget is 180 KB gzipped for the first screen",
                "Campus wifi is slow during lab hours. Anything that pushes the first screen past "
                "180 KB gets lazy loaded or cut.",
                "frontend, performance",
            ),
            (
                "finding",
                "People want capture one keystroke away",
                "Five testers all tried Cmd-K before finding the button, so the capture box moved "
                "behind a global shortcut.",
                "ux",
            ),
        ],
    ),
    (
        "Showcase",
        "Pitch and demo prep for AWS SBG, 29 December",
        [
            (
                "note",
                "Track: Generative AI and Agentic AI",
                "The project is an MCP server that AI clients call, so it belongs in track 1 rather "
                "than open innovation.",
                "pitch",
            ),
            (
                "decision",
                "The live demo runs offline",
                "Everything is local: SQLite, a local embedding model, in-process cosine similarity. "
                "No AWS spend and no venue wifi dependency on the day.",
                "pitch, demo",
            ),
        ],
    ),
]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", default="/tmp/contextbridge-dashboard.db")
    args = parser.parse_args()

    store = Store(args.db)
    for name, description, items in PROJECTS:
        store.create_project(name, description)
        for kind, title, body, tags in items:
            store.save_item(name, title, body, kind=kind, tags=tags)

    apollo = store.require_project("Apollo")
    apollo_items = {i["title"]: i for i in store.project_items("Apollo")}
    store.share_item(
        apollo_items["Postgres pool capped at 20 connections per pod"]["id"],
        "Orion",
        note="Orion's settings screen shows the pool limit to admins",
    )
    store.share_item(
        apollo_items["Nightly SQLite backup goes to S3"]["id"],
        "Showcase",
        note="Answer ready for the AWS question",
    )

    store.search("Apollo", "how many database connections can we open", limit=5)
    store.search("Orion", "bundle size limit", limit=5)
    store.search("Showcase", "does the demo need AWS", limit=5)

    print(f"seeded {args.db}")
    for p in store.list_projects():
        print(f"  {p['name']}: {p['item_count']} items, {p['shared_in']} shared in")


if __name__ == "__main__":
    main()
