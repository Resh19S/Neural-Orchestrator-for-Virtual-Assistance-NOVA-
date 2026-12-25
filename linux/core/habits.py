"""
Habit engine: notice → suggest → remember the answer → offer at the right time.

Nothing about the habits is written in code. NOVA looks at the app history for
groups of apps that keep being opened together around the same time of day:

  1. Notice   — the same apps, close in time, on MIN_DAYS of the last LOOKBACK_DAYS days.
  2. Suggest  — "Discord and Sober around 1 AM, 5 of the last 7 days. Make a protocol?"
  3. Remember — yes saves a normal protocol; no is respected for DECLINE_DAYS.
  4. Offer    — next time around that hour, NOVA greets and offers to run it.
  5. Adapt    — an offer turned down MAX_SKIPS times in a row stops.

Answers live in data/habits.json (gitignored). The history itself is never copied.
"""

import json
import logging
import statistics
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Iterable, Optional

from core import app_history as ah

logger = logging.getLogger(__name__)

_FILE = Path(__file__).resolve().parent.parent / "data" / "habits.json"

LOOKBACK_DAYS = 7
MIN_DAYS = 4             # seen on 4 days → suggested on the 5th
MIN_APPS = 2
GROUP_GAP = timedelta(minutes=20)    # launches this close belong to one sitting
TIME_TOLERANCE = 90      # minutes around the usual time that still count
DECLINE_DAYS = 30
MAX_SKIPS = 3


@dataclass
class Habit:
    """Apps opened together around the same time of day."""

    apps: tuple[str, ...]   # desktop ids, usual opening order
    minute: int             # minutes after the day starts (ah.DAY_STARTS_AT)
    days: int               # on how many of the last LOOKBACK_DAYS days

    def clock(self) -> str:
        """Usual time in words: "1 AM", "noon"."""
        hour = (ah.DAY_STARTS_AT + round(self.minute / 60)) % 24
        return {0: "midnight", 12: "noon"}.get(hour, f"{hour % 12 or 12} {'AM' if hour < 12 else 'PM'}")

    def names(self) -> str:
        return ah._join([ah.label(a) for a in self.apps])


def _day_minute(t: datetime) -> tuple:
    """(day, minutes since the day started); 2 AM belongs to the day before."""
    shifted = t - timedelta(hours=ah.DAY_STARTS_AT)
    return shifted.date(), shifted.hour * 60 + shifted.minute


# ── Notice ───────────────────────────────────────────────────────────────────

def _sittings(data: Iterable[ah.AppSession], now: datetime) -> list[tuple[object, int, list[str]]]:
    """Launches grouped into (day, minute of first launch, apps in order), today excluded."""
    today = _day_minute(now)[0]
    out: list[tuple[object, int, list[str]]] = []
    last: Optional[datetime] = None
    for s in sorted(data, key=lambda s: s.start):
        day, minute = _day_minute(s.start)
        if s.seconds(now=now) < ah.MIN_SESSION_S or not 0 < (today - day).days <= LOOKBACK_DAYS:
            continue
        if last is None or s.start - last > GROUP_GAP or out[-1][0] != day:
            out.append((day, minute, []))
        if s.app_id not in out[-1][2]:
            out[-1][2].append(s.app_id)
        last = s.start
    return out


def find_habits(data: Iterable[ah.AppSession], now: Optional[datetime] = None) -> list[Habit]:
    """Recurring app groups, strongest first. Pure: no files, no journal."""
    sittings = _sittings(data, now or datetime.now())
    found: list[Habit] = []
    for _, centre, _ in sittings:
        near = [s for s in sittings if abs(s[1] - centre) <= TIME_TOLERANCE]
        apps = {a for s in near for a in s[2]}
        days_with = lambda group: {s[0] for s in near if group <= set(s[2])}  # noqa: E731
        apps = {a for a in apps if len(days_with({a})) >= MIN_DAYS}
        while len(apps) >= MIN_APPS and len(days_with(apps)) < MIN_DAYS:
            apps.remove(min(sorted(apps), key=lambda a: len(days_with({a}))))   # drop the loosest app
        if len(apps) < MIN_APPS:
            continue
        rows = [s for s in near if apps <= set(s[2])]
        order = sorted(apps, key=lambda a: statistics.mean(s[2].index(a) for s in rows))
        found.append(Habit(tuple(order), round(statistics.median(s[1] for s in rows)), len({s[0] for s in rows})))
    found.sort(key=lambda h: (-len(h.apps) * h.days, h.minute))
    best: list[Habit] = []
    for h in found:
        if not any(_same(h.apps, h.minute, b.apps, b.minute) for b in best):
            best.append(h)
    return best


def _same(apps_a: Iterable[str], minute_a: int, apps_b: Iterable[str], minute_b: int) -> bool:
    """Same habit: near in time and sharing at least half of the apps."""
    a, b = set(apps_a), set(apps_b)
    return abs(minute_a - minute_b) <= TIME_TOLERANCE and len(a & b) * 2 >= len(a | b)


