"""
App history for NOVA (Linux): which apps were open, when, for how long, and how
they were launched.

GNOME starts every app in its own systemd user unit, and the user journal keeps
each start and stop. NOVA only reads that journal, on demand: nothing is copied,
so answers are always live and no extra usage data is stored.

    sessions(days=14)                       → [AppSession, ...]
    parse_query("what was open last night") → {"op": "list", "when": "last night", "app": ""}
    answer("list", "last night")            → "Last night you had Opera GX open for ..."

"Open" means the app was running. An app sitting in the background (Discord in
the tray) counts too; the journal does not know which window was in front.
"""

import json
import logging
import re
import subprocess
import time
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Callable, Iterable, Optional

logger = logging.getLogger(__name__)

SCAN_DAYS = 30           # how far back questions look
LAUNCH_LINK_S = 5        # launcher record and app record this close belong together
MERGE_GAP_S = 60         # closed and reopened within a minute = one session
MIN_SESSION_S = 60       # shorter runs are not "the app that was open"
_CACHE_TTL_S = 5

_LAUNCHERS = {
    "gnome-shell": "from the dock or app grid",
    "gsd-media-keys": "with a keyboard shortcut",
    "gnome-session-service": "automatically at login",
    "nova": "by me",
}


@dataclass
class AppSession:
    """One stretch of an app running."""

    app_id: str                     # desktop id, "com.opera.opera-gx"
    start: datetime
    end: Optional[datetime]         # None = still running
    launched_by: str = ""           # key of _LAUNCHERS, or ""
    boot: str = ""
    at_shutdown: bool = False       # still open when the computer went down

    def seconds(self, lo: Optional[datetime] = None, hi: Optional[datetime] = None,
                now: Optional[datetime] = None) -> float:
        """Length in seconds, clipped to [lo, hi]."""
        end = self.end or now or datetime.now()
        start = max(self.start, lo) if lo else self.start
        end = min(end, hi) if hi else end
        return max(0.0, (end - start).total_seconds())


# ── Reading the journal ──────────────────────────────────────────────────────

def _run(cmd: list[str]) -> str:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=15).stdout
    except Exception as e:
        logger.warning(f"⚠️  app history: {cmd[0]} failed: {e}")
        return ""


def _parse_unit(unit: str) -> Optional[tuple[str, str]]:
    """systemd unit → (desktop id, unit kind), or None if it is not an app unit."""
    m = re.match(r"dbus-:[\d.]+-(.+)@\d+\.service$", unit)
    if m:
        return m.group(1).replace("\\x2d", "-"), "dbus"
    m = re.match(r"app-(?:([a-z]+)-)?([^-@]+)(?:-\d+\.scope|@[^.]*\.service)$", unit)
    if m:  # dashes inside the id are escaped as \x2d, so splitting on "-" is safe
        return m.group(2).replace("\\x2d", "-"), m.group(1) or "self"
    return None


def build_sessions(entries: Iterable[dict], boot_ends: dict[str, datetime], current_boot: str,
                   active_units: set[str], known: Callable[[str], bool]) -> list[AppSession]:
    """Pure part: journal entries → merged app sessions, oldest first."""
    units: dict[tuple[str, str], dict] = {}   # (boot, unit) → latest run
    runs: list[dict] = []
    clean_shutdown: set[str] = set()
    for d in entries:
        unit, msg = d.get("USER_UNIT") or "", str(d.get("MESSAGE") or "")
        boot = d.get("_BOOT_ID", "")
        ts = datetime.fromtimestamp(int(d["__REALTIME_TIMESTAMP"]) / 1e6)
        if unit.startswith("app-gnome\\x2dsession") and msg.startswith("Removed slice"):
            clean_shutdown.add(boot)
        parsed = _parse_unit(unit)
        if not parsed or not known(parsed[0]):
            continue
        key = (boot, unit)
        if msg.startswith("Started "):
            by = re.search(r"launched by ([\w-]+)", msg)
            launcher = by.group(1) if by else ("nova" if parsed[1] == "nova" else "")
            units[key] = {"app": parsed[0], "kind": parsed[1], "boot": boot, "unit": unit,
                          "start": ts, "end": None, "by": launcher, "shutdown": False}
            runs.append(units[key])
        elif key in units and units[key]["end"] is None:
            if msg.startswith("Stopped ") or "Consumed " in msg:
                units[key]["end"] = ts
                units[key]["shutdown"] = msg.startswith("Stopped ")

    by_app: dict[tuple[str, str], list[dict]] = {}
    for r in runs:
        if r["end"] is None:
            if r["boot"] == current_boot:
                r["end"] = None if r["unit"] in active_units else r["start"]
            elif r["boot"] in clean_shutdown:
                # systemd logs no stop for a small helper that exits by itself
                r["end"] = r["start"]
            else:  # power loss or crash: it ran until the log ends
                r["end"], r["shutdown"] = max(boot_ends.get(r["boot"], r["start"]), r["start"]), True
        by_app.setdefault((r["boot"], r["app"]), []).append(r)

    out: list[AppSession] = []
    for (boot, app), rs in by_app.items():
        rs.sort(key=lambda r: r["start"])
        cur: Optional[AppSession] = None
        for r in rs:
            if cur is not None and (cur.end is None or
                                    (r["start"] - cur.end).total_seconds() <= MERGE_GAP_S):
                if cur.end is not None and (r["end"] is None or r["end"] > cur.end):
                    cur.end, cur.at_shutdown = r["end"], r["shutdown"]
                if not cur.launched_by and (r["start"] - cur.start).total_seconds() <= LAUNCH_LINK_S:
                    cur.launched_by = r["by"]
            else:
                cur = AppSession(app, r["start"], r["end"], r["by"], boot, r["shutdown"])
                out.append(cur)
    return sorted(out, key=lambda s: s.start)


