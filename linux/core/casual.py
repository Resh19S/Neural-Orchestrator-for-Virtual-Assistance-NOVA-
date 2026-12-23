"""
Casual speech handling for NOVA (Linux).

People rarely speak in clean commands. This module catches the messy, short,
everyday phrasings that are cheap to answer locally, so they never reach the
brain (or reach it already cleaned):

  strip_fillers("can you like open discord real quick") → "open discord"
  route("make it really loud")      → SET_VOLUME {"delta": +25}
  route("open")                     → ask back "Open what, Sir?"
  route("turn off wifi")            → honest "I can't do that yet"
  route("delete everything in downloads") → refusal, name one item instead

route() returns None when it has nothing to say; normal routing continues.
"""

import logging
import re
from typing import Optional

logger = logging.getLogger(__name__)

# ── Fillers ──────────────────────────────────────────────────────────────────

_FILLER_PREFIX = re.compile(
    r"^(?:(?:um+|uh+|uhh*m*|er+m*|hmm+|ok(?:ay)?|alright|right|so|yo|bro|dude|hey|listen|like)[\s,.!]+)+",
    re.IGNORECASE,
)
_FILLER_LEAD_VERB = re.compile(
    r"^(?:(?:i\s+(?:want|need)\s+you\s+to|i\s+want\s+to|i\s+wanna|lemme|let\s+me|"
    r"(?:can|could|would|will)\s+you|you\s+(?:can|could)|"
    r"go\s+ahead\s+and|just|quickly|quick|kindly|maybe|pls|plz|please|like)\s+)+",
    re.IGNORECASE,
)
_FILLER_SUFFIX = re.compile(
    r"(?:[\s,]+(?:real\s+quick|really\s+quick|quickly|quick|rn|right\s+now|asap|now|"
    r"for\s+me|pls|plz|please|bro|dude|man|mate|thanks|thx|ty|ok|okay|yeah|lol|or\s+something))+"
    r"\s*[.!?]*$",
    re.IGNORECASE,
)


def strip_fillers(text: str) -> str:
    """Remove speech fillers around a command; never touches the middle."""
    t = text.strip()
    for _ in range(3):
        before = t
        t = _FILLER_PREFIX.sub("", t).strip()
        t = _FILLER_LEAD_VERB.sub("", t).strip()
        t = _FILLER_SUFFIX.sub("", t).strip()
        if t == before:
            break
    # Never strip a command down to nothing ("ok", "now", "please" on their own)
    return t if t else text.strip()


# ── Volume ───────────────────────────────────────────────────────────────────

_VOL_TOPIC = re.compile(
    r"\b(?:volume|sound|audio|music|louder|quieter|softer|loud|quiet|mute|unmute|"
    r"hear|deafening|ears|blast|crank)\b|\bturn\s+(?:it|this|that)\s+(?:up|down)\b",
    re.IGNORECASE,
)
_NOT_VOLUME = re.compile(
    r"^(?:search|google|look\s+up|play|open|launch|start|find|what|who|why|how|when|where|"
    r"tell|explain|is|are|does|do|research|write|create|make\s+(?:a|an|the)\s+(?:file|folder|note))\b",
    re.IGNORECASE,
)
_SMALL = re.compile(r"\b(?:a\s+(?:tiny\s+|little\s+|lil\s+)?(?:bit|touch|notch|tad)|slightly|a\s+little|little|tiny)\b", re.I)
_BIG = re.compile(r"\b(?:really|much|way|a\s+lot|lot|super|very|so|hella|massively|seriously|properly)\b|!{2,}", re.I)


def _volume(t: str) -> Optional[dict]:
    """Relative, vague and emotional volume requests → SET_VOLUME parameters."""
    if not _VOL_TOPIC.search(t) or _NOT_VOLUME.match(t):
        return None
    if re.search(r"\b(?:then|and|after|before|also)\b", t, re.I):
        return None  # several steps: the multi-step planner handles it
    if re.search(r"\bunmute\b|\bsound\s+back\b|\bturn\s+(?:the\s+)?sound\s+(?:back\s+)?on\b", t, re.I):
        return {"mute": False}
    if re.search(r"\b(?:mute|silence)\b|\bkill\s+the\s+(?:sound|audio|music)\b|"
                 r"\bturn\s+(?:the\s+)?(?:sound|audio|volume)\s+off\b", t, re.I):
        return {"mute": True}
    num = re.search(r"\b(?:to|at)\s+(\d{1,3})\b", t)
    if num:
        return {"level": min(100, int(num.group(1)))}
    if re.search(r"\b(?:max(?:imum)?|full(?:\s+blast)?|all\s+the\s+way\s+up|as\s+loud\s+as\s+(?:it\s+goes|possible|you\s+can))\b", t, re.I):
        return {"level": 100}
    if re.search(r"\ball\s+the\s+way\s+down\b", t, re.I):
        return {"level": 0}

    down = re.search(r"\b(?:too\s+loud|quieter|softer|lower|down|decrease|reduce|less\s+loud|"
                     r"deafening|my\s+ears|hurts|quiet|soft)\b", t, re.I)
    up = re.search(r"\b(?:louder|up|higher|increase|raise|boost|crank|pump|blast|"
                   r"can'?t\s+hear|cannot\s+hear|too\s+(?:quiet|low|soft)|loud)\b", t, re.I)
    if re.search(r"\btoo\s+(?:quiet|low|soft)\b|\bcan'?t\s+hear\b|\bcannot\s+hear\b", t, re.I):
        down = None
    if not (up or down) or (up and down and up.start() == down.start()):
        return None
    if up and down:  # both words present: the first one spoken wins
        up, down = (up, None) if up.start() < down.start() else (None, down)

    amount = 5 if _SMALL.search(t) else 25 if _BIG.search(t) else 10
    if re.search(r"\bcan'?t\s+hear|cannot\s+hear|deafening|my\s+ears|hurts\b", t, re.I):
        amount = max(amount, 20)
    m = re.search(r"\bby\s+(\d{1,3})\b", t)
    if m:
        amount = int(m.group(1))
    return {"delta": amount if up else -amount}