# ── Remember ─────────────────────────────────────────────────────────────────

def _load() -> list[dict]:
    try:
        return json.loads(_FILE.read_text(encoding="utf-8")) if _FILE.exists() else []
    except Exception as e:
        logger.warning(f"⚠️  habits.json unreadable: {e}")
        return []


def _save(records: list[dict]) -> None:
    try:
        _FILE.write_text(json.dumps(records, indent=2), encoding="utf-8")
    except Exception as e:
        logger.error(f"❌ habits not saved: {e}")


def _update(apps: Iterable[str], minute: int, **fields) -> None:
    records = _load()
    rec = next((r for r in records if _same(apps, minute, r["apps"], r["minute"])), None)
    if rec is None:
        rec = {"apps": list(apps), "minute": minute}
        records.append(rec)
    rec.update(fields)
    _save(records)


# ── Suggest and offer ────────────────────────────────────────────────────────

def suggestion(now: Optional[datetime] = None, data: Optional[list[ah.AppSession]] = None) -> Optional[dict]:
    """
    What to bring up right now, at most once a day per habit, or None.
    {"kind": "run"|"create", "text", "apps", "minute", "protocol"}
    """
    from core import protocol_manager
    now = now or datetime.now()
    data = ah.sessions() if data is None else data
    today, minute = _day_minute(now)
    running = {s.app_id for s in data if s.end is None}
    records = _load()

    for r in records:   # agreed routines first
        if r.get("status") != "accepted" or r.get("skips", 0) >= MAX_SKIPS or r.get("offered") == str(today):
            continue
        if abs(r["minute"] - minute) > TIME_TOLERANCE or set(r["apps"]) <= running:
            continue
        if protocol_manager.get(r["protocol"]) is None:   # the user deleted it
            continue
        habit = Habit(tuple(r["apps"]), r["minute"], 0)
        return {"kind": "run", "apps": r["apps"], "minute": r["minute"], "protocol": r["protocol"],
                "text": f"It's around {habit.clock()}, your usual time for {habit.names()}. "
                        f"Shall I run the {r['protocol']} protocol?"}

    for h in find_habits(data, now):
        rec = next((r for r in records if _same(h.apps, h.minute, r["apps"], r["minute"])), None)
        if rec and (rec.get("status") == "accepted" or rec.get("offered") == str(today)):
            continue
        if rec and rec.get("status") == "declined" and \
                (today - datetime.fromisoformat(rec["offered"]).date()).days < DECLINE_DAYS:
            continue
        name = _free_name(h)
        return {"kind": "create", "apps": list(h.apps), "minute": h.minute, "protocol": name,
                "text": f"Sir, I've noticed you open {h.names()} around {h.clock()}: {h.days} of the last "
                        f"{LOOKBACK_DAYS} days. Shall I make that a protocol called {name}?"}
    return None


def _free_name(h: Habit) -> str:
    """A name for the protocol that is not taken yet."""
    from core import protocol_manager
    hour = (ah.DAY_STARTS_AT + h.minute // 60) % 24
    part = ("late night" if hour < 5 else "morning" if hour < 11 else "midday" if hour < 14
            else "afternoon" if hour < 17 else "evening" if hour < 21 else "night")
    taken = set(protocol_manager.list_protocols())
    options = [part, f"{part} routine"] + [f"{part} routine {n}" for n in range(2, 50)]
    return next(n for n in options if n not in taken)


def mark_offered(offer: dict, now: Optional[datetime] = None) -> None:
    """Brought up today: do not repeat it until tomorrow."""
    _update(offer["apps"], offer["minute"], offered=str(_day_minute(now or datetime.now())[0]))


def accept(offer: dict, name: str = "") -> str:
    """The user agreed to a new protocol. Returns its name, or "" if saving failed."""
    from core import protocol_manager
    name = (name or offer["protocol"]).strip().lower()
    if name != offer["protocol"] and protocol_manager.get(name) is not None:
        name = offer["protocol"]    # never overwrite an existing protocol
    steps = [{"action": "OPEN_APP", "parameters": {"app": ah.label(a).lower()}} for a in offer["apps"]]
    if not protocol_manager.save(name, steps):
        return ""
    _update(offer["apps"], offer["minute"], status="accepted", protocol=name, skips=0)
    return name


def answered(offer: dict, yes: bool) -> None:
    """Learn from yes/no: a refused habit rests, a refused offer counts toward stopping."""
    if offer["kind"] == "create":
        if not yes:
            _update(offer["apps"], offer["minute"], status="declined")
        return
    rec = next((r for r in _load() if _same(offer["apps"], offer["minute"], r["apps"], r["minute"])), {})
    _update(offer["apps"], offer["minute"], skips=0 if yes else rec.get("skips", 0) + 1)


if __name__ == "__main__":
    for habit in find_habits(ah.sessions()):
        print(f"{habit.names()} around {habit.clock()}, {habit.days} of the last {LOOKBACK_DAYS} days")
    print(suggestion())