def _boots() -> list[tuple[str, datetime]]:
    """(boot id, last log time), oldest first; the last one is the current boot."""
    try:
        rows = json.loads(_run(["journalctl", "--list-boots", "-o", "json", "--no-pager"]) or "[]")
        return [(b["boot_id"], datetime.fromtimestamp(b["last_entry"] / 1e6))
                for b in sorted(rows, key=lambda b: b["index"])]
    except Exception as e:
        logger.warning(f"⚠️  app history: no boot list: {e}")
        return []


_cache: tuple[float, int, list[AppSession]] = (0.0, 0, [])


def sessions(days: int = SCAN_DAYS) -> list[AppSession]:
    """Every app session of the last `days` days, oldest first (cached for 5 s)."""
    global _cache
    if _cache[1] >= days and time.time() - _cache[0] < _CACHE_TTL_S:
        return _cache[2]
    from system_control import desktop_entries as de
    apps = de.all_apps()
    raw = _run(["journalctl", "--user", f"--since=-{days} days", "-o", "json", "--no-pager",
                "--output-fields=MESSAGE,USER_UNIT", "SYSLOG_IDENTIFIER=systemd"])
    entries = []
    for line in raw.splitlines():
        if "app-" in line or "dbus-:" in line:
            try:
                entries.append(json.loads(line))
            except ValueError:
                continue
    active = {ln.split()[0] for ln in _run(
        ["systemctl", "--user", "list-units", "--state=active", "--plain", "--no-legend",
         "--no-pager", "app-*", "dbus-*"]).splitlines() if ln.split()}
    boots = _boots()
    result = build_sessions(entries, dict(boots), boots[-1][0] if boots else "", active,
                            lambda app_id: app_id in apps)
    _cache = (time.time(), days, result)
    return result


# ── Time phrases ─────────────────────────────────────────────────────────────

_DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
_PARTS = {"morning": (5, 12), "afternoon": (12, 17), "evening": (17, 21), "night": (18, 29)}
DAY_STARTS_AT = 5   # someone up at 2 AM is still in "today"

_RESTART = r"(?:the\s+|my\s+|i\s+)?(?:last\s+)?(?:restart(?:ed)?|reboot(?:ed)?|shut\s*down|power(?:ed)?\s*off|crash(?:ed)?|turned\s+(?:it\s+)?off)"
_NUM_WORDS = {"a": 1, "an": 1, "one": 1, "two": 2, "couple": 2, "three": 3, "few": 3, "four": 4,
              "five": 5, "six": 6, "ten": 10, "half": 0.5}
