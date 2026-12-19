"""Universal capture companion for Windows: timeline, clipboard and one global hotkey.

Three local layers run in this one process, each switched in ``config.json``:

``timeline``  the app name, window title and time, when you switch apps. No text.
``clipboard`` text you copy, saved with the source app, only when the clipboard
              changes, and skipped for password managers and credential-shaped text.
``hotkey``    the selection in the app you are in, on ``Ctrl+Alt+C``. If there is no
              selection it falls back to the clipboard, and if that is empty it opens
              a small box to type or paste a note.

It writes to the same SQLite file the MCP server, the CLI and the dashboard read, so
anything captured is searchable by the assistant immediately.

What it never does: read keystrokes, take screenshots, poll the clipboard for content
(it reads the clipboard sequence number, which is a counter, not text), read protected
or password fields, or read an app it cannot copy from.

    python -m contextbridge.capture              run the companion
    python -m contextbridge.capture --status     what would run, without running it
    python -m contextbridge.capture --once       one hotkey capture now, with a step log
    python -m contextbridge.capture --note-box   open the note box directly
"""

from __future__ import annotations

import ctypes
import json
import os
import re
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone

from . import config

IS_WINDOWS = os.name == "nt"

CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002
MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
WM_HOTKEY = 0x0312
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000

HOTKEY_ID = 0xCBC1
DEFAULT_HOTKEY = "ctrl+alt+c"

# Apps whose clipboard contents must never be stored. Matched against the process name.
DENY_PROCESSES = (
    "1password", "bitwarden", "keepass", "keepassxc", "lastpass", "dashlane",
    "enpass", "nordpass", "keeper", "roboform", "password", "vault", "authenticator",
)

# Obvious credential shapes. Heuristic, not a guarantee; the honest limit is written down.
SECRET_PATTERNS = (
    re.compile(r"\bsk-[A-Za-z0-9_-]{16,}"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\bghp_[A-Za-z0-9]{20,}"),
    re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}"),
    re.compile(r"\bAIza[0-9A-Za-z_-]{20,}"),
    re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\."),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"(?i)\b(password|passwd|secret|api[_-]?key|token)\s*[:=]\s*\S{6,}"),
    re.compile(r"\b[0-9a-fA-F]{40,}\b"),
)

MAX_TEXT = 12000


# --------------------------------------------------------------------- plumbing
def log(message: str) -> None:
    """Append one line to ~/.contextbridge/capture.log. Never raises."""
    try:
        path = config.log_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with path.open("a", encoding="utf-8") as handle:
            handle.write(f"{stamp} {message}\n")
    except OSError:
        pass


def _user32():
    if not IS_WINDOWS:
        raise RuntimeError("The capture companion runs on Windows only.")
    return ctypes.windll.user32


def _kernel32():
    if not IS_WINDOWS:
        raise RuntimeError("The capture companion runs on Windows only.")
    return ctypes.windll.kernel32


# --------------------------------------------------------------------- clipboard
def clipboard_text() -> str | None:
    """Read clipboard text, or None when it is empty or not text."""
    if not IS_WINDOWS:
        return None
    user32, kernel32 = _user32(), _kernel32()
    user32.GetClipboardData.restype = ctypes.c_void_p
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
    kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
    for _ in range(10):
        if not user32.OpenClipboard(None):
            time.sleep(0.05)
            continue
        try:
            handle = user32.GetClipboardData(CF_UNICODETEXT)
            if not handle:
                return None
            pointer = kernel32.GlobalLock(handle)
            if not pointer:
                return None
            try:
                return ctypes.wstring_at(pointer)
            finally:
                kernel32.GlobalUnlock(handle)
        finally:
            user32.CloseClipboard()
    return None


def clipboard_sequence() -> int:
    """A counter that changes when the clipboard changes. Reading it reads no content."""
    if not IS_WINDOWS:
        return 0
    return int(_user32().GetClipboardSequenceNumber())


