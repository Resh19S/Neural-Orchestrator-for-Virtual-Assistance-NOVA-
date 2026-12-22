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
    Parse a folder path the user spoke/typed in reply to NOVA. Handles:
      "/mnt/windows/projects/NOVA", "~/projects/nova"
      "C:/projects/NOVA", "C:\\projects\\NOVA"      (mapped to /mnt/windows/...)
      "c drive projects nova"                      (very casual)
    Returns an absolute path string, or None if unparseable.
    """
    raw = raw.strip().strip('"\'')
    if raw.startswith(("/", "~")):
        return str(Path(raw).expanduser())
    m = re.match(r'^[cC]:[/\\]?(.*)$', raw)
    if m:
        return str(Path("/mnt/windows") / m.group(1).replace("\\", "/"))
    m = re.match(r'^(?:windows[/\\])?c[/\\](.+)$', raw, re.IGNORECASE)
    if m:
        return str(Path("/mnt/windows") / m.group(1).replace("\\", "/"))
    m = re.match(r'^c\s+drive\s+(.+)$', raw, re.IGNORECASE)
    if m:
        return str(Path("/mnt/windows") / "/".join(m.group(1).split()))
    return None