_WHEN = re.compile(
    rf"\bbefore\s+{_RESTART}\b"
    r"|\blast\s+(?:session|time)\b"
    r"|\b(?:last\s+night|tonight|tonite|yesterday(?:\s+(?:morning|afternoon|evening|night))?"
    r"|this\s+(?:morning|afternoon|evening|week)|today|(?:last|past)\s+week|right\s+now|currently|earlier)\b"
    r"|\b(?:an?|one|two|three|four|five|six|ten|half\s+an|(?:a\s+)?couple(?:\s+of)?|(?:a\s+)?few|\d+)\s+"
    r"(?:minutes?|mins?|hours?|hrs?|days?)\s+(?:ago|back)\b"
    rf"|\b(?:on\s+|last\s+)?(?:{'|'.join(_DAYS)})(?:\s+(?:morning|afternoon|evening|night))?\b",
    re.IGNORECASE,
)


_AT = re.compile(r"\b(?:at|around|by)\s+(?:about\s+)?(\d{1,2})(?:[:.](\d{2}))?\s*([ap])?\.?(?:m\b\.?)?(?:\s*o'?clock)?(?!\s*(?:percent|%|\d))"
                 r"|\b(\d{1,2})(?:[:.](\d{2}))?\s*([ap])\.?m\b", re.IGNORECASE)
_AT_SLACK = timedelta(minutes=5)


def find_when(text: str) -> str:
    """The time phrase inside a sentence ("last night", "last night at 11pm"), or ""."""
    m, at = _WHEN.search(text), _AT.search(text)
    when = re.sub(r"\s+", " ", m.group(0).lower()).strip() if m else ""
    if not at or re.search(r"\bago$|\bback$|^before|^last (?:session|time|week)|week$|^right now|^currently", when):
        return when
    hour, minute, half = (at.group(1), at.group(2), at.group(3)) if at.group(1) else (at.group(4), at.group(5), at.group(6))
    if int(hour) > 23 or int(minute or 0) > 59:
        return when
    clock = f"at {int(hour)}" + (f":{minute}" if minute else "") + (f"{half.lower()}m" if half else "")
    return f"{when} {clock}".strip()


def _at_window(w: str, now: datetime) -> Optional[tuple[datetime, datetime]]:
    """"last night at 11pm" → a few minutes around that moment. None if it is not in the past."""
    base, _, clock = w.rpartition("at ")
    m = re.match(r"(\d{1,2})(?::(\d{2}))?([ap]m)?$", clock)
    if not m:
        return None
    lo, hi = window(base.strip(), now) or (None, None) if base.strip() else (now - timedelta(days=1), now)
    if lo is None:
        return None
    h, minute = int(m.group(1)), int(m.group(2) or 0)
    hours = [h % 12 + (12 if m.group(3) == "pm" else 0)] if m.group(3) else [h] if h > 12 or h == 0 else [h % 12, h % 12 + 12]
    start = lo.replace(hour=0, minute=0, second=0, microsecond=0)
    times = [start + timedelta(days=d, hours=x, minutes=minute) for d in (0, 1) for x in hours]
    inside = sorted(t for t in times if lo <= t <= hi)
    if not inside:
        return None
    t = inside[-1] if not base.strip() else inside[0]
    return t - _AT_SLACK, min(now, t + _AT_SLACK)


def window(when: str, now: Optional[datetime] = None) -> Optional[tuple[datetime, datetime]]:
    """Time phrase → (from, to). None if it is not a clock window."""
    now = now or datetime.now()
    w = when.lower().strip()
    if re.search(r"\bat \d", w):
        return _at_window(w, now)
    day = (now - timedelta(hours=DAY_STARTS_AT)).replace(hour=0, minute=0, second=0, microsecond=0)

    def part(d: datetime, name: str) -> tuple[datetime, datetime]:
        lo, hi = _PARTS[name]
        return d + timedelta(hours=lo), min(now, d + timedelta(hours=hi))

    def whole(d: datetime) -> tuple[datetime, datetime]:
        return d + timedelta(hours=DAY_STARTS_AT), min(now, d + timedelta(hours=24 + DAY_STARTS_AT))

    if w in ("right now", "currently", "now"):
        return now, now
    if w == "last night":
        return part(day - timedelta(days=1), "night")
    if w in ("tonight", "tonite"):
        return part(day, "night")
    if w in ("today", "earlier"):
        return whole(day)
    if w == "this week":
        return day - timedelta(days=day.weekday()) + timedelta(hours=DAY_STARTS_AT), now
    if w in ("last week", "past week"):
        return now - timedelta(days=7), now
    m = re.match(r"(?:a )?(\w+)(?: an| of)? (minute|min|hour|hr|day)s? (?:ago|back)$", w)
    if m:
        n = float(m.group(1)) if m.group(1).isdigit() else _NUM_WORDS.get(m.group(1))
        if n is None:
            return None
        if m.group(2) == "day":
            return whole(day - timedelta(days=int(n)))
        delta = timedelta(minutes=n) if m.group(2).startswith("min") else timedelta(hours=n)
        slack = max(timedelta(minutes=5), delta / 6)   # "2 hours ago" is approximate
        return now - delta - slack, now - delta + slack
    m = re.match(r"(?:(yesterday|this)|(?:on |last )?(" + "|".join(_DAYS) + r"))(?: (\w+))?$", w)
    if m:
        if m.group(1) == "yesterday":
            d = day - timedelta(days=1)
        elif m.group(1) == "this":
            d = day
        else:
            back = (day.weekday() - _DAYS.index(m.group(2))) % 7 or 7
            d = day - timedelta(days=back)
        return part(d, m.group(3)) if m.group(3) in _PARTS else whole(d)
    return None


