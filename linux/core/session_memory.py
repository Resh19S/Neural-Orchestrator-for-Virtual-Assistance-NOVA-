"""
Session Memory
Cross-session persistent memory for NOVA.

Stores facts, preferences, and corrections that survive across sessions.
Loaded once at startup, injected into every LLM prompt as a compact context
block. Writes are async (background thread) so they never block the pipeline.

Storage: data/session_memory.json
Entry schema:
  {
    "id":           str (uuid4 short),
    "type":         "preference" | "fact" | "correction" | "context",
    "content":      str,
    "created_at":   ISO datetime str,
    "last_accessed":ISO datetime str,
    "access_count": int,
    "tags":         list[str]   (optional, for future filtering)
  }

Retrieval: top MAX_INJECT entries ranked by recency*0.4 + frequency*0.6,
           formatted as a short paragraph injected into every LLM system block.
"""

import json
import logging
import threading
import uuid
from datetime import datetime
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

CONTEXT_FRESH_S = 2 * 24 * 3600
_DATA_PATH = Path(__file__).parent.parent / "data" / "session_memory.json"
_MAX_ENTRIES = 200      # cap before oldest low-score entries are pruned
_MAX_INJECT = 15        # entries injected into each LLM prompt
_WRITE_LOCK = threading.Lock()

# Explicit trigger phrases that signal the user wants to save something
_SAVE_TRIGGERS = (
    "remember that", "note that", "don't forget", "keep in mind",
    "save this", "store this", "make a note", "always ", "never ",
    "from now on", "i prefer", "i want you to", "i like",
    "i don't like", "i hate", "i love",
)

# Correction patterns — user telling NOVA it did something wrong
_CORRECTION_TRIGGERS = (
    "no, ", "not that", "wrong", "that's not", "i meant",
    "i said", "actually ", "correction:", "i told you",
)


# ── Internal helpers ──────────────────────────────────────────────────────────

def _load() -> list[dict]:
    if not _DATA_PATH.exists():
        return []
    try:
        with open(_DATA_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, list) else []
    except Exception as e:
        logger.warning(f"session_memory: load error — {e}")
        return []


def _save(entries: list[dict]) -> None:
    try:
        _DATA_PATH.parent.mkdir(parents=True, exist_ok=True)
        with open(_DATA_PATH, "w", encoding="utf-8") as f:
            json.dump(entries, f, indent=2, ensure_ascii=False)
    except Exception as e:
        logger.warning(f"session_memory: save error — {e}")


def _score(entry: dict, now_ts: float) -> float:
    """Rank entries: recent + frequently accessed surface to the top."""
    try:
        last = datetime.fromisoformat(entry["last_accessed"]).timestamp()
        age_days = max((now_ts - last) / 86400, 0.01)
        recency = 1.0 / age_days
        freq = min(entry.get("access_count", 1), 20) / 20.0
        return recency * 0.4 + freq * 0.6
    except Exception:
        return 0.0


def _short_id() -> str:
    return uuid.uuid4().hex[:8]


# ── Public API ────────────────────────────────────────────────────────────────

def remember(content: str, memory_type: str = "fact", tags: Optional[list] = None) -> str:
    """
    Save a new memory entry. Returns the entry id.
    Write is performed in the calling thread (safe to call from background threads).
    """
    content = content.strip()
    if not content:
        return ""

    with _WRITE_LOCK:
        entries = _load()

        # Dedup: don't save near-identical content
        lower = content.lower()
        for e in entries:
            if e.get("content", "").lower() == lower:
                logger.debug(f"session_memory: duplicate skipped — '{content[:60]}'")
                return e["id"]

        now_str = datetime.now().isoformat()
        entry = {
            "id": _short_id(),
            "type": memory_type,
            "content": content,
            "created_at": now_str,
            "last_accessed": now_str,
            "access_count": 1,
            "tags": tags or [],
        }
        entries.append(entry)

        # Prune if over cap: drop lowest-scoring entries
        if len(entries) > _MAX_ENTRIES:
            now_ts = datetime.now().timestamp()
            entries.sort(key=lambda e: _score(e, now_ts), reverse=True)
            entries = entries[:_MAX_ENTRIES]

        _save(entries)
        logger.info(f"session_memory: saved [{memory_type}] '{content[:80]}'")
        return entry["id"]


def forget(entry_id: str) -> bool:
    """Delete a memory entry by id. Returns True if found and removed."""
    with _WRITE_LOCK:
        entries = _load()
        before = len(entries)
        entries = [e for e in entries if e.get("id") != entry_id]
        if len(entries) < before:
            _save(entries)
            logger.info(f"session_memory: deleted entry {entry_id}")
            return True
        return False


