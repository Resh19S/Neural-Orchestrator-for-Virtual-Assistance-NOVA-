"""
Intent Matcher
Embedding-based fuzzy intent classifier that sits between the regex layer and
the LLM fallback. Handles typos, synonyms, missing apostrophes, alternate word
order, and paraphrases that rigid regex patterns miss.

Pipeline position:
  regex (_try_local_match) → [this module] → LLM (get_intents)

At startup: loads all-MiniLM-L6-v2 (~90MB), encodes anchor phrases once.
At query time: encodes input (~3-8ms), cosine-sims against anchors, returns
best match above threshold or None to fall through to LLM.

Actions that need parameter extraction (app name, folder name, query text)
return the action + a raw_text field so commander can run a lightweight
secondary regex pass for the actual value.
"""

import logging
import threading
from typing import Optional

try:
    import numpy as np  # only needed by the (unused on Linux) embedding matcher
except ImportError:
    np = None

logger = logging.getLogger(__name__)

# Minimum cosine similarity to accept a match (0–1).
# Below this → fall through to LLM.
_THRESHOLD = 0.52

# ---------------------------------------------------------------------------
# Anchor phrases — canonical examples for each action.
# Each entry: (action, params_or_sentinel, phrase)
#
# Sentinel values for params:
#   "__extract__"  — commander must extract params from raw text (has a target noun)
#   "__text__"     — whole input text becomes the primary param (query/topic)
#   {}             — no params needed
# ---------------------------------------------------------------------------
_ANCHORS: list[tuple[str, object, str]] = [
    # ── App control ──────────────────────────────────────────────────────────
    ("OPEN_APP",          "__extract__", "open chrome"),
    ("OPEN_APP",          "__extract__", "launch spotify"),
    ("OPEN_APP",          "__extract__", "start discord"),
    ("OPEN_APP",          "__extract__", "run notepad"),
    ("OPEN_APP",          "__extract__", "open up calculator"),
    ("CLOSE_APP",         "__extract__", "close chrome"),
    ("CLOSE_APP",         "__extract__", "quit spotify"),
    ("CLOSE_APP",         "__extract__", "kill discord"),
    ("CLOSE_APP",         "__extract__", "exit notepad"),
    ("CLOSE_APP",         "__extract__", "shut chrome"),
    ("CLOSE_APP",         "__extract__", "terminate spotify"),
    ("CLOSE_APP",         "__extract__", "stop discord"),
    ("OPEN_IN_VSCODE",    "__extract__", "open nova in vscode"),
    ("OPEN_IN_VSCODE",    "__extract__", "open project in vs code"),
    ("OPEN_IN_VSCODE",    "__extract__", "edit nova with code"),

    # ── Folder / file ────────────────────────────────────────────────────────
    ("OPEN_FOLDER",       "__extract__", "open the downloads folder"),
    ("OPEN_FOLDER",       "__extract__", "go to my projects folder"),
    ("OPEN_FOLDER",       "__extract__", "show me my desktop"),
    ("OPEN_FOLDER",       "__extract__", "navigate to documents"),
    ("FIND_FOLDER",       "__extract__", "where is my internship folder"),
    ("FIND_FOLDER",       "__extract__", "find the games folder"),
    ("FIND_FOLDER",       "__extract__", "do you know where nova is"),
    ("CREATE_FOLDER",     "__extract__", "create a folder called projects"),
    ("CREATE_FOLDER",     "__extract__", "make a new folder named notes"),
    ("CREATE_FILE",       "__extract__", "create a file called readme"),
    ("CREATE_FILE",       "__extract__", "make a new text file named todo"),
    ("DELETE",            "__extract__", "delete the old folder"),
    ("DELETE",            "__extract__", "remove that file"),
    ("MOVE_FILE",         "__extract__", "move the file to downloads"),
    ("OPEN_FILE",         "__extract__", "open the readme file"),
    ("LIST_FILES",        "__extract__", "list the files in projects"),
    ("LIST_FILES",        "__extract__", "show files in my downloads"),

    # ── Browser / search ─────────────────────────────────────────────────────
    ("SEARCH_GOOGLE",     "__text__",    "search for python tutorials"),
    ("SEARCH_GOOGLE",     "__text__",    "search pytorch"),
    ("SEARCH_GOOGLE",     "__text__",    "google the latest news"),
    ("SEARCH_GOOGLE",     "__text__",    "look up machine learning"),
    ("SEARCH_GOOGLE",     "__text__",    "find information about climate change"),
    ("SEARCH_GOOGLE",     "__text__",    "google search something"),
    ("SEARCH_GOOGLE",     "__text__",    "search the web"),
    ("SEARCH_GOOGLE",     "__text__",    "search the web for react tutorials"),
    ("OPEN_YOUTUBE",      "__text__",    "play lo-fi music on youtube"),
    ("OPEN_YOUTUBE",      "__text__",    "play some chill beats"),
    ("OPEN_YOUTUBE",      "__text__",    "youtube cats videos"),
    ("OPEN_YOUTUBE",      "__text__",    "open youtube"),
    ("OPEN_URL_SHORTCUT", "__extract__", "open github"),
    ("OPEN_URL_SHORTCUT", "__extract__", "go to perplexity"),
    ("OPEN_URL_SHORTCUT", "__extract__", "navigate to claude"),
    ("OPEN_URL_SHORTCUT", "__extract__", "open my github profile"),
    ("OPEN_URL_SHORTCUT", "__extract__", "open my dev server"),
    ("SEARCH_IMAGES",     "__text__",    "show me images of sunset"),
    ("SEARCH_IMAGES",     "__text__",    "search images of cats"),
    ("SEARCH_IMAGES",     "__text__",    "find pictures of mountains"),

    # ── Screen / vision ──────────────────────────────────────────────────────
    ("READ_SCREEN",       {},            "whats on my screen"),
    ("READ_SCREEN",       {},            "what is on the screen"),
    ("READ_SCREEN",       {},            "read my screen"),
    ("READ_SCREEN",       {},            "look at my screen"),
    ("READ_SCREEN",       {},            "what can you see"),
    ("READ_SCREEN",       {},            "use vision"),
    ("READ_SCREEN",       {},            "tell me what you see"),
    ("READ_SCREEN",       {},            "describe what is on screen"),
    ("READ_SCREEN",       {},            "scan my screen"),
    ("READ_SCREEN",       {},            "what does it say"),
    ("READ_SCREEN",       {},            "read the page"),

    # ── System control ───────────────────────────────────────────────────────
    ("SCREENSHOT",        {},            "take a screenshot"),
    ("SCREENSHOT",        {},            "capture my screen"),
    ("SCREENSHOT",        {},            "screenshot"),
    ("SET_VOLUME",        "__extract__", "set volume to 50"),
    ("SET_VOLUME",        "__extract__", "volume 70"),
    ("SET_VOLUME",        "__extract__", "turn volume up to 80"),
    ("LOCK",              {},            "lock the computer"),
    ("LOCK",              {},            "lock screen"),
    ("LOCK",              {},            "lock my pc"),
    ("SHUTDOWN",          {},            "shut down the computer"),
    ("SHUTDOWN",          {},            "power off"),
    ("SHUTDOWN",          {},            "turn off my pc"),
    ("RESTART",           {},            "restart the computer"),
    ("RESTART",           {},            "reboot my pc"),
    ("MINIMIZE_ALL",      {},            "minimize all windows"),
    ("MINIMIZE_ALL",      {},            "show the desktop"),

    # ── Clipboard ────────────────────────────────────────────────────────────
    ("CLIPBOARD_READ",    {},            "read my clipboard"),
    ("CLIPBOARD_READ",    {},            "what is in my clipboard"),
    ("CLIPBOARD_WRITE",   "__extract__", "copy hello world to clipboard"),
    ("CLIPBOARD_PASTE",   {},            "paste clipboard"),
    ("CLIPBOARD_CLEAR",   {},            "clear my clipboard"),

    # ── Research / answer ────────────────────────────────────────────────────
    ("RESEARCH",          "__text__",    "research quantum computing"),
    ("RESEARCH",          "__text__",    "look into machine learning"),
    ("RESEARCH",          "__text__",    "gather information about climate change"),
    ("RESEARCH",          "__text__",    "do research on neural networks"),
    ("RESEARCH",          "__text__",    "investigate the history of python"),

    # ── News ─────────────────────────────────────────────────────────────────
    ("READ_NEWS",         "__extract__", "tell me the tech news"),
    ("READ_NEWS",         "__extract__", "any latest headlines"),
    ("READ_NEWS",         "__extract__", "what is happening in the world"),
    ("READ_NEWS",         "__extract__", "get me the news"),
    ("READ_NEWS",         "__extract__", "latest AI news"),

    # ── Protocols ────────────────────────────────────────────────────────────
    ("EXECUTE_PROTOCOL",  "__extract__", "run the work protocol"),
    ("EXECUTE_PROTOCOL",  "__extract__", "execute morning protocol"),
    ("EXECUTE_PROTOCOL",  "__extract__", "activate rest mode"),
    ("SAVE_PROTOCOL",     "__extract__", "save that as a protocol called morning"),
    ("LIST_PROTOCOLS",    {},            "list my protocols"),
    ("LIST_PROTOCOLS",    {},            "show all protocols"),
    ("LIST_PROTOCOLS",    {},            "what protocols do I have"),

    # ── Workspace ────────────────────────────────────────────────────────────
    ("WORKSPACE_LOAD",    "__extract__", "load my dev workspace"),
    ("WORKSPACE_LOAD",    "__extract__", "open chill setup"),
    ("WORKSPACE_SAVE",    "__extract__", "save current state as dev"),
    ("WORKSPACE_SAVE",    "__extract__", "save workspace as gaming"),

    # ── Memory / URLs ────────────────────────────────────────────────────────
    ("SAVE_URL",          "__extract__", "save github as a quick url"),
    ("SAVE_URL",          "__extract__", "remember this url as perplexity"),
    ("URL_OP",            "__extract__", "delete the github url"),
    ("URL_OP",            "__extract__", "list my saved urls"),

    # ── Mode ─────────────────────────────────────────────────────────────────
    ("SET_MODE",          "__extract__", "switch to convo mode"),
    ("SET_MODE",          "__extract__", "enable search mode"),
    ("SET_MODE",          "__extract__", "go back to auto mode"),

    # ── Session ──────────────────────────────────────────────────────────────
    ("END_SESSION",       {},            "thanks bye"),
    ("END_SESSION",       {},            "stop listening"),
    ("END_SESSION",       {},            "go to sleep"),
    ("END_SESSION",       {},            "goodbye"),
]


