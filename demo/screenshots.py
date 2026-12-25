"""Take screenshots of the dashboard screens at desktop and/or phone width.

    python demo/seed_dashboard.py --db /tmp/contextbridge-dashboard.db
    python demo/screenshots.py --db /tmp/contextbridge-dashboard.db --out docs/screens --sizes desktop

Starts the dashboard on a free port, captures the dashboard screens, then shuts it down.
"""

from __future__ import annotations

import argparse
import socket
import sqlite3
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from playwright.sync_api import sync_playwright  # noqa: E402

from contextbridge.dashboard import serve  # noqa: E402
from contextbridge.store import Store  # noqa: E402

SIZES = {"desktop": (1440, 1000), "phone": (390, 844)}


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def launch_browser(p):
    """Use Playwright's bundled Chromium, or an installed Edge/Chrome as fallback."""
    try:
        return p.chromium.launch()
    except Exception:
        for channel in ("msedge", "chrome"):
            try:
                return p.chromium.launch(channel=channel)
            except Exception:
                continue
        raise


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", default="/tmp/contextbridge-dashboard.db")
    parser.add_argument("--out", default="/tmp/shots")
    parser.add_argument("--sizes", default="both", choices=["desktop", "phone", "both"])
    args = parser.parse_args()

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    store = Store(args.db)
    con = sqlite3.connect(args.db)
    row = con.execute("SELECT id FROM projects WHERE name = 'Apollo'").fetchone()
    con.close()
    if row is None:
        raise SystemExit("No Apollo project found. Seed the database first:\n"
                         f"  python demo/seed_dashboard.py --db {args.db}")
    apollo_id = row[0]

    port = free_port()
    thread = threading.Thread(target=serve, args=(store,), kwargs={"port": port}, daemon=True)
    thread.start()
    time.sleep(1.0)
    base = f"http://127.0.0.1:{port}"

    routes = [
        ("projects", "#/projects"),
        ("project", f"#/p/{apollo_id}"),
        ("capture", "#/capture"),
        ("inbox", "#/inbox"),
        ("activity", "#/activity"),
        ("shared", "#/shared"),
        ("settings", "#/settings"),
    ]
    labels = ["desktop", "phone"] if args.sizes == "both" else [args.sizes]

    with sync_playwright() as p:
        browser = launch_browser(p)
        for label in labels:
            width, height = SIZES[label]
            context = browser.new_context(
                viewport={"width": width, "height": height},
                device_scale_factor=2 if label == "phone" else 1,
            )
            page = context.new_page()
            for name, route in routes:
                page.goto(f"{base}/{route}")
                page.wait_for_timeout(700)
                path = out / f"{name}-{label}.png"
                page.screenshot(path=str(path))
                print(f"{path}  {width}x{height}")
            context.close()
        browser.close()


if __name__ == "__main__":
    main()