# ── Bare verbs, unsupported features, refusals ───────────────────────────────

_BARE_VERB = re.compile(
    r"^(open|close|launch|start|run|play|search|google|find|delete|remove|show|kill|quit|"
    r"type|write|create|make|go\s+to)(?:\s+(?:something|smth|up))?\s*[.!?]*$",
    re.IGNORECASE,
)
_ASK_BACK = {
    "open": "Open what, Sir?", "launch": "Launch what, Sir?", "start": "Start what, Sir?",
    "run": "Run what, Sir? An app or a protocol?", "close": "Close which app, Sir?",
    "kill": "Close which app, Sir?", "quit": "Close which app, Sir?",
    "play": "Play what, Sir? Tell me a song or video and I'll find it on YouTube.",
    "search": "Search for what, Sir?", "google": "Search for what, Sir?",
    "find": "Find what, Sir? A file, a folder or something online?",
    "delete": "Delete what, Sir? Name the file or folder.",
    "remove": "Remove what, Sir?", "show": "Show what, Sir?",
    "type": "Type what, Sir?", "write": "Write what, Sir?",
    "create": "Create what, Sir? A file or a folder?", "make": "Make what, Sir? A file or a folder?",
    "go to": "Go to which site, Sir?",
}

_UNSUPPORTED = [
    (re.compile(r"\b(?:wi-?fi|wireless|internet\s+connection|airplane\s+mode|hotspot)\b", re.I),
     "I can't switch Wi-Fi or network settings yet, Sir. The quick settings menu in the top-right corner can."),
    (re.compile(r"\bbluetooth\b", re.I),
     "I can't control Bluetooth yet, Sir. The quick settings menu in the top-right corner can."),
    (re.compile(r"\bbrightness\b|\b(?:screen|display)\s+(?:brighter|dimmer|darker)\b|\bdim\s+the\s+screen\b", re.I),
     "I can't change screen brightness yet, Sir."),
    (re.compile(r"\bremind\s+me\b|\bset\s+(?:a|an|the)?\s*(?:reminder|alarm|timer)\b|\bwake\s+me\s+up\b|"
                r"\b(?:timer|alarm)\s+for\b", re.I),
     "I can't set reminders, alarms or timers yet, Sir. Your phone or GNOME Clocks can."),
]

_BULK_DELETE = re.compile(
    r"^(?:delete|remove|wipe|erase|trash|clear\s+out|empty|nuke|get\s+rid\s+of)\s+"
    r"(?:everything|all\s+(?:of\s+)?(?:the\s+|my\s+)?(?:files?|folders?|stuff|things|of\s+it|of\s+them|it)|all)\b"
    r"(?!.*\b(?:clipboard|memor|history|notes?|startup|preferences?)\b)",
    re.IGNORECASE,
)
_CLOSE_ALL = re.compile(
    r"^(?:close|quit|kill|exit|shut\s+down)\s+(?:everything|all(?:\s+(?:of\s+)?(?:the\s+|my\s+)?"
    r"(?:apps?|applications|windows|programs|tabs|of\s+them|it))?)\s*[.!?]*$",
    re.IGNORECASE,
)


def bare_verb(text: str) -> Optional[str]:
    """The verb of a command said with nothing after it ("open"), else None."""
    m = _BARE_VERB.match(text.strip())
    return re.sub(r"\s+", " ", m.group(1).lower()) if m else None


def route(text: str) -> Optional[dict]:
    """
    Cheap local handling for casual speech.

    Returns {"reply": str, "ask_verb": str|None} to answer straight away,
    {"action": ..., "parameters": ...} to dispatch, or None to route normally.
    """
    t = text.strip()
    verb = bare_verb(t)
    if verb:
        return {"reply": _ASK_BACK.get(verb, "What should I do, Sir?"), "ask_verb": verb}
    if _CLOSE_ALL.match(t):
        return {"reply": "I won't close everything at once, Sir, unsaved work could be lost. "
                         "Tell me which apps, or say 'minimize everything' to clear the screen."}
    if _BULK_DELETE.match(t):
        return {"reply": "I won't delete everything in one go, Sir. Name the file or folder "
                         "and I'll confirm before deleting it."}
    for pattern, reply in _UNSUPPORTED:
        if pattern.search(t) and not re.match(r"^(?:search|google|look\s+up|what|how|why|who)\b", t, re.I):
            return {"reply": reply}
    vol = _volume(t)
    if vol is not None:
        return {"action": "SET_VOLUME", "parameters": vol, "needs_response": False, "response_text": ""}
    return None


if __name__ == "__main__":
    for s in ["make it louder", "make it really loud", "a bit quieter", "too loud", "i can't hear anything",
              "mute", "unmute", "crank it", "turn it down by 15", "volume all the way up",
              "can you like open discord real quick", "uh open spotify pls", "open", "play",
              "turn off wifi", "delete everything in downloads", "close everything",
              "how loud is a jet engine", "play loud music"]:
        print(f"{s!r:40} → {route(strip_fillers(s))}   [{strip_fillers(s)!r}]")
