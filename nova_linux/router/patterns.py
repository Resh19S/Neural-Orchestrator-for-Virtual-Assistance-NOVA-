"""Fast pattern tier: common commands matched by regex, before any model is called.

Written fresh for Linux; the old Windows pattern table was used only as a
reference for which phrasings people actually say.
"""

import re
from typing import Callable, Optional

from nova_linux.types import Action

_POLITE = re.compile(
    r"^(?:(?:hey\s+)?nova[\s,]+)?(?:(?:can|could|would|will)\s+you\s+)?(?:please\s+)?", re.I
)
_TRAIL = re.compile(r"[\s,.!?]*(?:please|thanks|thank you)?[\s,.!?]*$", re.I)

_ONES = {w: i for i, w in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen "
    "fourteen fifteen sixteen seventeen eighteen nineteen".split())}
_TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50,
         "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90}


def normalize(text: str) -> str:
    """Strip politeness wrappers and trailing punctuation."""
    stripped = _POLITE.sub("", text.strip())
    stripped = _TRAIL.sub("", stripped).strip()
    # "thanks" alone is a command, not politeness: keep it if stripping empties the text.
    return stripped or text.strip().strip(" ,.!?")


def parse_number(token: str) -> Optional[int]:
    """Parse '50', 'fifty', 'forty five', 'a hundred' (0-100) into an int."""
    token = token.strip().lower().replace("-", " ")
    if token.isdigit():
        return int(token)
    if token in ("hundred", "a hundred", "one hundred"):
        return 100
    parts = token.split()
    if len(parts) == 1:
        return _ONES.get(parts[0]) if parts[0] in _ONES else _TENS.get(parts[0])
    if len(parts) == 2 and parts[0] in _TENS and parts[1] in _ONES and _ONES[parts[1]] < 10:
        return _TENS[parts[0]] + _ONES[parts[1]]
    return None


_NUM = r"(\d{1,3}|[a-z]+(?:[\s-][a-z]+)?)"
_Pattern = tuple[re.Pattern, str, Callable[[re.Match], Optional[dict]]]


def _vol_set(m: re.Match) -> Optional[dict]:
    n = parse_number(m.group(1))
    return None if n is None or not 0 <= n <= 100 else {"level": n}


def _build() -> list[_Pattern]:
    p: list[_Pattern] = []

    def add(rx: str, name: str, ex: Callable[[re.Match], Optional[dict]] = lambda m: {}):
        p.append((re.compile(rx + r"$", re.I), name, ex))

    add(r"(?:thanks|thank you|bye|goodbye|go to sleep|that'?s all|never ?mind|cancel)", "end_session")
    add(r"(?:un)?mute(?: the)?(?: volume| sound| audio)?", "volume_mute",
        lambda m: {"muted": not m.group(0).lower().startswith("un")})
    add(r"(?:set|change|make|put)(?: the)? (?:volume|sound)(?: level)?(?: to| at)? " + _NUM + r"(?: percent|%)?",
        "volume_set", _vol_set)
    add(r"(?:volume|sound) " + _NUM + r"(?: percent|%)?", "volume_set", _vol_set)
    add(r"(?:turn )?(?:the )?(?:volume|sound) (up|down)(?: a (?:bit|little))?", "volume_change",
        lambda m: {"delta": 10 if m.group(1).lower() == "up" else -10})
    add(r"turn (up|down)(?: the)? (?:volume|sound)(?: a (?:bit|little))?", "volume_change",
        lambda m: {"delta": 10 if m.group(1).lower() == "up" else -10})
    add(r"(?:play|pause|resume)(?: the)?(?: music| song| media| track| video)?", "media",
        lambda m: {"command": "play_pause"})
    add(r"(?:next|skip)(?: the)?(?: song| track)?", "media", lambda m: {"command": "next"})
    add(r"(?:previous|go back)(?: the)?(?: song| track)?", "media", lambda m: {"command": "previous"})
    add(r"stop(?: the)?(?: music| song| media| track)", "media", lambda m: {"command": "stop"})
    add(r"lock(?: the| my)?(?: screen| computer| pc)?", "lock_screen")
    add(r"(?:what'?s|what is) on (?:my|the) screen|read (?:my|the) screen", "read_screen")
    add(r"(?:create|make|new)(?: a| the)? folder (?:called|named)? ?(.+?)(?: (?:in|on|under) (?:my |the )?(\w+))?",
        "create_folder", lambda m: {"name": m.group(1).strip(), "parent": (m.group(2) or "").lower()})
    add(r"(?:open|show|go to)(?: my| the)? (.+?) folder", "open_folder",
        lambda m: {"name": m.group(1).strip().lower()})
    add(r"(?:open|show|go to)(?: my| the)? (desktop|documents|downloads|pictures|music|videos|home)",
        "open_folder", lambda m: {"name": m.group(1).lower()})
    add(r"(?:search|google|look up)(?: the web)?(?: for)? (.+)", "web_search",
        lambda m: {"query": m.group(1).strip()})
    add(r"(?:close|quit|exit|kill)(?: the)? (?!(?:the )?(?:tab|window)\b)(.+)", "close_app",
        lambda m: {"app": m.group(1).strip().lower()})
    add(r"(?:open|launch|start|run)(?: up)?(?: the)? (.+)", "open_app",
        lambda m: {"app": m.group(1).strip().lower()})
    return p


_PATTERNS = _build()


def match(text: str) -> Optional[Action]:
    """Return an Action if `text` matches a known pattern, else None (fall through)."""
    clean = normalize(text)
    if not clean:
        return None
    for rx, name, extract in _PATTERNS:
        m = rx.match(clean)
        if m:
            params = extract(m)
            if params is not None:
                return Action(name, params, "pattern")
    return None
