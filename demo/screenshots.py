"""Take full-page screenshots of the four dashboard screens at desktop and phone width.

    python demo/screenshots.py --db /tmp/contextbridge-dashboard.db --out /tmp/shots

Starts the dashboard on a free port, captures, then shuts it down.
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


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", default="/tmp/contextbridge-dashboard.db")
    parser.add_argument("--out", default="/tmp/shots")
    args = parser.parse_args()

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    store = Store(args.db)
    con = sqlite3.connect(args.db)
    apollo_id = con.execute("SELECT id FROM projects WHERE name = 'Apollo'").fetchone()[0]
    con.close()

    port = free_port()
    thread = threading.Thread(target=serve, args=(store,), kwargs={"port": port}, daemon=True)
    thread.start()
    time.sleep(1.0)
    base = f"http://127.0.0.1:{port}"

    routes = [
        ("1-projects", "#/projects"),
        ("2-capture", "#/capture"),
        ("3-project", f"#/p/{apollo_id}"),
        ("4-shared", "#/shared"),
    ]

    with sync_playwright() as p:
        browser = p.chromium.launch()
        for label, (width, height) in SIZES.items():
            context = browser.new_context(
                viewport={"width": width, "height": height},
                device_scale_factor=2 if label == "phone" else 1,
            )
            page = context.new_page()
            for name, route in routes:
                page.goto(f"{base}/{route}")
                page.wait_for_timeout(700)
                path = out / f"{name}-{label}.png"
                page.screenshot(path=str(path), full_page=True)
                print(f"{path}  {width}x{height}")
            context.close()
        browser.close()


if __name__ == "__main__":
    main()
