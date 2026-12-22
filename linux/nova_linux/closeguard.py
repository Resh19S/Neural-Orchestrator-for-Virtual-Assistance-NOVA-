"""Close-guard: look for save/discard prompts before and after closing anything.

Works on a plain tree of nodes (dicts with 'role', 'name', 'children') so it
can be tested without a desktop. The real AT-SPI adapter produces this shape.
"""

import re
from dataclasses import dataclass, field
from typing import Iterator

_DIALOG_ROLES = {"dialog", "alert", "message dialog", "file chooser"}
_SAVE_WORDS = re.compile(r"\b(save|discard|don'?t save|close without saving|unsaved|changes)\b", re.I)
_BUTTON_WORDS = re.compile(r"^(save(?: as)?|discard|don'?t save|close without saving|cancel)\b", re.I)
_TITLE_MARKS = re.compile(r"^[*•●]|[*•●]$|\(modified\)|\bunsaved\b", re.I)


@dataclass
class GuardFinding:
    kind: str                      # 'save_prompt' | 'unsaved_marker'
    detail: str
    buttons: list[str] = field(default_factory=list)


def _walk(node: dict) -> Iterator[dict]:
    yield node
    for child in node.get("children", []) or []:
        yield from _walk(child)


def find_unsaved(tree: dict) -> list[GuardFinding]:
    """Return findings that mean closing now could lose work."""
    findings: list[GuardFinding] = []
    for node in _walk(tree):
        role = str(node.get("role", "")).lower()
        name = str(node.get("name", ""))
        if role in _DIALOG_ROLES:
            buttons = [str(c.get("name", "")) for c in _walk(node)
                       if str(c.get("role", "")).lower() in ("push button", "button")]
            if _SAVE_WORDS.search(name) or any(_BUTTON_WORDS.match(b) for b in buttons):
                findings.append(GuardFinding("save_prompt", name or "dialog", buttons))
        elif role in ("frame", "window") and _TITLE_MARKS.search(name):
            findings.append(GuardFinding("unsaved_marker", name))
    return findings


def safe_to_close(tree: dict) -> bool:
    """True when no unsaved-work signal is visible."""
    return not find_unsaved(tree)