# ----------------------------------------------------------------- foreground app
def process_name(pid: int) -> str:
    if not pid:
        return "unknown"
    try:
        kernel32 = _kernel32()
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if handle:
            try:
                size = ctypes.c_uint(1024)
                buffer = ctypes.create_unicode_buffer(1024)
                if kernel32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)):
                    return os.path.basename(buffer.value)
            finally:
                kernel32.CloseHandle(handle)
    except Exception:
        pass
    try:  # optional, only if psutil happens to be installed
        import psutil

        return psutil.Process(pid).name()
    except Exception:
        return "unknown"


def foreground() -> dict:
    """The focused window: process name and title. No window contents."""
    if not IS_WINDOWS:
        return {"process": "unknown", "title": "", "pid": 0}
    from ctypes import wintypes

    user32 = _user32()
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return {"process": "unknown", "title": "", "pid": 0}
    buffer = ctypes.create_unicode_buffer(512)
    user32.GetWindowTextW(hwnd, buffer, 512)
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return {"process": process_name(pid.value), "title": buffer.value.strip(), "pid": pid.value}


def send_copy() -> None:
    """Send Ctrl+C to whatever has focus. Only called after the user asks for a capture."""
    user32 = _user32()
    key_up = 0x0002
    user32.keybd_event(0x11, 0, 0, 0)
    user32.keybd_event(0x43, 0, 0, 0)
    user32.keybd_event(0x43, 0, key_up, 0)
    user32.keybd_event(0x11, 0, key_up, 0)


# ------------------------------------------------------------------------ filters
def denied_app(process: str) -> bool:
    name = (process or "").lower()
    return any(bad in name for bad in DENY_PROCESSES)


def looks_secret(text: str) -> bool:
    return any(pattern.search(text or "") for pattern in SECRET_PATTERNS)


def clipboard_allowed(process: str, text: str) -> tuple[bool, str]:
    if not text or not text.strip():
        return False, "empty"
    if denied_app(process):
        return False, f"source app {process} is on the never-capture list"
    if looks_secret(text):
        return False, "text looks like a credential"
    return True, "ok"


# ------------------------------------------------------------------------- saving
def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def resolve_project(store, project: str | None = None) -> dict:
    if project:
        return store.require_project(project)
    active = config.active_project()
    if active:
        return store.require_project(active["id"])
    raise SystemExit(
        "No active project. Set one once with:  contextbridge use-project \"Project name\""
    )


def save_text(store, project: str | None, text: str, origin: str, app: dict, kind: str = "finding") -> dict:
    text = (text or "").strip()[:MAX_TEXT]
    if not text:
        raise ValueError("nothing to save")
    proj = resolve_project(store, project)
    where = app.get("process") or "unknown"
    title = app.get("title") or ""
    label = {"selection": "Selection", "clipboard": "Clipboard", "note": "Note"}.get(origin, origin)
    heading = f"{label} from {where}" + (f": {title}" if title else "")
    body = f"{text}\n\nSource: {heading}\nCaptured: {_now()}"
    item = store.save_item(proj["id"], heading[:180], body, kind=kind, tags=f"capture,{origin},{where}")
    log(f"saved {item['id']} to {proj['name']} from {origin} ({len(text)} chars, {where})")
    return item


# ------------------------------------------------------------------- hotkey flow
def capture_once(store, project: str | None = None, verbose: bool = False, allow_box: bool = True) -> dict | None:
    """One hotkey capture: the selection, else the clipboard, else the note box.

    The selection is detected by the clipboard sequence number, a counter Windows bumps whenever the
    clipboard changes. Nothing is ever written to the clipboard, so an image or rich text that was
    already there survives a capture.
    """
    if not IS_WINDOWS:
        raise SystemExit(
            "Screen capture needs Windows. On this machine use 'contextbridge capture --text \"...\"' "
            "or the dashboard."
        )

    def say(message: str) -> None:
        if verbose:
            print(message)
        log(message)

    app = foreground()
    say(f"foreground app: {app['process']} — {app['title'][:80]!r}")
    if denied_app(app["process"]):
        say(f"refused: {app['process']} is on the never-capture list")
        return None

    before = clipboard_sequence()
    send_copy()
    selection = ""
    for _ in range(16):  # up to ~0.8 s for the app to answer the copy
        time.sleep(0.05)
        if clipboard_sequence() != before:
            selection = clipboard_text() or ""
            break
    say(f"selection after copy: {len(selection)} chars")

    if selection.strip():
        return save_text(store, project, selection, "selection", app)
    say("no selection in the focused app")

    fallback = clipboard_text() or ""
    if fallback.strip():
        ok, why = clipboard_allowed(app["process"], fallback)
        say(f"clipboard fallback: {why}")
        if ok:
            return save_text(store, project, fallback, "clipboard", app)
        return None
    say("clipboard is empty too")
    if not allow_box:
        return None
    return open_note_box(project, spawn=True)


