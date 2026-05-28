"""
Protocol Manager
Named action chains that execute on a single trigger word.

Protocols are stored in data/protocols.json as:
  { "rest": [ {action, parameters}, ... ], ... }

Each step is a raw intent dict understood by Commander._dispatch().
"""

import json
import logging
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

_PROTOCOLS_FILE = Path(__file__).parent.parent / "data" / "protocols.json"


def _load() -> dict:
    if not _PROTOCOLS_FILE.exists():
        return {}
    try:
        with open(_PROTOCOLS_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:
        logger.error(f"Failed to load protocols: {e}")
        return {}


def _save(data: dict) -> bool:
    try:
        _PROTOCOLS_FILE.parent.mkdir(parents=True, exist_ok=True)
        with open(_PROTOCOLS_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
        return True
    except Exception as e:
        logger.error(f"Failed to save protocols: {e}")
        return False


def get(name: str) -> Optional[list[dict]]:
    """Return the steps for a named protocol, or None if not found."""
    return _load().get(name.strip().lower())


def save(name: str, steps: list[dict]) -> bool:
    """Save or overwrite a named protocol."""
    data = _load()
    data[name.strip().lower()] = steps
    ok = _save(data)
    if ok:
        logger.info(f"Protocol saved: '{name}' ({len(steps)} steps)")
    return ok


def delete(name: str) -> bool:
    """Delete a named protocol. Returns True if it existed."""
    data = _load()
    key = name.strip().lower()
    if key not in data:
        return False
    del data[key]
    return _save(data)


def list_protocols() -> list[str]:
    """Return sorted list of all protocol names."""
    return sorted(_load().keys())


def steps_from_intents(intents: list[dict]) -> list[dict]:
    """
    Strip LLM-only fields from intents to produce clean storable steps.
    Keeps only action + parameters — enough to re-dispatch later.
    """
    return [
        {"action": i.get("action", "UNKNOWN"), "parameters": i.get("parameters", {})}
        for i in intents
        if i.get("action") not in ("UNKNOWN", "END_SESSION")
    ]
