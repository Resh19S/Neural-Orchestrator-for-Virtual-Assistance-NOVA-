"""
Understand "add a new protocol to open discord and sober called gaming".

parse(text) reads the user's own words: the name, what the protocol should do, and
whether they mean "what I just did". A missing part is asked for, never filled with
whatever command happened to run last.
"""

import logging
import re
from typing import Callable, Optional

logger = logging.getLogger(__name__)

_FILL = r"(?:(?:me|a|an|the|my|new|another|that|this|it|these|those|as|what\s+(?:i|you)\s+(?:just\s+)?did|(?:my\s+)?last\s+commands?)\s+)*"
_MAKE = re.compile(rf"^(?:can\s+you\s+|please\s+)?(save|add|create|make|set\s*up|build|new)\s+(?P<fill>{_FILL})"
                   r"(?P<front>(?:(?!to\b|from\b|step\b|in\b|with\b)[\w'\-]+\s+){0,3}?)(?:new\s*)?protocols?\b[\s:,]*(?P<rest>.*)$", re.I)
_REFERS = re.compile(r"\b(?:that|this|it|these|those|did|last\s+commands?)\b", re.I)
_REFERS_REST = re.compile(r"\b(?:for|from|with|out\s+of)\s+(?:that|this|it|these|those|what\s+(?:i|you)\s+(?:just\s+)?did|(?:my\s+)?last\s+commands?)\s*$", re.I)
_BODY_START = r"(?:to|that|which|where|so)\b"
_CALLED = re.compile(r"[\s,]*\b(?:and\s+)?(?:called|named|call\s+it|name\s+it|with\s+the\s+name)\s+[\"']?"
                     rf"(?P<name>[\w'\-]+(?:\s+(?!{_BODY_START}|for\b)[\w'\-]+){{0,3}})[\"']?(?=\s*(?:$|[.,:]|\b{_BODY_START}|\bfor\b))", re.I)
_BODY = re.compile(r"^(?:(?:to|that|which|where|so)\s+(?:it\s+|you\s+|i\s+|nova\s+)?(?:will\s+|should\s+|can\s+)?|with\s+|for\s+(?=\w+ing\b)|:\s*)(?P<body>.+)$", re.I)
_VERBS = "open|close|launch|start|play|search|set|take|run|turn|mute|minimi[sz]e|lock|load|show|copy"
_NOT_STEPS = {"ANSWER", "UNKNOWN", "END_SESSION", "PLAN", "READ_SCREEN", "READ_NEWS", "SAVE_PROTOCOL", "LIST_PROTOCOLS"}


def parse(text: str) -> Optional[dict]:
    """Request for a new protocol → {"name", "body", "refers"}, else None."""
    t = re.sub(r"\s+", " ", text).strip().rstrip(".!?")
    m = _MAKE.match(t)
    if not m:
        return None
    rest, name = m.group("rest").strip(), m.group("front").strip()
    called = _CALLED.search(rest)
    if called:
        name = called.group("name")
        rest = (rest[:called.start()] + " " + rest[called.end():]).strip(" ,.")
    refers = bool(_REFERS.search(m.group("fill")))
    tail = _REFERS_REST.search(rest)
    if tail:
        refers, rest = True, rest[:tail.start()].strip()
    if rest and not name and not _BODY.match(rest):     # "protocol gaming to open ..."
        parts = re.split(rf"\s+(?={_BODY_START})|\s*[:,]\s*", rest, maxsplit=1)
        name = parts[0].strip("\"' ")
        rest = parts[1] if len(parts) > 1 else ""
        if rest and not _BODY.match(rest):
            rest = "to " + rest
    body = _BODY.match(rest)
    if m.group(1).lower() == "save" and not body:
        refers = True       # "save protocol work" has always meant the last commands
    return {"name": re.sub(r"^(?:my|the|a)\s+", "", name.lower()).strip(), "body": _plain(body.group("body")) if body else "",
            "refers": refers and not body}


def name_only(text: str) -> str:
    """Reply to "What should I call it?" → the name, or "" if it is not a name."""
    t = re.sub(r"^(?:please\s+)?(?:(?:just\s+)?(?:call|name)\s+it|called|named|it'?s)\s+", "", text.strip().strip("\"'.!"), flags=re.I)
    t = re.sub(r"\s+protocol$", "", t, flags=re.I)
    if not t or len(t.split()) > 4 or re.match(rf"(?:{_VERBS}|what|who|why|how|when|where|is|are|do|does|can|list|delete)\b", t, re.I):
        return ""
    return t.lower()


def _plain(body: str) -> str:
    """"opens discord and starting sober" → "open discord and start sober"."""
    def base(m: re.Match) -> str:
        w = m.group(0).lower()
        for v in ("open", "close", "launch", "start", "play", "search", "set", "take", "run", "turn", "mute",
                  "minimize", "minimise", "lock", "load", "show", "copy"):
            stem = v.rstrip("e")
            if w in (v + "s", v + "es", v + "ing", stem + "ing", v + v[-1] + "ing", stem + "ies"):
                return v
        return m.group(0)
    return re.sub(r"\b[a-z]+(?:s|ing)\b", base, body.strip(), flags=re.I)


def build_steps(body: str, local_match: Callable[[str], Optional[dict]], ask_brain: Callable[[str], list[dict]],
                known_app: Callable[[str], bool]) -> list[dict]:
    """
    What the protocol should do → intents. Exact rules when every part is clear,
    otherwise the brain. [] when some part was not understood.
    """
    from core.app_history import clauses
    steps, verb = [], ""
    for part in clauses(body):
        m = re.match(rf"({_VERBS})\b", part, re.I)
        if m:
            verb = m.group(1).lower()
            hit = local_match(part)
        elif verb in ("open", "close", "launch", "start") and known_app(part):
            hit = local_match(f"{verb} {part}")
        else:
            hit = None
        if hit and hit.get("action") == "OPEN_URL_SHORTCUT":    # "open sober": an app, a saved link, or unknown
            from core import quick_urls
            target = str(hit["parameters"].get("name", ""))
            if known_app(target):
                hit = {**hit, "action": "OPEN_APP", "parameters": {"app": target}}
            elif not quick_urls.get_url(target):
                hit = None
        if not hit or hit.get("action") in _NOT_STEPS or \
                (hit["action"] in ("OPEN_APP", "CLOSE_APP") and not known_app(hit["parameters"].get("app", ""))):
            steps = []
            break
        steps.append(hit)
    if steps:
        return steps
    steps = ask_brain(body)
    if any(s.get("action") in _NOT_STEPS for s in steps):
        return []
    return steps


def describe(steps: list[dict]) -> str:
    """Steps in words, so a wrong one is noticed right away."""
    out = []
    for s in steps:
        values = [str(v) for v in (s.get("parameters") or {}).values() if v not in ("", None, {}, [])]
        words = s.get("action", "").lower().replace("open_in_vscode", "open in VS Code").replace("open_app", "open") \
            .replace("close_app", "close").replace("execute_protocol", "run protocol").replace("_", " ")
        out.append(" ".join([words, *values]))
    return ", ".join(out)