# ---------------------------------------------------------------------- note box
def open_note_box(project: str | None = None, spawn: bool = False, initial: str = "") -> dict | None:
    """A small window to type or paste a note, pick a project, press Enter."""
    if spawn:
        python = sys.executable
        if python.lower().endswith("python.exe"):
            candidate = python[:-len("python.exe")] + "pythonw.exe"
            if os.path.exists(candidate):
                python = candidate
        command = [python, "-m", "contextbridge.capture", "--note-box"]
        if project:
            command += ["--project", project]
        try:
            return subprocess.run(command, check=False).returncode == 0 and {"opened": True} or None
        except OSError as exc:
            log(f"could not open the note box: {exc}")
            return None

    try:
        import tkinter as tk
        from tkinter import ttk
    except ImportError:
        raise SystemExit(
            "Tkinter is missing, so the note box cannot open. Install it (on Windows it comes with "
            "python.org builds), or save with: contextbridge save --project <name> --title ... --body ..."
        )

    from .cloud import make_store

    store = make_store(os.environ.get("CONTEXTBRIDGE_DB"))
    projects = store.list_projects()
    if not projects:
        raise SystemExit("No projects yet. Create one: contextbridge new-project \"Project name\"")
    active = config.active_project()
    active_id = active["id"] if active else None

    root = tk.Tk()
    root.title("ContextBridge capture")
    root.geometry("560x340")
    root.attributes("-topmost", True)

    ttk.Label(root, text="Save a note to a project. Enter saves, Shift+Enter adds a line, Esc cancels.").pack(
        anchor="w", padx=12, pady=(12, 6)
    )
    chooser = ttk.Combobox(root, values=[p["name"] for p in projects], state="readonly")
    chooser.pack(fill="x", padx=12)
    if active_id:
        for index, project in enumerate(projects):
            if project["id"] == active_id:
                chooser.current(index)
    if chooser.current() < 0:
        chooser.current(0)

    text = tk.Text(root, height=9, wrap="word")
    text.pack(fill="both", expand=True, padx=12, pady=8)
    if initial:
        text.insert("1.0", initial)
    status = ttk.Label(root, text="")
    status.pack(anchor="w", padx=12, pady=(0, 8))
    text.focus_set()

    def do_save(_event=None):
        body = text.get("1.0", "end").strip()
        if not body:
            status.configure(text="Nothing to save yet.")
            return "break"
        name = chooser.get()
        try:
            item = store.save_item(name, f"Note: {body.splitlines()[0][:70]}", body, kind="note", tags="capture,note")
            log(f"saved {item['id']} to {name} from note box")
            root.destroy()
        except Exception as exc:
            status.configure(text=f"Could not save: {exc}")
        return "break"

    def do_newline(_event=None):
        text.insert("insert", "\n")
        return "break"

    text.bind("<Return>", do_save)
    text.bind("<Shift-Return>", do_newline)
    root.bind("<Escape>", lambda _event: root.destroy())
    ttk.Button(root, text="Save", command=do_save).pack(anchor="e", padx=12, pady=(0, 12))
    root.mainloop()
    return None