def select(when: str, now: Optional[datetime] = None,
           data: Optional[list[AppSession]] = None) -> list[tuple[AppSession, float]]:
    """Apps open during a time phrase, one row per app with its total seconds, longest first."""
    now = now or datetime.now()
    data = sessions() if data is None else data
    if re.match(r"before\b|last (?:session|time)$", when):
        boots = list(dict.fromkeys(s.boot for s in data))
        current = _boots()[-1][0] if data is _cache[2] and _boots() else (boots[-1] if boots else "")
        past = [b for b in boots if b != current]
        rows = [s for s in data if past and s.boot == past[-1] and s.at_shutdown]
        return sorted(((s, s.seconds(now=now)) for s in rows), key=lambda r: -r[1])
    win = window(when, now)
    if win is None:
        return []
    lo, hi = win
    total: dict[str, float] = {}
    last: dict[str, AppSession] = {}
    for s in data:
        if s.start <= hi and (s.end is None or s.end >= lo):
            total[s.app_id] = total.get(s.app_id, 0.0) + (s.seconds(lo, hi, now) if hi > lo else s.seconds(now=now))
            last[s.app_id] = s
    rows = [(last[a], t) for a, t in total.items() if t >= MIN_SESSION_S or last[a].end is None]
    return sorted(rows, key=lambda r: -r[1])


# ── Understanding the question ───────────────────────────────────────────────

_SUBJECT = r"(?:apps?|applications?|programs?|games?|stuff|things?|windows?)"
_USED = r"(?:open(?:ed)?|running|us(?:e|ing|ed)|on|doing|play(?:ing|ed)?|up)"
_PLURAL = re.compile(r"\b(?:apps|applications|programs|games|stuff|things|windows|everything|whatever|what|all)\b", re.I)


def parse_query(text: str) -> Optional[dict]:
    """
    Sentence → {"op", "when", "app", "many"} when it asks about app history, else None.
    Ops: open, list, duration, last, usual.
    """
    t = re.sub(r"\s+", " ", text.strip().rstrip("?.!")).lower()
    if re.search(r"\b(?:folder|file|search(?:ed|ing)?|website|site|url|project|tabs?|song|video|news|screen|clipboard|you|your)\b", t):
        return None
    when = find_when(t)

    m = re.match(r"(?:re-?open|open|launch|start|bring back|restore)\s+(.+)$", t)
    if m:
        rest = m.group(1)
        if re.search(r"\b(?:just|last)\s+closed\b|\bclosed\s+(?:last|just\s+now)\b", rest):
            return {"op": "open", "when": "just closed", "app": "", "many": False}
        refers = re.search(rf"^(?:up\s+)?(?:the\s+|my\s+|that\s+|those\s+|all\s+|same\s+)*(?:last\s+)?{_SUBJECT}\b", rest) \
            or re.match(r"(?:up\s+)?(?:what(?:ever)?|everything|all)\b", rest)
        if refers and when:
            return {"op": "open", "when": when, "app": "", "many": bool(_PLURAL.search(rest))}
        return None

    if re.search(rf"\b(?:what|which)\s+(?:{_SUBJECT}\s+)?do\s+i\s+(?:usually|normally|mostly|always)\s+(?:open|use|run|start)", t) \
            or re.search(r"\bwhat(?:'s| is| are)\s+my\s+(?:usual|most used)\s+(?:apps?|programs?)|\bmost used apps?\b", t):
        return {"op": "usual", "when": when, "app": "", "many": True}

    m = re.match(r"how (?:long|much time) (?:was i (?:on|using|playing|in)|did i (?:use|play|spend (?:on|in)|have)|"
                 r"have i (?:been (?:on|using|playing|in)|used|played|had|spent (?:on|in))|"
                 r"was|has|is)\s+(.+)$", t)
    if m:
        app = _strip_app(m.group(1), when)
        return {"op": "duration", "when": when or "today", "app": app, "many": False} if _is_app(app) else None

    m = re.match(r"when (?:did i (?:last )?(?:open|close|use|start|play|quit)|was i last (?:on|using|playing)|was)\s+(.+)$", t)
    if m:
        app = _strip_app(m.group(1), when)
        return {"op": "last", "when": when, "app": app, "many": False} if _is_app(app) else None

    asks = re.match(rf"(?:what|which)\s+(?:{_SUBJECT}\s+)?(?:else\s+)?(?:was|were|did|had|is|are|have|do)\b.*\b{_USED}\b", t) \
        or re.match(rf"(?:show|list|tell me)\s+(?:me\s+)?(?:the\s+|my\s+|what\s+)?(?:{_SUBJECT}|i\s+(?:had|was|used))\b", t)
    if asks and when:
        return {"op": "list", "when": when, "app": "", "many": True}
    if re.match(rf"(?:what|which)\s+{_SUBJECT}\s+(?:is|are|do i have)\s+(?:open|running)$", t) \
            or re.match(r"what(?:'s| is)\s+(?:open|running)$", t):
        return {"op": "list", "when": "right now", "app": "", "many": True}
    return None


