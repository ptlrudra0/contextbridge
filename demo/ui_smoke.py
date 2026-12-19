"""Drive the dashboard like a person would: create, capture, search.

    python demo/ui_smoke.py

Starts the dashboard on a free port against a throwaway database, clicks through
the four screens, and fails loudly if a step does not land.
"""

from __future__ import annotations

import socket
import sys
import tempfile
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from playwright.sync_api import sync_playwright  # noqa: E402

from contextbridge.dashboard import serve  # noqa: E402
from contextbridge.store import Store  # noqa: E402


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def main() -> int:
    tmp = tempfile.TemporaryDirectory()
    db = Path(tmp.name) / "ui.db"
    store = Store(db)
    port = free_port()
    threading.Thread(target=serve, args=(store,), kwargs={"port": port}, daemon=True).start()
    time.sleep(1.0)
    base = f"http://127.0.0.1:{port}"

    errors: list[str] = []
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1280, "height": 900})
        page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: errors.append(str(e)))

        page.goto(f"{base}/#/projects")
        page.fill('input[name="name"]', "Apollo")
        page.fill('input[name="description"]', "Backend API")
        page.click('button[type="submit"]')
        page.wait_for_timeout(600)
        assert "Apollo" in page.inner_text("body"), "project did not appear in the list"
        print("PASS create project from the dashboard")

        page.goto(f"{base}/#/capture")
        page.wait_for_timeout(400)
        page.select_option('select[name="kind"]', "decision")
        page.fill('input[name="title"]', "Pool capped at 20 connections")
        page.fill('textarea[name="body"]', "RDS allows 100 connections across four pods.")
        page.fill('input[name="tags"]', "storage")
        page.click('button[type="submit"]')
        page.wait_for_timeout(700)
        assert "Saved to Apollo" in page.inner_text("#toast"), "save toast missing"
        print("PASS capture an item")

        page.goto(f"{base}/#/projects")
        page.wait_for_timeout(400)
        page.click("text=Apollo")
        page.wait_for_timeout(600)
        assert "Pool capped at 20 connections" in page.inner_text("body"), "item not listed"
        print("PASS item appears inside its project")

        page.fill("#q", "how many database connections")
        page.click("#go")
        page.wait_for_timeout(700)
        body = page.inner_text("#items")
        assert "Pool capped at 20 connections" in body, "search did not return the item"
        print("PASS search finds the item")

        page.goto(f"{base}/#/shared")
        page.wait_for_timeout(400)
        assert "Nothing shared" in page.inner_text("body")
        print("PASS shared screen starts empty")

        assert not errors, f"console errors: {errors}"
        print("PASS no console errors")
        browser.close()

    tmp.cleanup()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
