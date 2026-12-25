"""App history: journal parsing, time phrases and question parsing (no real journal)."""
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from core import app_history as ah  # noqa: E402

NOW = datetime(2026, 12, 25, 21, 0)   # a Friday
OPERA, DISCORD, CODE = "com.opera.opera-gx", "com.discordapp.Discord", "com.microsoft.VSCode"
KNOWN = {OPERA, DISCORD, CODE, "org.gnome.Nautilus"}


def entry(t: datetime, unit: str, msg: str, boot: str = "b1") -> dict:
    return {"__REALTIME_TIMESTAMP": str(int(t.timestamp() * 1e6)), "USER_UNIT": unit,
            "MESSAGE": msg.replace("U", unit, 1), "_BOOT_ID": boot}


def build(entries, active=(), current="b2", ends=None):
    return ah.build_sessions(entries, ends or {}, current, set(active), KNOWN.__contains__)


def test_flatpak_launcher_and_app_units_merge():
    t = NOW - timedelta(days=1)
    gnome, flat = r"app-gnome-com.opera.opera\x2dgx-1.scope", r"app-flatpak-com.opera.opera\x2dgx-22.scope"
    s, = build([entry(t, gnome, "Started U - Application launched by gnome-shell."),
                entry(t, flat, "Started U."),
                entry(t + timedelta(hours=2), flat, "U: Consumed 1min CPU time over 2h wall clock time")] +
               [entry(t + timedelta(hours=3), r"app-gnome\x2dsession\x2dmanager.slice", "Removed slice U")])
    assert (s.app_id, s.launched_by, s.seconds()) == (OPERA, "gnome-shell", 7200)


def test_running_quiet_helper_and_crash():
    t = NOW - timedelta(hours=3)
    a, b = "app-flatpak-com.discordapp.Discord-1.scope", "app-com.microsoft.VSCode-2.scope"
    run, helper = build([entry(t, a, "Started U.", "b2"), entry(t, b, "Started U.", "b2")], active=[a])
    assert run.end is None and helper.seconds() == 0
    crashed, = build([entry(t, a, "Started U.")], ends={"b1": t + timedelta(hours=1)})
    assert crashed.seconds() == 3600 and crashed.at_shutdown


def test_unknown_units_ignored():
    assert build([entry(NOW, "app-gnome-libcanberra-3.scope", "Started U."),
                  entry(NOW, "flatpak-portal.service", "Started U.")]) == []


@pytest.mark.parametrize("when,lo,hi", [
    ("last night", (24, 18), (25, 5)),
    ("yesterday", (24, 5), (25, 5)),
    ("yesterday evening", (24, 17), (24, 21)),
    ("this morning", (25, 5), (25, 12)),
    ("monday", (21, 5), (22, 5)),
    ("on friday", (18, 5), (19, 5)),
    ("two days ago", (23, 5), (24, 5)),
])
def test_windows(when, lo, hi):
    a, b = ah.window(when, NOW)
    assert ((a.day, a.hour), (b.day, b.hour)) == (lo, hi)


def test_small_hours_belong_to_the_day_before():
    a, _ = ah.window("last night", datetime(2026, 12, 25, 2, 0))
    assert (a.day, a.hour) == (23, 18)


@pytest.mark.parametrize("text,op,when,many", [
    ("open the app that was open last night", "open", "last night", False),
    ("open the apps i was using yesterday", "open", "yesterday", True),
    ("reopen everything i had open before the restart", "open", "before the restart", True),
    ("open the app i just closed", "open", "just closed", False),
    ("what was i using last night", "list", "last night", True),
    ("what apps did i use yesterday?", "list", "yesterday", True),
    ("which apps are open", "list", "right now", True),
    ("what do i usually open", "usual", "", True),
])
def test_parse_query(text, op, when, many):
    q = ah.parse_query(text)
    assert q and (q["op"], q["when"], q["many"]) == (op, when, many)


@pytest.mark.parametrize("text", [
    "open the folder i was working in yesterday", "what did i search for yesterday", "open chrome",
    "what is the capital of japan", "how long is the nile", "what's the news today", "open downloads",
    "what happened today", "when did world war 2 start", "how long was the hundred years war",
    "what are you doing tonight", "what is on my screen right now",
])
def test_not_app_history(text):
    assert ah.parse_query(text) is None


def test_rescue_uses_the_users_own_words():
    text = "open nova in vscode and also open the app that was open last night"
    assert ah.rescue_intent({"action": "UNKNOWN", "parameters": {}}, text)["parameters"]["when"] == "last night"
    vague = {"action": "OPEN_APP", "parameters": {"app": "the app that was open last night"}}
    assert ah.rescue_intent(vague, text)["action"] == "APP_HISTORY"
    plain = {"action": "OPEN_APP", "parameters": {"app": "discord"}}
    assert ah.rescue_intent(plain, text) is plain


def test_select_clips_and_sorts():
    n = datetime(2026, 12, 24, 20)
    data = [ah.AppSession(OPERA, n, n + timedelta(hours=3)),
            ah.AppSession(DISCORD, n - timedelta(hours=9), n - timedelta(hours=1)),
            ah.AppSession(CODE, n - timedelta(hours=8), n - timedelta(hours=7))]
    assert [(s.app_id, t / 3600) for s, t in ah.select("last night", NOW, data)] == [(OPERA, 3), (DISCORD, 1)]
