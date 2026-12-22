"""
Quick URLs
Named URL shortcuts — save, open, and list frequently visited pages.

Storage: data/quick_urls.json
Format:
  {
    "dev server":  {"url": "http://localhost:3000", "tags": ["dev"]},
    "nova repo":   {"url": "https://github.com/reshal/nova", "tags": ["dev"]},
    "gmail":       {"url": "https://mail.google.com", "tags": []}
  }
"""

import json
import logging
import re
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

_DATA_FILE = Path(__file__).parent.parent / "data" / "quick_urls.json"


def _load() -> dict:
    if _DATA_FILE.exists():
        try:
            return json.loads(_DATA_FILE.read_text(encoding="utf-8"))
        except Exception as e:
            logger.error(f"QuickURLs: failed to load: {e}")
    return {}


def _save(data: dict) -> bool:
    try:
        _DATA_FILE.parent.mkdir(parents=True, exist_ok=True)
        _DATA_FILE.write_text(json.dumps(data, indent=2), encoding="utf-8")
        return True
    except Exception as e:
        logger.error(f"QuickURLs: failed to save: {e}")
        return False


def _norm(s: str) -> str:
    return " ".join(s.lower().strip().split())


def _normalise_url(url: str) -> str:
    """Ensure URL has a scheme."""
    url = url.strip()
    if url.startswith("localhost") or re.match(r'^\d+\.\d+', url):
        return "http://" + url
    if not re.match(r'^https?://', url, re.IGNORECASE):
        return "https://" + url
    return url


# ── CRUD ──────────────────────────────────────────────────────────────────────

def save_url(name: str, url: str, tags: list = None) -> str:
    data = _load()
    key = _norm(name)
    data[key] = {"url": _normalise_url(url), "tags": tags or []}
    _save(data)
    return f"Saved '{key}' → {data[key]['url']}."


def get_url(name: str) -> Optional[str]:
    """Return the URL for a given name, or None."""
    data = _load()
    entry = data.get(_norm(name))
    return entry["url"] if entry else None


def delete_url(name: str) -> str:
    data = _load()
    key = _norm(name)
    if key not in data:
        return f"No saved URL called '{name}'."
    del data[key]
    _save(data)
    return f"Removed '{key}'."


def list_urls(tag: str = "") -> str:
    data = _load()
    if not data:
        return "You have no saved URLs yet."
    items = sorted(data.items())
    if tag:
        items = [(k, v) for k, v in items if tag.lower() in [t.lower() for t in v.get("tags", [])]]
        if not items:
            return f"No URLs tagged '{tag}'."
    lines = [f"  '{k}' → {v['url']}" + (f" [{', '.join(v['tags'])}]" if v.get("tags") else "")
             for k, v in items]
    return f"Saved URLs ({len(items)}):\n" + "\n".join(lines)


def fuzzy_lookup(name: str) -> Optional[tuple[str, str]]:
    """
    Try exact match, then token-overlap match ranked by specificity.
    Returns (matched_name, url) or None.

    Scoring: prefer keys that share more tokens with the query AND are
    longer (more specific). "my github" beats "github" for query "my github profile"
    because it shares both tokens vs only one.
    """
    data = _load()
    key = _norm(name)

    # 1. Exact match
    if key in data:
        return key, data[key]["url"]

    # 2. Token-overlap match — score by shared tokens then key length (specificity)
    query_tokens = set(key.split())
    best_key = None
    best_score = (0, 0)  # (shared_token_count, key_length)

    for k in data:
        k_tokens = set(k.split())
        shared = len(query_tokens & k_tokens)
        if shared == 0:
            continue
        score = (shared, len(k))
        if score > best_score:
            best_score = score
            best_key = k

    if best_key:
        return best_key, data[best_key]["url"]
    return None