def _strip_app(phrase: str, when: str) -> str:
    """"discord open last night" → "discord"."""
    p = _AT.sub(" ", _WHEN.sub(" ", phrase)) if when else phrase
    p = re.sub(r"\b(?:open|running|on|for|up|been|last|app|the|my|opened|closed|used|at)\b", " ", p)
    return re.sub(r"\s+", " ", p).strip()


def _resolve(name: str):
    from system_control import apps
    if not name:
        return None
    app = apps.resolve(name)
    if app:
        return app
    from core import spell
    return apps.resolve(spell.fix_name(("app",), name))


def _is_app(name: str) -> bool:
    return bool(name) and _resolve(name) is not None


def clauses(text: str) -> list[str]:
    """Split a multi-part request: "open nova in vscode and also open X" → two clauses."""
    parts = re.split(r"\s*(?:,|;|\band\b|\bthen\b)\s*(?:also\s+|then\s+|please\s+)*", text, flags=re.I)
    return [p.strip() for p in parts if p.strip()]


def rescue_intent(intent: dict, text: str) -> dict:
    """
    The 4B brain often cannot name "the app that was open last night": it returns
    UNKNOWN, an APP_HISTORY with holes, or OPEN_APP with the phrase as the app name.
    Re-read the user's own words and fix that one intent.
    """
    action, params = intent.get("action"), intent.get("parameters") or {}
    query = None
    if action in ("OPEN_APP", "OPEN_URL_SHORTCUT"):
        query = parse_query("open " + str(params.get("app") or params.get("name") or ""))
    elif action in ("UNKNOWN", "APP_HISTORY"):
        query = next((q for q in map(parse_query, clauses(text)) if q), None)
    if not query:
        return intent
    logger.info(f"🕘 read '{text}' as app history: {query}")
    return {**intent, "action": "APP_HISTORY", "parameters": query, "needs_response": False, "response_text": ""}


# ── Speaking ─────────────────────────────────────────────────────────────────

def label(app_id: str) -> str:
    """Display name of an app."""
    from system_control import desktop_entries as de
    app = de.all_apps().get(app_id)
    return app.name if app else app_id.split(".")[-1]


def say_duration(seconds: float) -> str:
    """5400 → "1 hour 30 minutes"."""
    mins = round(seconds / 60)
    if mins < 1:
        return "under a minute"
    h, m = divmod(mins, 60)
    parts = [f"{h} hour{'s' * (h != 1)}"] * bool(h) + [f"{m} minute{'s' * (m != 1)}"] * bool(m)
    return " ".join(parts)


def _clock(t: datetime) -> str:
    return t.strftime("%I:%M %p").lstrip("0")


def _say_day(t: datetime, now: datetime) -> str:
    days = (now.date() - t.date()).days
    return "today" if days == 0 else "yesterday" if days == 1 else \
        f"on {t.strftime('%A')}" if days < 7 else f"on {t.strftime('%B')} {t.day}"