class IntentMatcher:
    """
    Loads sentence-transformers at startup, encodes anchor phrases, and
    provides fast fuzzy intent matching at query time.
    """

    def __init__(self, threshold: float = _THRESHOLD):
        self._threshold = threshold
        self._model = None
        self._anchor_embeddings: Optional[np.ndarray] = None
        self._anchors = _ANCHORS
        self._ready = False
        self._lock = threading.Lock()

    def warmup(self) -> None:
        """Load model and encode anchors. Call from a background thread at startup."""
        try:
            from sentence_transformers import SentenceTransformer
            logger.info("IntentMatcher: loading all-MiniLM-L6-v2...")
            model = SentenceTransformer("all-MiniLM-L6-v2")
            phrases = [a[2] for a in self._anchors]
            embeddings = model.encode(phrases, convert_to_numpy=True, normalize_embeddings=True)
            with self._lock:
                self._model = model
                self._anchor_embeddings = embeddings
                self._ready = True
            logger.info(f"IntentMatcher: ready — {len(phrases)} anchors encoded")
        except Exception as e:
            logger.warning(f"IntentMatcher: failed to load, will skip fuzzy matching — {e}")

    def match(self, text: str) -> Optional[dict]:
        """
        Try to match text against anchor phrases.

        Returns an intent dict (same shape as _try_local_match) or None if:
        - model not ready
        - text too long (conversational sentence, not a command)
        - best similarity below threshold
        - matched action is ANSWER (those must go to LLM for content)
        """
        # Fuzzy matcher is designed for short commands and typo variants.
        # Long sentences (>60 chars) are conversational — a fragment inside
        # them may accidentally score ~0.5 against an anchor, causing the
        # whole sentence to be passed as a parameter. Let rich_parse/LLM handle.
        if len(text) > 60:
            return None

        with self._lock:
            if not self._ready:
                return None
            model = self._model
            embeddings = self._anchor_embeddings

        try:
            vec = model.encode([text], convert_to_numpy=True, normalize_embeddings=True)
            sims = (embeddings @ vec.T).flatten()
            best_idx = int(np.argmax(sims))
            best_sim = float(sims[best_idx])

            logger.debug(f"IntentMatcher: best={self._anchors[best_idx][0]} sim={best_sim:.3f} ← '{text}'")

            if best_sim < self._threshold:
                return None

            action, params_hint, anchor_phrase = self._anchors[best_idx]

            # ANSWER must always go to LLM — no local anchor can fill the response
            if action == "ANSWER":
                return None

            if params_hint == "{}":
                params = {}
            elif params_hint == "__text__":
                # Whole input is the payload — strip common verb prefixes
                params = {"query": _strip_verb_prefix(text), "topic": _strip_verb_prefix(text)}
            else:
                # __extract__ — commander's secondary regex will pull the real value;
                # pass raw text so it has something to work with
                params = {"_raw": text}

            logger.debug(f"IntentMatcher: matched {action} (sim={best_sim:.3f}) ← '{text}'")
            return {
                "action": action,
                "parameters": params,
                "needs_response": False,
                "response_text": "",
                "_fuzzy": True,
                "_confidence": best_sim,
            }

        except Exception as e:
            logger.warning(f"IntentMatcher.match error: {e}")
            return None


def _strip_verb_prefix(text: str) -> str:
    """
    Remove common leading verb phrases so the payload is just the subject.
    e.g. "search for python tutorials" → "python tutorials"
         "research quantum computing"  → "quantum computing"
         "play some lo-fi"             → "some lo-fi"
    """
    import re
    prefixes = re.compile(
        r"^(?:search(?:\s+(?:for|google|the\s+web))?(?:\s+for)?|"
        r"google|look\s+up|research|investigate|study|"
        r"look\s+into|find\s+(?:out\s+)?(?:everything\s+)?about|"
        r"gather\s+(?:info|information|data)\s+(?:on|about)|"
        r"do\s+(?:some\s+)?research\s+on|"
        r"play(?:\s+some)?|youtube|"
        r"find\s+(?:information\s+)?about)\s+",
        re.IGNORECASE,
    )
    return prefixes.sub("", text).strip()


# Module-level singleton — created at import, warmed up by commander
_matcher: Optional[IntentMatcher] = None


def get_matcher() -> IntentMatcher:
    global _matcher
    if _matcher is None:
        _matcher = IntentMatcher()
    return _matcher
