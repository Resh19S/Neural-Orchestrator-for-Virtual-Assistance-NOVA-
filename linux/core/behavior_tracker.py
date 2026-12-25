"""
Behavior Tracker
Learns the user's habits across sessions and surfaces proactive suggestions.

Tracks:
  - Which apps are opened and how often
  - Which apps are opened together in the same session (co-occurrence)
  - Session start actions (first N actions after NOVA fires up)

Suggestion logic:
  - On greeting, if there's a consistent startup pattern (apps opened in
    the first few minutes of >= MIN_SESSIONS sessions), suggest it.
"""

import json
import logging
import time
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

_DATA_FILE = Path(__file__).parent.parent / "data" / "usage_history.json"

# Minimum sessions an app combo must appear in before it's suggested
MIN_SESSIONS = 3
# How many minutes from session start counts as a "startup action"
STARTUP_WINDOW_MINUTES = 5
# Max apps to suggest at once
MAX_SUGGESTIONS = 4


def _load() -> dict:
    if _DATA_FILE.exists():
        try:
            return json.loads(_DATA_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {"sessions": []}


def _save(data: dict) -> None:
    try:
        _DATA_FILE.parent.mkdir(parents=True, exist_ok=True)
        _DATA_FILE.write_text(json.dumps(data, indent=2), encoding="utf-8")
    except Exception as e:
        logger.error(f"BehaviorTracker: failed to save: {e}")


class BehaviorTracker:
    """
    Tracks actions per session and learns startup patterns.
    One instance lives for the duration of a NOVA session.
    """

    def __init__(self):
        self._session_start = time.time()
        self._session_actions: list[dict] = []  # actions recorded this session
        self._data = _load()

    def record(self, action: str, params: dict) -> None:
        """
        Record an action. Call this after every successful dispatch.

        Args:
            action: Action name e.g. "OPEN_APP", "SEARCH_GOOGLE"
            params: Parameters dict e.g. {"app": "vscode"}
        """
        elapsed_minutes = (time.time() - self._session_start) / 60
        self._session_actions.append({
            "action": action,
            "params": params,
            "elapsed_minutes": round(elapsed_minutes, 2),
        })

    def get_startup_suggestion(self) -> Optional[list[dict]]:
        """
        Analyze past sessions and return a list of suggested startup actions
        if a consistent pattern exists, or None if no pattern is found.

        Returns:
            List of action dicts [{"action": ..., "params": ...}, ...] or None.
        """
        sessions = self._data.get("sessions", [])
        if len(sessions) < MIN_SESSIONS:
            return None

        # Collect startup actions from past sessions
        # A startup action = happened within STARTUP_WINDOW_MINUTES of session start
        startup_sequences: list[list[tuple]] = []
        for session in sessions[-20:]:  # only look at last 20 sessions
            startup = []
            for entry in session.get("actions", []):
                if entry.get("elapsed_minutes", 999) <= STARTUP_WINDOW_MINUTES:
                    action = entry.get("action")
                    params = entry.get("params", {})
                    # Only track app opens and searches as meaningful startup signals
                    if action in ("OPEN_APP", "OPEN_FOLDER", "SEARCH_GOOGLE", "OPEN_YOUTUBE", "OPEN_URL"):
                        startup.append((action, json.dumps(params, sort_keys=True)))
            if startup:
                startup_sequences.append(startup)

        if len(startup_sequences) < MIN_SESSIONS:
            return None

        # Count how often each (action, params) pair appears in startup sequences
        item_counts: Counter = Counter()
        for seq in startup_sequences:
            for item in set(seq):  # dedupe within session
                item_counts[item] += 1

        # Keep items that appear in at least MIN_SESSIONS sessions
        frequent = [
            item for item, count in item_counts.items()
            if count >= MIN_SESSIONS
        ]

        if not frequent:
            return None

        # Sort by frequency descending, cap at MAX_SUGGESTIONS
        frequent.sort(key=lambda x: item_counts[x], reverse=True)
        frequent = frequent[:MAX_SUGGESTIONS]

        # Reconstruct as action dicts
        suggestions = []
        for action, params_json in frequent:
            suggestions.append({
                "action": action,
                "params": json.loads(params_json),
                "parameters": json.loads(params_json),  # the key Commander._dispatch reads
            })

        return suggestions if suggestions else None

    def clear_startup_history(self) -> None:
        """Wipe all recorded sessions so the startup suggestion resets."""
        self._data["sessions"] = []
        _save(self._data)
        logger.info("BehaviorTracker: startup history cleared")

    def save_session(self) -> None:
        """Persist this session's actions to disk. Call on NOVA shutdown."""
        if not self._session_actions:
            return

        session_record = {
            "date": datetime.now().isoformat(timespec="minutes"),
            "actions": self._session_actions,
        }

        self._data.setdefault("sessions", []).append(session_record)

        # Keep only last 50 sessions to avoid unbounded growth
        self._data["sessions"] = self._data["sessions"][-50:]

        _save(self._data)
        logger.info(f"BehaviorTracker: saved session with {len(self._session_actions)} actions")


def format_suggestion_prompt(suggestions: list[dict]) -> str:
    """
    Build a human-readable description of the suggested actions for TTS/display.
    e.g. "open VS Code, open File Explorer, and search Google"
    """
    labels = []
    for s in suggestions:
        action = s["action"]
        params = s["params"]
        if action == "OPEN_APP":
            labels.append(params.get("app", "an app").title())
        elif action == "OPEN_FOLDER":
            labels.append(f"open {params.get('path', 'a folder')}")
        elif action == "SEARCH_GOOGLE":
            labels.append(f"search for {params.get('query', 'something')[:30]}")
        elif action == "OPEN_YOUTUBE":
            q = params.get("query", "")
            labels.append(f"open YouTube{' and search ' + q[:20] if q else ''}")
        elif action == "OPEN_URL":
            labels.append(f"open {params.get('url', 'a page')[:30]}")

    if not labels:
        return ""
    if len(labels) == 1:
        return labels[0]
    return ", ".join(labels[:-1]) + f", and {labels[-1]}"
