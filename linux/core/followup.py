"""
"Also ..." : carry the last order over to the next thing.

    delete internship workspace → "also chill"      = delete chill workspace
    close discord               → "and opera too"   = close opera

Thread remembers the last order (verb and kind of thing) and the kind talked about
last. It only rewrites the sentence; routing and the safety questions stay the same.
"""

import re
import time
from typing import Callable, Optional

TOPIC_S = 10 * 60
_VERB = re.compile(r"^(delete|remove|open|close|launch|run|load|start)\b", re.I)
_KIND = re.compile(r"\b(protocol|workspace|folder|file)s?\b", re.I)
_ROUTINES = ("protocol", "workspace")
_FRONT = re.compile(r"^(?:(?:and|also|plus|oh|then|same\s+(?:for|with))[\s,]+)+(?:the\s+|my\s+)?(?P<x>.+?)(?:[\s,]+(?:too|also|as\s+well))?[.!]*$", re.I)
_BACK = re.compile(r"^(?:the\s+|my\s+)?(?P<x>.+?)[\s,]+(?:too|also|as\s+well)[.!]*$", re.I)
_NOT_A_NAME = re.compile(r"^(?:what|who|why|how|when|where|which|is|are|do|does|did|can|could|would|will|should|i|i'?m|you|it|that|this|"
                         r"he|she|we|they|there|tell|yes|no|not|thanks?|me)\b", re.I)


def names(text: str) -> list[str]:
    """"chill, the dev and gaming" → [chill, dev, gaming]."""
    parts = re.split(r"\s*(?:,|&|\band\b)\s*", text, flags=re.I)
    return [n for p in parts if (n := re.sub(r"^(?:also|the|my)\s+", "", p.strip(), flags=re.I))]


class Thread:
    """What the conversation is about right now."""

    def __init__(self):
        self.verb, self.kind = "", ""       # the last turn's order
        self._topic, self._at = "", 0.0

    def note(self, said: str, answer: str) -> None:
        """After each turn: remember its order and what it was about."""
        verb = _VERB.match(said)
        kind = _KIND.search(said) or _KIND.search(answer if verb or not said else answer[:80])
        self.verb = verb.group(1).lower() if verb else ""
        self.kind = kind.group(1).lower() if kind else ""
        if kind:
            self._topic, self._at = self.kind, time.monotonic()

    @property
    def topic(self) -> str:
        """protocol, workspace, folder, file, or "" when nothing recent."""
        return self._topic if time.monotonic() - self._at < TOPIC_S else ""

    def carry(self, text: str, known: Callable[[str], bool]) -> Optional[str]:
        """
        "also chill" → "delete chill workspace", or None if this is not a continuation.
        known(name): something NOVA can open, close or run.
        """
        m = _FRONT.match(text.strip()) or _BACK.match(text.strip())
        if not m or not self.verb:
            return None
        x = m.group("x")
        if len(x.split()) > 8 or _VERB.match(x) or _NOT_A_NAME.match(x):
            return None
        own = _KIND.search(x)               # "also the rest protocol" names its own kind
        x = re.sub(r"\s+one$", "", x, flags=re.I)
        if self.verb in ("delete", "remove"):
            if self.kind in _ROUTINES and not own:
                return f"{self.verb} {x} {self.kind}"
            return f"{self.verb} {x}" if own or all(re.search(r"\.\w{1,5}$", n) for n in names(x)) else None
        if not own and not all(known(n) for n in names(x)):
            return None
        return f"{self.verb} {x}" + (f" {self.kind}" if self.kind in _ROUTINES and not own else "")
