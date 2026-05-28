"""
Workspace Manager
Named snapshots of apps, folders, and URLs the user wants open together.

Unlike protocols (which are action *chains*), workspaces are *states* —
a labelled collection of things to open. Order matters only for UX, not logic.

Storage: data/workspaces.json
Format:
  {
    "dev": {
      "apps":    ["chrome", "vscode", "spotify"],
      "folders": ["C:/projects/NOVA"],
      "urls":    ["localhost:3000", "github.com"],
      "vscode":  ["C:/projects/NOVA"]
    },
    "chill": { ... }
  }
"""

import json
import logging
import subprocess
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

_DATA_FILE = Path(__file__).parent.parent / "data" / "workspaces.json"


def _load() -> dict:
    if _DATA_FILE.exists():
        try:
            return json.loads(_DATA_FILE.read_text(encoding="utf-8"))
        except Exception as e:
            logger.error(f"WorkspaceManager: failed to load: {e}")
    return {}


def _save(data: dict) -> bool:
    try:
        _DATA_FILE.parent.mkdir(parents=True, exist_ok=True)
        _DATA_FILE.write_text(json.dumps(data, indent=2), encoding="utf-8")
        return True
    except Exception as e:
        logger.error(f"WorkspaceManager: failed to save: {e}")
        return False


def _norm(s: str) -> str:
    return " ".join(s.lower().strip().split())


def _empty_workspace() -> dict:
    return {"apps": [], "folders": [], "urls": [], "vscode": []}


# ── CRUD ──────────────────────────────────────────────────────────────────────

def list_workspaces() -> str:
    data = _load()
    if not data:
        return "You have no workspaces saved yet."
    parts = []
    for name, ws in sorted(data.items()):
        items = []
        if ws.get("apps"):    items.append(f"apps: {', '.join(ws['apps'])}")
        if ws.get("folders"): items.append(f"folders: {', '.join(ws['folders'])}")
        if ws.get("urls"):    items.append(f"urls: {', '.join(ws['urls'])}")
        if ws.get("vscode"):  items.append(f"vscode: {', '.join(ws['vscode'])}")
        parts.append(f"'{name}' — " + "; ".join(items))
    return "Your workspaces:\n" + "\n".join(f"  {p}" for p in parts)


def show_workspace(name: str) -> str:
    data = _load()
    key = _norm(name)
    ws = data.get(key)
    if ws is None:
        return f"No workspace called '{name}'."
    lines = [f"Workspace '{key}':"]
    if ws.get("apps"):    lines.append(f"  Apps:    {', '.join(ws['apps'])}")
    if ws.get("folders"): lines.append(f"  Folders: {', '.join(ws['folders'])}")
    if ws.get("urls"):    lines.append(f"  URLs:    {', '.join(ws['urls'])}")
    if ws.get("vscode"):  lines.append(f"  VS Code: {', '.join(ws['vscode'])}")
    if len(lines) == 1:
        lines.append("  (empty)")
    return "\n".join(lines)


def save_workspace(name: str, apps: list = None, folders: list = None,
                   urls: list = None, vscode: list = None) -> str:
    data = _load()
    key = _norm(name)
    data[key] = {
        "apps":    [a.lower().strip() for a in (apps or [])],
        "folders": [f.strip() for f in (folders or [])],
        "urls":    [u.strip() for u in (urls or [])],
        "vscode":  [v.strip() for v in (vscode or [])],
    }
    _save(data)
    return f"Workspace '{key}' saved."


def delete_workspace(name: str) -> str:
    data = _load()
    key = _norm(name)
    if key not in data:
        return f"No workspace called '{name}'."
    del data[key]
    _save(data)
    return f"Workspace '{key}' deleted."


def rename_workspace(old: str, new: str) -> str:
    data = _load()
    old_key, new_key = _norm(old), _norm(new)
    if old_key not in data:
        return f"No workspace called '{old}'."
    if new_key in data:
        return f"A workspace called '{new}' already exists."
    data[new_key] = data.pop(old_key)
    _save(data)
    return f"Renamed workspace '{old_key}' to '{new_key}'."


