"""
Location Memory
Remembers folder paths that the user has taught NOVA.

Two ways a path gets learned:
  1. NOVA finds a folder via find_folder() — saved automatically.
  2. NOVA fails to find a folder and asks the user — user provides the path,
     NOVA saves it and opens it.

Storage: data/learned_locations.json
Format:  {"nova": "C:/projects/NOVA", "internship": "C:/projects/internship", ...}
"""

import json
import logging
import re
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

_DATA_FILE = Path(__file__).parent.parent / "data" / "learned_locations.json"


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
        logger.error(f"LocationMemory: failed to save: {e}")


def _normalize(name: str) -> str:
    """Lowercase, strip filler words, collapse whitespace."""
    name = name.lower().strip()
    name = re.sub(r'\b(folder|directory|the|my|a)\b', '', name)
    return re.sub(r'\s+', ' ', name).strip()


def lookup(name: str) -> Optional[str]:
    """
    Look up a folder name in learned locations.
    Returns the stored path string, or None if not known.
    """
    data = _load()
    key = _normalize(name)
    return data.get(key)


def remember(name: str, path: str) -> None:
    """
    Save a folder name → path mapping.

    Args:
        name: Spoken folder name (e.g. "nova", "internship inside projects").
        path: Resolved absolute path string.
    """
    data = _load()
    key = _normalize(name)
    data[key] = str(Path(path))
    _save(data)
    logger.info(f"LocationMemory: learned '{key}' → {path}")


def forget(name: str) -> bool:
    """Remove a learned location. Returns True if it existed."""
    data = _load()
    key = _normalize(name)
    if key in data:
        del data[key]
        _save(data)
        logger.info(f"LocationMemory: forgot '{key}'")
        return True
    return False


def parse_user_path(raw: str) -> Optional[str]:
    """
    Parse a path the user spoke/typed in response to NOVA asking.
    Handles formats like:
      "C:/projects/NOVA"
      "C:\\projects\\NOVA"
      "windows/c/projects/nova"   ← spoken style
      "c drive projects nova"     ← very casual
      "C:/projects/NOVA/src"

    Returns a normalized path string, or None if unparseable.
    """
    raw = raw.strip()

    # Already looks like a real path
    if re.match(r'^[a-zA-Z]:[/\\]', raw):
        return str(Path(raw))

    # "windows/c/projects/nova" or "c/projects/nova" spoken style
    slash_match = re.match(r'^(?:windows[/\\])?([a-zA-Z])[/\\](.+)$', raw, re.IGNORECASE)
    if slash_match:
        drive = slash_match.group(1).upper()
        rest = slash_match.group(2).replace("/", "\\")
        return f"{drive}:\\{rest}"

    # "c drive projects nova" — very casual, reconstruct as C:\projects\nova
    drive_match = re.match(r'^([a-zA-Z])\s+drive\s+(.+)$', raw, re.IGNORECASE)
    if drive_match:
        drive = drive_match.group(1).upper()
        rest = drive_match.group(2).strip().replace(" ", "\\")
        return f"{drive}:\\{rest}"

    return None