def forget_by_content(keyword: str) -> int:
    """
    Delete entries whose content matches keyword.
    Fuzzy: any word in the keyword must appear in the entry content.
    e.g. "the opera preference" → matches "I prefer Opera over Chrome"
         because "opera" appears in both.
    """
    # Strip filler words and split into meaningful tokens
    _FILLER = {"the", "a", "an", "that", "this", "my", "your", "about",
               "for", "of", "in", "on", "at", "to", "and", "or", "is",
               "preference", "memory", "note", "fact"}
    tokens = [w for w in keyword.lower().split() if w not in _FILLER and len(w) > 2]
    if not tokens:
        return 0

    with _WRITE_LOCK:
        entries = _load()
        def _matches(entry: dict) -> bool:
            content_lower = entry.get("content", "").lower()
            return any(tok in content_lower for tok in tokens)
        kept = [e for e in entries if not _matches(e)]
        removed = len(entries) - len(kept)
        if removed:
            _save(kept)
            logger.info(f"session_memory: removed {removed} entries matching tokens {tokens}")
        return removed


def get_context_block() -> str:
    """
    Return a compact string summarising the top memory entries.
    Called once at session start and injected into LLM system prompts.
    Returns empty string if no memories exist.
    """
    entries = _load()
    if not entries:
        return ""

    now_ts = datetime.now().timestamp()
    # "Currently working on: ..." is only true for a while; months later it misleads the brain
    current = [e for e in entries if e.get("type") != "context"
               or now_ts - datetime.fromisoformat(e["created_at"]).timestamp() < CONTEXT_FRESH_S]
    ranked = sorted(current, key=lambda e: _score(e, now_ts), reverse=True)
    top = ranked[:_MAX_INJECT]

    # Mark accessed
    ids_accessed = {e["id"] for e in top}
    updated = False
    now_str = datetime.now().isoformat()
    for e in entries:
        if e["id"] in ids_accessed:
            e["last_accessed"] = now_str
            e["access_count"] = e.get("access_count", 1) + 1
            updated = True
    if updated:
        threading.Thread(target=lambda: _save(entries), daemon=True).start()

    if not top:
        return ""

    lines = ["Persistent memory (things NOVA knows about this user across sessions):"]
    for e in top:
        prefix = {
            "preference": "Preference",
            "correction":  "Correction",
            "fact":        "Fact",
            "context":     "Context",
        }.get(e["type"], "Note")
        lines.append(f"- [{prefix}] {e['content']}")

    return "\n".join(lines)


def list_all() -> list[dict]:
    """Return all entries sorted by score (for display in HUD/terminal)."""
    entries = _load()
    now_ts = datetime.now().timestamp()
    return sorted(entries, key=lambda e: _score(e, now_ts), reverse=True)


def detect_and_save(user_text: str, response_text: str = "") -> Optional[str]:
    """
    Heuristic: inspect a user utterance for memory-worthy content and save it.
    Returns the saved entry id or None if nothing was saved.

    Called from commander after each successful ANSWER/PERSONALITY_CHANGE dispatch.
    Non-blocking — fire-and-forget via background thread.
    """
    lower = user_text.lower().strip()

    # Explicit save triggers
    for trigger in _SAVE_TRIGGERS:
        if lower.startswith(trigger) or f" {trigger}" in lower:
            # Extract the meaningful part: strip the trigger phrase
            content = user_text.strip()
            for t in _SAVE_TRIGGERS:
                if content.lower().startswith(t):
                    content = content[len(t):].strip().lstrip(",").strip()
                    break
            if len(content) > 8:
                mem_type = "preference" if any(
                    w in lower for w in ("prefer", "like", "want", "always", "never", "from now on")
                ) else "fact"
                entry_id = remember(content, memory_type=mem_type)
                return entry_id
            return None

    # Correction triggers
    for trigger in _CORRECTION_TRIGGERS:
        if lower.startswith(trigger):
            content = user_text.strip()
            if len(content) > 10:
                entry_id = remember(content, memory_type="correction")
                return entry_id
            return None

    return None


def async_detect_and_save(user_text: str, response_text: str = "") -> None:
    """Non-blocking wrapper around detect_and_save — call from hot path."""
    threading.Thread(
        target=detect_and_save,
        args=(user_text, response_text),
        daemon=True,
        name="session-memory-write",
    ).start()
