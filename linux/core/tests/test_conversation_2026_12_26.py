"""The user's first hand-typed session, replayed. No brain, no real apps, temporary files."""
import sys
from datetime import datetime
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from core import app_history as ah, commander as cm, protocol_manager as pm, protocol_request as pr  # noqa: E402
from core.context_manager import ContextManager  # noqa: E402


class NoBrain:
    """Fails the test if the brain is asked, unless an answer was prepared."""

    def __init__(self):
        self.intents = None

    def next_step(self, system, user, schema):
        """No brain for completing loose sentences either."""
        return None

    def get_intents(self, text, context=""):
        assert self.intents is not None, f"brain asked about: {text}"
        return self.intents

    def generate_response(self, *a, **k):
        raise AssertionError("brain asked to chat")


@pytest.fixture
def nova(tmp_path, monkeypatch):
    monkeypatch.setattr(pm, "_PROTOCOLS_FILE", tmp_path / "protocols.json")
    pm.save("work", [{"action": "OPEN_YOUTUBE", "parameters": {"query": ""}}])
    pm.save("dev", [{"action": "OPEN_YOUTUBE", "parameters": {"query": ""}}])
    monkeypatch.setattr(cm.workspace_manager, "_load", lambda: {"dev": {}, "research": {}})
    monkeypatch.setattr(cm.apps, "resolve", lambda n: object() if n in ("discord", "sober", "steam") else None)
    from core import spell
    monkeypatch.setattr(spell, "fix_name", lambda kinds, name: name)
    asked, ran = [], []
    c = cm.Commander(NoBrain(), ContextManager(5), confirm_callback=lambda q: asked.append(q) or False)
    c.asked, c.ran = asked, ran
    monkeypatch.setattr(c, "_habit_offer", lambda: "")
    monkeypatch.setattr(c.tracker, "get_startup_suggestion", lambda: [])
    monkeypatch.setattr(c.tracker, "record", lambda *a: None)
    monkeypatch.setattr(c, "_do_open_youtube", lambda q: ran.append("youtube") or cm.CommandResult(True, "ok"))
    monkeypatch.setattr(c, "_do_workspace_load", lambda n: ran.append(f"workspace {n}") or cm.CommandResult(True, "ok"))
    from core import context_graph
    monkeypatch.setattr(context_graph, "update_mode", lambda *a, **k: None)
    return c


OPEN_BOTH = [{"action": "OPEN_APP", "parameters": {"app": "discord"}}, {"action": "OPEN_APP", "parameters": {"app": "sober"}}]


def test_hi_is_plain_and_needs_no_brain(nova):
    said = nova.handle("hi").speech_text
    assert said.startswith("Good ") and "Christmas" not in said


def test_run_work_after_listing_protocols(nova):
    nova.handle("list my protocolsd")
    assert "Protocol work complete" in nova.handle("run work").speech_text
    assert nova.ran == ["youtube"]


def test_same_name_follows_the_conversation(nova):
    nova.handle("run dev")
    nova.handle("load dev")
    assert nova.ran == ["youtube", "youtube"]       # protocols were the topic
    nova._thread._topic = ""
    nova.handle("load dev")
    assert nova.ran[-1] == "workspace dev"


def test_new_protocol_asks_name_then_steps_and_never_reuses_the_last_command(nova):
    nova.handle("run work protocol")
    assert "call" in nova.handle("add a new protocol").speech_text
    assert "What should the gaming protocol do" in nova.handle("call it gaming").speech_text
    assert pm.get("gaming") is None
    nova.handle("open discord and sober")
    assert pm.get("gaming") == OPEN_BOTH


def test_new_protocol_in_one_sentence(nova):
    nova.handle("run work protocol")
    said = nova.handle("add a newprotocol to open discord and sober called gaming ").speech_text
    assert pm.get("gaming") == OPEN_BOTH and pm.get("new protocol") is None
    assert "open discord, open sober" in said


def test_save_that_still_means_the_last_command(nova):
    nova._last_intents = OPEN_BOTH
    nova.handle("save that as protocol late night")
    assert pm.get("late night") == OPEN_BOTH


