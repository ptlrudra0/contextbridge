"""One small settings file shared by the capture companion, the CLI and the dashboard.

``~/.contextbridge/config.json`` holds the active project and the on/off state of
each capture layer. Everything that captures reads this file, so the dashboard and
the CLI cannot disagree about what is switched on.

Override the directory with ``CONTEXTBRIDGE_HOME`` (used by the tests).
"""

from __future__ import annotations

import json
import os
from pathlib import Path

# The four layers, in the order the dashboard shows them. ``default`` is the state
# when the file has never been written. Only the timeline is on out of the box.
LAYERS: dict[str, dict] = {
    "timeline": {
        "default": True,
        "label": "Timeline",
        "what": "App name, window title and time when you switch apps. No text from the app.",
        "never": "No window contents, no keystrokes, no screenshots.",
    },
    "clipboard": {
        "default": False,
        "label": "Clipboard",
        "what": "Text you copy, saved with the app it came from, only when the clipboard changes.",
        "never": "Never from a password manager, and never text that looks like a key or a password.",
    },
    "hotkey": {
        "default": True,
        "label": "Hotkey",
        "what": "The selection in the app you are in, when you press the hotkey.",
        "never": "Nothing is read until you press the hotkey. No keystrokes, no clipboard polling.",
    },
    "browser": {
        "default": False,
        "label": "Browser extension",
        "what": "Page text or a visible AI conversation, from the extension.",
        "never": "Off by default. Sign-in, payment and password pages are skipped; form values are never read.",
    },
}


def home() -> Path:
    override = os.environ.get("CONTEXTBRIDGE_HOME")
    return Path(override) if override else Path.home() / ".contextbridge"


def config_path() -> Path:
    return home() / "config.json"


def log_path() -> Path:
    return home() / "capture.log"


def load() -> dict:
    path = config_path()
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8") or "{}")
    except (OSError, json.JSONDecodeError):
        return {}


def save(cfg: dict) -> None:
    path = config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")


def layers() -> dict[str, bool]:
    stored = load().get("layers") or {}
    return {name: bool(stored.get(name, spec["default"])) for name, spec in LAYERS.items()}


def set_layer(name: str, enabled: bool) -> dict[str, bool]:
    if name not in LAYERS:
        raise ValueError(f"unknown layer {name!r}; choose one of {', '.join(LAYERS)}")
    cfg = load()
    current = cfg.get("layers") or {}
    current[name] = bool(enabled)
    cfg["layers"] = current
    save(cfg)
    return layers()


def active_project() -> dict | None:
    project = load().get("active_project")
    if not isinstance(project, dict) or not project.get("id"):
        return None
    return project


def set_active_project(project_id: str, name: str) -> dict:
    cfg = load()
    cfg["active_project"] = {"id": project_id, "name": name}
    save(cfg)
    return cfg["active_project"]
