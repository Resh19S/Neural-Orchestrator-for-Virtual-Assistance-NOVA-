"""
Context Manager
Stores recent command history to give the LLM context for follow-up commands.
"""

import logging
import re
from collections import deque
from dataclasses import dataclass
from datetime import datetime
from typing import List

logger = logging.getLogger(__name__)


@dataclass
class ContextEntry:
    command_text: str
    action: str
    result_message: str
    timestamp: str  # ISO format string


class ContextManager:
    """
    Maintains a rolling window of recent commands for LLM context injection.
    Pure data — no I/O or side effects.
    """

    def __init__(self, max_history: int = 5):
        """
        Args:
            max_history: Maximum number of commands to remember.
        """
        self._history: deque = deque(maxlen=max_history)

    def add_command(self, text: str, action: str, result: str) -> None:
        """
        Record a completed command into history.

        Args:
            text: What the user said.
            action: The action that was taken (e.g. "OPEN_APP").
            result: "ok" or "failed" or a short description.
        """
        entry = ContextEntry(
            command_text=text,
            action=action,
            result_message=result,
            timestamp=datetime.now().isoformat(timespec="seconds"),
        )
        self._history.append(entry)
        logger.debug(f"Context updated: {action} → {result}")

    def get_context_string(self) -> str:
        """
        Return formatted history string for Gemini prompt injection.

        Format:
            [1] User said: "open chrome" → Action: OPEN_APP → ok
            [2] User said: "search cats" → Action: SEARCH_GOOGLE → ok

        Returns empty string if no history.
        """
        if not self._history:
            return ""

        lines = []
        for i, entry in enumerate(self._history, start=1):
            lines.append(
                f'[{i}] User said: "{entry.command_text}" '
                f"→ Action: {entry.action} → {entry.result_message}"
            )
        return "\n".join(lines)

    def get_last_subject(self) -> str:
        """
        Extract the meaningful subject (topic/name/query) from the most recent
        command. Used for pronoun resolution — "research on it", "tell me more
        about that", "open it" all need to know what "it" refers to.

        Strips the action verb and returns the noun phrase. Examples:
          "search quantum computing"       → "quantum computing"
          "open projects folder"           → "projects"
          "research desmodromic engines"   → "desmodromic engines"
          "play jazz on youtube"           → "jazz"
          "what is photosynthesis"         → "photosynthesis"
        """
        if not self._history:
            return ""

        last = list(self._history)[-1]
        text = last.command_text.strip().lower()

        # Strip leading action verbs to get the subject
        verb_prefixes = re.compile(
            r"^(?:search(?:\s+for)?|google|look\s+up|research|open|launch|play(?:\s+on\s+youtube)?|"
            r"find(?:\s+out)?(?:\s+about)?|tell\s+me\s+about|what\s+is|what(?:'s|\s+are)|"
            r"show\s+me|get\s+me|read\s+about|learn\s+about|study|investigate|"
            r"look\s+into|go\s+to|navigate\s+to|create|make|delete|close)\s+",
            re.IGNORECASE,
        )
        subject = verb_prefixes.sub("", text).strip()

        # Strip trailing noise ("folder", "on youtube", "on google", "please")
        subject = re.sub(
            r"\s+(?:folder|file|directory|on\s+(?:youtube|google|spotify)|please|now)\s*$",
            "", subject, flags=re.IGNORECASE,
        ).strip()

        return subject

    def get_recent(self, n: int = 3) -> List[ContextEntry]:
        """Return last n entries (or all if fewer than n)."""
        history_list = list(self._history)
        return history_list[-n:]

    def clear(self) -> None:
        """Wipe all history."""
        self._history.clear()
        logger.debug("Context cleared")

    def __len__(self) -> int:
        return len(self._history)
