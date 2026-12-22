"""
Search History
Persists every Google/YouTube/URL query across sessions.

Storage: data/search_history.json
Cap: 200 entries, entries older than 60 days auto-trimmed on save.
"""

import json
import logging
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

_DATA_FILE = Path(__file__).parent.parent / "data" / "search_history.json"
_MAX_ENTRIES = 200
_MAX_AGE_DAYS = 60


def _load() -> list:
    if _DATA_FILE.exists():
        try:
            return json.loads(_DATA_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return []


def _save(entries: list) -> None:
    try:
        _DATA_FILE.parent.mkdir(parents=True, exist_ok=True)
        _DATA_FILE.write_text(json.dumps(entries, indent=2), encoding="utf-8")
    except Exception as e:
        logger.error(f"SearchHistory: failed to save: {e}")


def record(query: str, search_type: str) -> None:
    """
    Save a search entry.

    Args:
        query:       The search string or URL.
        search_type: "google" | "youtube" | "url" | "images"
    """
    entries = _load()
    entries.append({
        "query": query,
        "type": search_type,
        "ts": datetime.now().isoformat(timespec="seconds"),
    })
    # Trim old entries
    cutoff = (datetime.now() - timedelta(days=_MAX_AGE_DAYS)).isoformat()
    entries = [e for e in entries if e.get("ts", "") >= cutoff]
    entries = entries[-_MAX_ENTRIES:]
    _save(entries)


def recent(n: int = 10, search_type: str = "") -> list:
    """Return last n entries, optionally filtered by type."""
    entries = _load()
    if search_type:
        entries = [e for e in entries if e.get("type") == search_type]
    return entries[-n:]


def search(keyword: str, n: int = 5) -> list:
    """Find entries whose query contains keyword (case-insensitive)."""
    entries = _load()
    kw = keyword.lower()
    matches = [e for e in entries if kw in e.get("query", "").lower()]
    return matches[-n:]


def clear() -> None:
    _save([])


# ── Query helpers (return speech-ready strings) ───────────────────────────────

def summarise_recent(n: int = 10, search_type: str = "") -> str:
    entries = recent(n, search_type)
    if not entries:
        label = f"{search_type} searches" if search_type else "searches"
        return f"No recent {label} on record."
    lines = []
    for e in reversed(entries):
        ts = e.get("ts", "")[:10]
        label = {"google": "Google", "youtube": "YouTube",
                 "url": "URL", "images": "Images"}.get(e.get("type", ""), "Search")
        lines.append(f"  [{ts}] {label}: {e['query']}")
    header = f"Last {len(entries)} search{'es' if len(entries) != 1 else ''}:"
    return header + "\n" + "\n".join(lines)


def find_by_keyword(keyword: str) -> str:
    matches = search(keyword)
    if not matches:
        return f"I don't have any searches matching '{keyword}'."
    lines = []
    for e in reversed(matches):
        ts = e.get("ts", "")[:10]
        label = {"google": "Google", "youtube": "YouTube",
                 "url": "URL", "images": "Images"}.get(e.get("type", ""), "Search")
        lines.append(f"  [{ts}] {label}: {e['query']}")
    return f"Found {len(matches)} match{'es' if len(matches) != 1 else ''} for '{keyword}':\n" + "\n".join(lines)