def add_to_workspace(name: str, item_type: str, item: str) -> str:
    """
    Add an app/folder/url/vscode path to an existing workspace.
    item_type: "app" | "folder" | "url" | "vscode"
    """
    data = _load()
    key = _norm(name)
    if key not in data:
        data[key] = _empty_workspace()

    field_map = {"app": "apps", "folder": "folders", "url": "urls", "vscode": "vscode",
                 "apps": "apps", "folders": "folders", "urls": "urls"}
    field = field_map.get(item_type.lower(), "apps")
    item_norm = item.lower().strip() if field == "apps" else item.strip()

    if item_norm not in data[key][field]:
        data[key][field].append(item_norm)
        _save(data)
        return f"Added {item_type} '{item_norm}' to workspace '{key}'."
    return f"'{item_norm}' is already in workspace '{key}'."


def remove_from_workspace(name: str, item_type: str, item: str) -> str:
    data = _load()
    key = _norm(name)
    if key not in data:
        return f"No workspace called '{name}'."

    field_map = {"app": "apps", "folder": "folders", "url": "urls", "vscode": "vscode",
                 "apps": "apps", "folders": "folders", "urls": "urls"}
    field = field_map.get(item_type.lower(), "apps")
    item_norm = item.lower().strip() if field == "apps" else item.strip()

    lst = data[key].get(field, [])
    matches = [x for x in lst if item_norm in x.lower()]
    if not matches:
        return f"'{item}' not found in workspace '{key}' {field}."
    for m in matches:
        lst.remove(m)
    data[key][field] = lst
    _save(data)
    return f"Removed '{item_norm}' from workspace '{key}'."


# ── Snapshot current state ────────────────────────────────────────────────────

def snapshot_current(name: str) -> dict:
    """
    Capture what's currently running/open using psutil + win32gui.
    Returns a workspace dict (not saved — caller decides whether to save).
    """
    ws = _empty_workspace()
    try:
        import psutil
        known_app_exes = {
            "chrome.exe": "chrome", "code.exe": "vscode", "spotify.exe": "spotify",
            "discord.exe": "discord", "steam.exe": "steam", "vlc.exe": "vlc",
            "notepad.exe": "notepad", "mspaint.exe": "paint", "winword.exe": "word",
            "excel.exe": "excel", "powerpnt.exe": "powerpoint",
        }
        seen = set()
        for proc in psutil.process_iter(["name"]):
            exe = proc.info["name"].lower()
            if exe in known_app_exes:
                app = known_app_exes[exe]
                if app not in seen:
                    ws["apps"].append(app)
                    seen.add(app)
    except ImportError:
        logger.warning("psutil not installed — snapshot won't capture running apps")
    except Exception as e:
        logger.warning(f"Snapshot: error reading processes: {e}")

    try:
        import win32gui
        titles = []
        def _enum(hwnd, _):
            if win32gui.IsWindowVisible(hwnd):
                t = win32gui.GetWindowText(hwnd)
                if t:
                    titles.append(t)
        win32gui.EnumWindows(_enum, None)
        # Extract Explorer folder windows
        for t in titles:
            if " - File Explorer" in t or " - Windows Explorer" in t:
                folder = t.replace(" - File Explorer", "").replace(" - Windows Explorer", "").strip()
                if folder and folder not in ws["folders"]:
                    ws["folders"].append(folder)
        # Extract Chrome URLs from window titles (best-effort)
        for t in titles:
            if " - Google Chrome" in t:
                page = t.replace(" - Google Chrome", "").strip()
                if page and page not in ("New Tab", ""):
                    ws["urls"].append(page)
    except ImportError:
        logger.warning("win32gui not available — snapshot won't capture windows")
    except Exception as e:
        logger.warning(f"Snapshot: error reading windows: {e}")

    return ws


# ── Launch ────────────────────────────────────────────────────────────────────

def launch_workspace(name: str) -> tuple[bool, str]:
    """
    Open everything in a workspace. Returns (success, message).
    Caller handles actual app/folder/url opening via commander dispatch.
    Returns the workspace dict so commander can dispatch each item.
    """
    data = _load()
    key = _norm(name)
    ws = data.get(key)
    if ws is None:
        available = ", ".join(sorted(data.keys())) if data else "none"
        return False, f"No workspace called '{name}'. Available: {available}."
    return True, key


def get_workspace(name: str) -> Optional[dict]:
    return _load().get(_norm(name))