def test_replacing_a_protocol_asks_and_no_keeps_it(nova):
    nova.handle("make a protocol called work to open discord")
    assert nova.asked and pm.get("work")[0]["action"] == "OPEN_YOUTUBE"


def test_steps_the_brain_cannot_name_are_not_saved(nova):
    nova.llm.intents = [{"action": "UNKNOWN", "parameters": {}}]
    assert not nova.handle("make a protocol called odd to frobnicate the lamp").success
    assert pm.get("odd") is None


def test_protocol_cannot_run_itself(nova):
    pm.save("a", [{"action": "EXECUTE_PROTOCOL", "parameters": {"name": "b"}}])
    pm.save("b", [{"action": "EXECUTE_PROTOCOL", "parameters": {"name": "a"}}])
    assert not nova._do_execute_protocol("a").success


def test_unrelated_reply_drops_the_question(nova):
    nova.handle("add a new protocol")
    nova.handle("list my protocols")
    assert nova._pending_protocol is None


@pytest.mark.parametrize("text", ["add discord to the work protocol", "add a step to work protocol", "list my protocols",
                                  "what is a protocol", "delete the rest protocol", "rename work protocol to focus"])
def test_other_protocol_commands_are_not_creation(text):
    assert pr.parse(text) is None


@pytest.mark.parametrize("text,lo", [
    ("what was open last night at 11pm", datetime(2026, 12, 25, 22, 55)),
    ("what was open last night at 9:50", datetime(2026, 12, 25, 21, 45)),
    ("what was open last night at 1am", datetime(2026, 12, 26, 0, 55)),
    ("which apps were open yesterday at 2 pm", datetime(2026, 12, 25, 13, 55))])
def test_clock_time_is_respected(text, lo):
    q = ah.parse_query(text)
    assert ah.window(q["when"], datetime(2026, 12, 26, 13, 13))[0] == lo


def test_eleven_pm_when_everything_was_closed():
    s = ah.AppSession("x.Opera", datetime(2026, 12, 25, 21, 1), datetime(2026, 12, 25, 22, 19), "", "b", False)
    assert ah.answer("list", "last night at 11pm", now=datetime(2026, 12, 26, 13, 13), data=[s]).startswith("Nothing was open")


@pytest.mark.parametrize("before,text,action,name", [
    ([], "delete research workspace", "WORKSPACE_OP", "research"),
    ([], "delete the research workspace", "WORKSPACE_OP", "research"),
    ([], "delete workspace research", "WORKSPACE_OP", "research"),
    (["list my workspaces"], "delete research", "WORKSPACE_OP", "research"),
    (["list my workspaces"], "delete the dev one", "WORKSPACE_OP", "dev"),
    (["list my protocols"], "delete dev", "MEMORY_OP", "dev"),
    ([], "delete the work protocol", "MEMORY_OP", "work")])
def test_deleting_by_name_follows_the_conversation(nova, monkeypatch, before, text, action, name):
    for b in before:
        nova.handle(b)
    seen = []
    monkeypatch.setattr(nova, "_dispatch", lambda i, t: seen.append(i) or cm.CommandResult(True, "ok"))
    nova.handle(text)
    p = seen[0]["parameters"]
    assert (seen[0]["action"], p.get("name") or p.get("target")) == (action, name)


def test_delete_without_context_is_not_taken_for_a_workspace(nova):
    assert cm._delete_routine("delete research", "") is None      # may be a folder


def test_deleting_a_protocol_asks_and_no_keeps_it(nova):
    nova.handle("delete the work protocol")
    assert nova.asked and pm.get("work")


def test_also_delete_right_after_a_list(nova):
    nova.handle("list my workspaces")
    nova.handle("also delete research")
    assert nova.asked == ["Delete the research workspace?"]


def test_an_order_is_never_answered_with_talk(nova):
    nova.llm.intents = [{"action": "ANSWER", "parameters": {}, "response_text": "Sir, it has been purged."}]
    r = nova.handle("delete blorp")
    assert not r.success and "haven't done anything" in r.speech_text