# ------------------------------------------------------------------------ hotkey
def parse_hotkey(spec: str) -> tuple[int, int]:
    parts = [p.strip().lower() for p in (spec or DEFAULT_HOTKEY).split("+") if p.strip()]
    modifiers = 0
    key = None
    for part in parts:
        if part in ("ctrl", "control"):
            modifiers |= MOD_CONTROL
        elif part == "alt":
            modifiers |= MOD_ALT
        elif part == "shift":
            modifiers |= MOD_SHIFT
        elif part in ("win", "windows"):
            modifiers |= MOD_WIN
        elif len(part) == 1 and part.isalnum():
            key = ord(part.upper())
        elif part.startswith("f") and part[1:].isdigit():
            key = 0x6F + int(part[1:])
        else:
            raise SystemExit(f"Cannot read hotkey part {part!r} in {spec!r}")
    if key is None:
        raise SystemExit(f"Hotkey {spec!r} needs a letter, a digit or an F-key")
    return modifiers, key


def run() -> None:
    """Run the companion: timeline and clipboard on worker threads, the hotkey on this one."""
    if not IS_WINDOWS:
        raise SystemExit(
            "The capture companion is Windows-only. On this machine use the CLI, the MCP server "
            "or the dashboard; nothing here can run."
        )
    from ctypes import wintypes

    from .cloud import make_store

    store = make_store(os.environ.get("CONTEXTBRIDGE_DB"))
    state = config.layers()
    hotkey_spec = os.environ.get("CONTEXTBRIDGE_HOTKEY", DEFAULT_HOTKEY)
    modifiers, key = parse_hotkey(hotkey_spec)

    active = config.active_project()
    if not active:
        raise SystemExit(
            "No active project. Set one once with:  contextbridge use-project \"Project name\""
        )

    stop = threading.Event()
    lock = threading.Lock()

    def timeline_loop() -> None:
        last = None
        last_saved = 0.0
        while not stop.is_set():
            if config.layers().get("timeline"):
                app = foreground()
                stamp = (app["process"], app["title"])
                if app["process"] != "unknown" and stamp != last:
                    changed_app = last is None or stamp[0] != last[0]
                    if changed_app or time.time() - last_saved >= 60:
                        try:
                            project = resolve_project(store)
                            body = f"Foreground app: {app['process']}\nWindow title: {app['title'] or '(none)'}\nSeen: {_now()}"
                            store.save_item(
                                project["id"],
                                f"{app['process']}: {app['title'][:120] or '(no title)'}"[:180],
                                body,
                                kind="activity",
                                tags="timeline,app-activity",
                            )
                            last_saved = time.time()
                        except SystemExit:
                            pass
                        except Exception as exc:
                            log(f"timeline warning: {exc}")
                    last = stamp
            stop.wait(4)

    def clipboard_loop() -> None:
        last_sequence = clipboard_sequence()
        last_text = ""
        while not stop.is_set():
            if config.layers().get("clipboard"):
                sequence = clipboard_sequence()
                if sequence != last_sequence:
                    last_sequence = sequence
                    app = foreground()
                    text = clipboard_text() or ""
                    if text != last_text:
                        last_text = text
                        ok, why = clipboard_allowed(app["process"], text)
                        if ok:
                            try:
                                save_text(store, resolve_project(store), text, "clipboard", app)
                            except SystemExit:
                                pass
                            except Exception as exc:
                                log(f"clipboard warning: {exc}")
                        elif text.strip():
                            log(f"clipboard skipped: {why}")
            stop.wait(1)

    def on_hotkey() -> None:
        if not config.layers().get("hotkey"):
            log("hotkey pressed but the hotkey layer is off")
            return
        if not lock.acquire(blocking=False):
            log("hotkey pressed while a capture was already running; ignored")
            return
        try:
            capture_once(store)
        except SystemExit as exc:
            log(f"hotkey: {exc}")
        except Exception as exc:
            log(f"hotkey warning: {type(exc).__name__}: {exc}")
        finally:
            lock.release()

    user32 = _user32()
    if not user32.RegisterHotKey(None, HOTKEY_ID, modifiers, key):
        raise SystemExit(
            f"Could not register {hotkey_spec}. Another program may already own it. "
            "Pick another with $env:CONTEXTBRIDGE_HOTKEY = \"ctrl+alt+v\" and start again."
        )
    log(f"companion started: hotkey {hotkey_spec}, layers {state}, project {active['name']}")
    threads = [threading.Thread(target=timeline_loop, daemon=True), threading.Thread(target=clipboard_loop, daemon=True)]
    for thread in threads:
        thread.start()
    print(f"ContextBridge capture is running. Hotkey {hotkey_spec}. Project {active['name']}. Ctrl+C stops it.")
    try:
        message = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
            if message.message == WM_HOTKEY and message.wParam == HOTKEY_ID:
                threading.Thread(target=on_hotkey, daemon=True).start()
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        user32.UnregisterHotKey(None, HOTKEY_ID)
        log("companion stopped")


