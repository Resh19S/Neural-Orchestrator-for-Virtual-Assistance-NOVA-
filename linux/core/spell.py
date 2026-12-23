"""
Typo tolerance for hurried typing and Whisper slips — local, no model call.

Two entry points:
  fix_name(kind, name)  — snap an entity name ("discrod", "mornign") to the
                          closest thing NOVA knows of that kind (apps, places,
                          protocols, workspaces, saved URLs). Exact names and
                          unknown names pass through unchanged.
  fix_words(text)       — correct misspelled command words ("set volme to 30")
                          so the regex layer can be retried before the LLM.

Matching is Damerau-Levenshtein (adjacent swaps count as one edit): at most
1 edit for words up to 7 letters, 2 for longer ones, and the best match must
be unique. Words of 1-2 letters are never touched.
"""
import logging
import re
import time
from typing import Iterable, Optional

logger = logging.getLogger(__name__)

# Words that appear in commands; misspellings of these are corrected in fix_words.
_KEYWORDS = {
    "volume", "folder", "folders", "file", "files", "screenshot", "screen", "protocol",
    "protocols", "workspace", "workspaces", "clipboard", "youtube", "google", "images",
    "pictures", "desktop", "downloads", "documents", "music", "videos", "home", "minimize",
    "windows", "everything", "research", "search", "news", "browser", "terminal", "settings",
    "computer", "restart", "shutdown", "screen", "copy", "paste", "clear", "delete", "create",
    "open", "close", "launch", "start", "play", "show", "list", "find", "take", "lower",
    "raise", "mute", "unmute", "percent", "mode", "latest", "headlines", "inside", "called",
    "named", "remember", "forget", "memory", "memories",
}

_DICT_PATH = "/usr/share/dict/words"
_dictionary: Optional[set[str]] = None


def is_word(word: str) -> bool:
    """True if word is in the system word list (empty list if it is missing)."""
    global _dictionary
    if _dictionary is None:
        try:
            with open(_DICT_PATH, encoding="utf-8", errors="ignore") as f:
                _dictionary = {line.strip().lower() for line in f}
        except OSError:
            logger.warning(f"⚠️  {_DICT_PATH} missing — typo fixing can't tell real words apart")
            _dictionary = set()
    return word.lower() in _dictionary


_TTL = 30.0  # seconds before the name lists are rebuilt (cheap, but not free)
_cache: dict[str, tuple[float, set[str]]] = {}


def distance(a: str, b: str, limit: int = 3) -> int:
    """Damerau-Levenshtein (optimal string alignment) distance, capped at limit+1."""
    if abs(len(a) - len(b)) > limit:
        return limit + 1
    prev2: list[int] = []
    prev = list(range(len(b) + 1))
    for i in range(1, len(a) + 1):
        cur = [i] + [0] * len(b)
        for j in range(1, len(b) + 1):
            cost = 0 if a[i - 1] == b[j - 1] else 1
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + cost)
            if i > 1 and j > 1 and a[i - 1] == b[j - 2] and a[i - 2] == b[j - 1]:
                cur[j] = min(cur[j], prev2[j - 2] + 1)
        prev2, prev = prev, cur
    return prev[-1]


def _allowed(word: str) -> int:
    """Edits allowed for a word of this length."""
    if len(word) < 3:
        return 0
    return 1 if len(word) <= 7 else 2


def closest(word: str, candidates: Iterable[str]) -> Optional[str]:
    """Unique closest candidate within the allowed edits, or None."""
    word = word.lower()
    limit = _allowed(word)
    if not limit:
        return None
    best, best_d, tie = None, limit + 1, False
    for cand in candidates:
        if abs(len(cand) - len(word)) > limit:
            continue
        d = distance(word, cand, limit)
        if d > limit:
            continue
        if d < best_d:
            best, best_d, tie = cand, d, False
        elif d == best_d and cand != best:
            # Tie-breaks: keeps the first letter (rarely mistyped), then is a real word
            # (a learned misspelling like "downlaods" loses to "downloads")
            for prefer in (lambda c: c[0] == word[0], lambda c: all(is_word(p) for p in c.split())):
                a, b = prefer(cand), prefer(best)
                if a != b:
                    best, tie = (cand if a else best), False
                    break
            else:
                tie = True
    return None if tie or best_d > limit else best


# ── vocabularies ──────────────────────────────────────────────────────────────

def _safe(fn) -> set[str]:
    """Call a vocabulary source; a failing source contributes nothing."""
    try:
        return {str(x).lower().strip() for x in (fn() or []) if str(x).strip()}
    except Exception as e:
        logger.debug(f"spell vocabulary source failed: {e}")
        return set()


def _apps() -> set[str]:
    from system_control import apps, desktop_entries
    from core import app_memory
    names = set(apps.APP_REGISTRY) | set(apps._CUSTOM_REGISTRY) | set(app_memory.all_learned())
    for app in desktop_entries.all_apps().values():
        names.add(app.name.lower())
        names.add(app.id.split(".")[-1].lower().replace("-", " "))
    return names


def _places() -> set[str]:
    from system_control import file_manager
    from core import location_memory
    return set(file_manager._LOCATION_ALIASES) | set(location_memory._load())


def _protocols() -> set[str]:
    from core import protocol_manager
    return set(protocol_manager.list_protocols())


def _workspaces() -> set[str]:
    from core import workspace_manager
    return set(workspace_manager._load())


def _urls() -> set[str]:
    from core import quick_urls
    return set(quick_urls._load())


_SOURCES = {"app": _apps, "place": _places, "protocol": _protocols,
            "workspace": _workspaces, "url": _urls}


def vocab(kind: str) -> set[str]:
    """Known names of one kind ("app", "place", ...), cached for a few seconds."""
    hit = _cache.get(kind)
    if hit and time.time() - hit[0] < _TTL:
        return hit[1]
    names = _safe(_SOURCES[kind])
    _cache[kind] = (time.time(), names)
    return names


def fix_name(kinds: str | tuple[str, ...], name: str) -> str:
    """
    Snap a spoken/typed entity name to a known one. Tries the whole name first
    ("vscod" → "vscode"), then word by word ("opera gxx" → "opera gx").
    Leading "my"/"the" is dropped for matching only.
    """
    if not name or "/" in name or "\\" in name:
        return name
    kinds = (kinds,) if isinstance(kinds, str) else kinds
    names = set().union(*(vocab(k) for k in kinds))
    raw = name.strip()
    core_name = re.sub(r"^(?:my|the)\s+", "", raw.lower()).strip()
    if not core_name or core_name in names:
        return raw
    whole = closest(core_name, names)
    if whole:
        logger.info(f"🔤 '{raw}' → '{whole}'")
        return whole
    words = {w for n in names for w in n.split()}
    fixed = [w if w in words or not (c := closest(w, words)) else c for w in core_name.split()]
    joined = " ".join(fixed)
    if joined != core_name and joined in names:
        logger.info(f"🔤 '{raw}' → '{joined}'")
        return joined
    return raw


def fix_words(text: str) -> str:
    """Correct misspelled command words and known names inside a whole command."""
    known = set(_KEYWORDS)
    for kind in _SOURCES:
        known |= {w for n in vocab(kind) for w in n.split()}
    out = []
    for tok in text.split():
        w = tok.lower()
        if w in known or not w.isalpha() or is_word(w):
            out.append(tok)
            continue
        out.append(closest(w, known) or tok)
    return " ".join(out)
