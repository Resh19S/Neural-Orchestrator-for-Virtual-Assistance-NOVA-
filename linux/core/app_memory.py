"""
App Memory
Remembers custom executable paths that the user has taught NOVA.

Storage: data/learned_apps.json
Format:  {"blender": "/usr/bin/blender", "zoom": "desktop:us.zoom.Zoom", "notion": "url:https://notion.so"}
"""

import json
import logging
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

_DATA_FILE = Path(__file__).parent.parent / "data" / "learned_apps.json"


def _load() -> dict:
    if _DATA_FILE.exists():
        try:
            return json.loads(_DATA_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {}


def _save(data: dict) -> None:
    try:
        _DATA_FILE.parent.mkdir(parents=True, exist_ok=True)
        _DATA_FILE.write_text(json.dumps(data, indent=2), encoding="utf-8")
    except Exception as e:
        logger.error(f"AppMemory: failed to save: {e}")


def _normalize(name: str) -> str:
    return " ".join(name.lower().strip().split())


def lookup(name: str) -> Optional[str]:
    """Return learned exe path for an app name, or None."""
    return _load().get(_normalize(name))


def remember(name: str, exe_path: str) -> None:
    """Save app name → exe path mapping and register it for the current session."""
    from system_control.apps import register_custom_apps
    data = _load()
    key = _normalize(name)
    data[key] = str(Path(exe_path))
    _save(data)
    # Hot-register so it's usable immediately without restart
    register_custom_apps(data)
    logger.info(f"AppMemory: learned '{key}' → {exe_path}")


def forget(name: str) -> bool:
    """Remove a learned app. Returns True if it existed."""
    data = _load()
    key = _normalize(name)
    if key in data:
        del data[key]
        _save(data)
        logger.info(f"AppMemory: forgot '{key}'")
        return True
    return False


def all_learned() -> dict:
    """Return all learned app name → path mappings."""
    return _load()


def parse_user_exe_path(raw: str) -> Optional[str]:
    """
    Parse a program path the user typed/spoke, e.g. "~/Apps/game.AppImage" or
    "/usr/bin/blender". Returns an absolute path string, or None.
    """
    raw = raw.strip().strip('"\'')
    if raw.startswith(("/", "~")):
        return str(Path(raw).expanduser())
    return None