# ------------------------------------------------------------------------ status
def status() -> dict:
    active = config.active_project()
    report = {
        "platform": "windows" if IS_WINDOWS else os.name,
        "can_run": IS_WINDOWS,
        "hotkey": os.environ.get("CONTEXTBRIDGE_HOTKEY", DEFAULT_HOTKEY),
        "active_project": active,
        "layers": config.layers(),
        "config_file": str(config.config_path()),
        "log_file": str(config.log_path()),
        "database": os.environ.get("CONTEXTBRIDGE_DB") or "default (~/.contextbridge/contextbridge.db)",
    }
    if IS_WINDOWS:
        modifiers, key = parse_hotkey(report["hotkey"])
        user32 = _user32()
        probe_id = 0xCBC2
        report["hotkey_available"] = bool(user32.RegisterHotKey(None, probe_id, modifiers, key))
        if report["hotkey_available"]:
            user32.UnregisterHotKey(None, probe_id)
    else:
        report["hotkey_available"] = False
        report["note"] = "Windows-only. On other platforms use the CLI, MCP server or dashboard."
    return report


def main(argv: list[str] | None = None) -> None:
    import argparse

    parser = argparse.ArgumentParser(prog="contextbridge.capture", description=__doc__.splitlines()[0])
    parser.add_argument("--status", action="store_true", help="print what would run, without running it")
    parser.add_argument("--once", action="store_true", help="one hotkey capture now, with a step log")
    parser.add_argument("--note-box", action="store_true", help="open the note box directly")
    parser.add_argument("--project", default=None, help="project name or id for --once / --note-box")
    args = parser.parse_args(argv)

    if args.status:
        print(json.dumps(status(), indent=2))
        return
    if args.note_box:
        open_note_box(args.project, spawn=False)
        return
    if args.once:
        from .cloud import make_store

        store = make_store(os.environ.get("CONTEXTBRIDGE_DB"))
        item = capture_once(store, args.project, verbose=True)
        print(json.dumps(item, indent=2) if item else "nothing captured")
        return
    run()


if __name__ == "__main__":
    main()


# ----------------------------------------------------------------- startup entry
STARTUP_NAME = "ContextBridge Capture.cmd"


def startup_dir():
    from pathlib import Path

    appdata = os.environ.get("APPDATA")
    if not appdata:
        raise SystemExit("APPDATA is not set; cannot find the Windows Startup folder.")
    return Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"


def python_windowless() -> str:
    python = sys.executable
    if python.lower().endswith("python.exe"):
        candidate = python[: -len("python.exe")] + "pythonw.exe"
        if os.path.exists(candidate):
            return candidate
    return python


def install_startup() -> str:
    """Drop one .cmd in the user's Startup folder so the companion starts at login."""
    if not IS_WINDOWS:
        raise SystemExit("Start-at-login is a Windows feature; nothing to install here.")
    target = startup_dir() / STARTUP_NAME
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        "@echo off\r\n"
        "rem ContextBridge capture companion. Delete this file to stop it starting at login.\r\n"
        f'start "" "{python_windowless()}" -m contextbridge.capture\r\n',
        encoding="utf-8",
    )
    log(f"startup entry written to {target}")
    return str(target)


def uninstall_startup() -> str | None:
    if not IS_WINDOWS:
        raise SystemExit("Start-at-login is a Windows feature; nothing to remove here.")
    target = startup_dir() / STARTUP_NAME
    if target.exists():
        target.unlink()
        log(f"startup entry removed from {target}")
        return str(target)
    return None