@pytest.mark.parametrize("reply,false_claim", [
    ("Sir, the 'chill' workspace has been purged from your GNOME session as requested.", True),
    ("I've deleted the folder.", True), ("I have opened Discord for you.", True),
    ("Pluto has been removed from the list of planets.", False), ("Octopuses have three hearts.", False),
    ("The Suez Canal was opened in 1869.", False)])
def test_chat_cannot_claim_actions(reply, false_claim):
    from core.llm_manager import _FALSE_CLAIM
    assert bool(_FALSE_CLAIM.search(reply)) is false_claim


def test_old_working_on_notes_are_not_told_to_the_brain(tmp_path, monkeypatch):
    import json
    from core import session_memory as sm
    f = tmp_path / "m.json"
    entry = {"last_accessed": "2026-05-31T00:50:57", "access_count": 1, "tags": []}
    f.write_text(json.dumps([
        {**entry, "id": "1", "type": "context", "content": "Currently working on: Ducati", "created_at": "2026-05-31T00:50:57"},
        {**entry, "id": "2", "type": "context", "content": "Currently working on: NOVA", "created_at": datetime.now().isoformat()},
        {**entry, "id": "3", "type": "fact", "content": "Studies networks", "created_at": "2026-05-31T00:50:57"}]))
    monkeypatch.setattr(sm, "_DATA_PATH", f)
    block = sm.get_context_block()
    assert "Ducati" not in block and "NOVA" in block and "networks" in block


@pytest.fixture
def many(nova, monkeypatch):
    """Protocols: work, dev, rest. Workspaces: internship, chill, dev, gaming. Records what would run."""
    pm.save("rest", [])
    monkeypatch.setattr(cm.workspace_manager, "_load", lambda: {k: {} for k in ("internship", "chill", "dev", "gaming")})
    monkeypatch.setattr(cm, "_is_known_name", lambda n: n in ("discord", "opera", "spotify", "dev", "work"))
    nova.seen = []

    def dispatch(i, t):
        p = i["parameters"]
        nova.seen.append((i["action"], p.get("name") or p.get("target") or p.get("app")))
        kind = {"WORKSPACE_OP": "workspace", "MEMORY_OP": "protocol", "EXECUTE_PROTOCOL": "protocol"}.get(i["action"], "")
        return cm.CommandResult(True, f"{kind} done")
    monkeypatch.setattr(nova, "_dispatch", dispatch)
    return nova


W, P = "WORKSPACE_OP", "MEMORY_OP"


@pytest.mark.parametrize("talk,expected", [
    (["delete internship workspace", "ALSO delete chill"], (W, "chill")),
    (["delete internship workspace", "also delete dev"], (W, "dev")),
    (["delete the rest protocol", "also delete dev"], (P, "dev")),
    (["delete the rest protocol", "also delete chill"], (W, "chill")),      # no such protocol: the workspace, and it asks
    (["delete internship workspace", "also chill"], (W, "chill")),
    (["delete internship workspace", "chill as well"], (W, "chill")),
    (["delete internship workspace", "and chill too"], (W, "chill")),
    (["delete internship workspace", "also chill", "also dev"], (W, "dev")),
    (["delete internship workspace", "same for gaming"], (W, "gaming")),
    (["delete internship workspace", "also the rest protocol"], (P, "rest")),
    (["close discord", "also opera"], ("CLOSE_APP", "opera")),
    (["list my workspaces"] + ["mute", "unmute"] * 3 + ["also delete dev"], (W, "dev"))])
def test_also_carries_action_and_kind(many, talk, expected):
    for t in talk:
        many.handle(t)
    assert many.seen[-1] == expected


def test_several_at_once(many):
    many.handle("list my workspaces")
    many.handle("delete chill and gaming")
    assert many.seen[-2:] == [(W, "chill"), (W, "gaming")]


@pytest.mark.parametrize("text", ["also what time is it", "thanks too", "also blorp", "and you too", "also it"])
def test_also_does_not_grab_other_sentences(many, text):
    many.handle("close discord")
    assert many._thread.carry(text, cm._is_known_name) is None


def test_talking_about_a_folder_ends_the_workspace_topic(many):
    many.handle("list my workspaces")
    many._thread.note("open my internship folder", "ok")
    assert cm._delete_routine("delete internship", many._thread.topic) is None