def _join(items: list[str]) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


def _say_when(when: str) -> str:
    return "Before the restart" if when.startswith(("before", "last session", "last time")) else when[:1].upper() + when[1:]


def answer(op: str, when: str = "", app: str = "", now: Optional[datetime] = None,
           data: Optional[list[AppSession]] = None) -> str:
    """Spoken answer for list / duration / last / usual."""
    now = now or datetime.now()
    data = sessions() if data is None else data
    if op == "usual":
        rows = usual_apps(data, now)
        if not rows:
            return "I don't have enough history to see a pattern yet, Sir."
        return "Over the last month you mostly use " + _join(
            [f"{label(a)} ({n} of {total} days)" for a, n, total in rows[:4]]) + "."

    if op in ("duration", "last"):
        found = _resolve(app)
        if not found:
            return f"I don't know an app called {app}, Sir."
        mine = [s for s in data if s.app_id == found.id]
        if op == "duration":
            win = window(when or "today", now)
            secs = sum(s.seconds(*win, now) for s in mine) if win else 0
            running = any(s.end is None for s in mine)
            if not secs:
                return f"{found.name} wasn't open {when or 'today'}, Sir."
            return f"{found.name} was open for {say_duration(secs)} {when or 'today'}" + \
                (", and it's still open." if running else ".")
        if not mine:
            return f"I have no record of {found.name} in the last {SCAN_DAYS} days, Sir."
        s = mine[-1]
        how = f" {_LAUNCHERS[s.launched_by]}" if s.launched_by in _LAUNCHERS else ""
        if s.end is None:
            return f"{found.name} is open now. It was started {_say_day(s.start, now)} at {_clock(s.start)}{how}."
        if s.seconds() < MIN_SESSION_S:
            return f"You last opened {found.name} {_say_day(s.start, now)} at {_clock(s.start)}, only briefly."
        return f"You last had {found.name} open {_say_day(s.start, now)}, from {_clock(s.start)} to " \
               f"{_clock(s.end)}. It was started{how or ' by another app'}."

    rows = select(when, now, data)
    if not rows:
        win = window(when, now)
        recent = [s for s in data if s.seconds(now=now) >= MIN_SESSION_S
                  and s.end and win and s.end <= win[0]]
        if not recent:
            return f"I don't see any apps open {when}, Sir."
        s = max(recent, key=lambda r: r.end or now)
        return f"Nothing was open {when}, Sir. The last app before that was {label(s.app_id)}, " \
               f"{_say_day(s.end or now, now)} until {_clock(s.end or now)}."
    if when in ("right now", "currently", "now"):
        return "Open now: " + _join([f"{label(s.app_id)} (since {_clock(s.start)})" for s, _ in rows[:6]]) + "."
    if re.search(r"\bat \d", when):       # one moment: when each app ran, not "10 minutes"
        return f"{_say_when(when)} you had " + _join(
            [f"{label(s.app_id)} open (since {_clock(s.start)})" for s, _ in rows[:6]]) + "."
    more = f" and {len(rows) - 5} more" if len(rows) > 5 else ""
    return f"{_say_when(when)} you had " + _join(
        [f"{label(s.app_id)} open for {say_duration(t)}" for s, t in rows[:5]]) + more + "."


# ── Patterns ─────────────────────────────────────────────────────────────────

def usual_apps(data: Optional[list[AppSession]] = None, now: Optional[datetime] = None) -> list[tuple[str, int, int]]:
    """(app id, days used, days with any app) for apps used on at least a quarter of days."""
    data = sessions() if data is None else data
    day_of = lambda t: (t - timedelta(hours=DAY_STARTS_AT)).date()  # noqa: E731
    days = {day_of(s.start) for s in data}
    if len(days) < 5:
        return []
    count = Counter(a for a, _ in {(s.app_id, day_of(s.start)) for s in data if s.seconds(now=now) >= MIN_SESSION_S})
    return [(a, n, len(days)) for a, n in count.most_common() if n >= len(days) / 4]


if __name__ == "__main__":
    for q in ["what was open last night", "what apps did i use yesterday", "what is open",
              "what was i using before the restart", "how long was i on discord yesterday",
              "when did i last open calculator", "what do i usually open"]:
        p = parse_query(q)
        print(f"{q!r}\n   {p}\n   {answer(p['op'], p['when'], p['app']) if p else '-'}")
