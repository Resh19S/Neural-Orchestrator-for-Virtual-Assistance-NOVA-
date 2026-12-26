"""Loose sentences: what NOVA remembers, what it checks, and when it asks. The brain is fake."""
import json
import time

import pytest

from core import commander as cm
from core import protocol_manager, understanding, workspace_manager
from core.context_manager import ContextManager

WORK = {n: {"apps": ["discord"], "folders": [], "urls": [], "vscode": []} for n in ("chill", "dev", "gaming")}


class Brain:
    """Replies with prepared meanings and keeps what it was told."""

    def __init__(self):
        self.replies, self.saw = [], []

    def next_step(self, system, user, schema):
        self.saw.append(user)
        return json.dumps(self.replies.pop(0)) if self.replies else None

    def get_intents(self, text, context=""):
        return [{"action": "ANSWER", "parameters": {"answer": "Hm."}, "confidence": 0.9, "response_text": "Hm."}]

    def generate_response(self, *a, **k):
        return "All good."

    def __getattr__(self, name):
        return lambda *a, **k: ""


def means(kind, *commands, reply=""):
    return {"meaning": "", "kind": kind, "commands": list(commands), "reply": reply}


@pytest.fixture
def nova(monkeypatch, tmp_path):
    monkeypatch.setattr(workspace_manager, "_FILE", tmp_path / "w.json", raising=False)
    store = {"workspace": json.loads(json.dumps(WORK)), "protocol": {"dev": [], "rest": []}}
    monkeypatch.setattr(workspace_manager, "_load", lambda: json.loads(json.dumps(store["workspace"])))
    monkeypatch.setattr(workspace_manager, "_save", lambda d: store.__setitem__("workspace", d) or True)
    monkeypatch.setattr(protocol_manager, "_load", lambda: json.loads(json.dumps(store["protocol"])))
    monkeypatch.setattr(protocol_manager, "_save", lambda d: store.__setitem__("protocol", d) or True, raising=False)
    did, asked = [], []
    monkeypatch.setattr(cm.apps, "open_app", lambda n: did.append(f"open {n}") or True)
    monkeypatch.setattr(cm.apps, "close_app", lambda n: did.append(f"close {n}") or True)
    c = cm.Commander(Brain(), ContextManager(5), confirm_callback=lambda q: asked.append(q) or c.yes)
    c.yes, c.did, c.asked, c.store = True, did, asked, store
    monkeypatch.setattr(c, "_habit_offer", lambda: "")
    monkeypatch.setattr(c.tracker, "record", lambda *a: None)
    return c


def test_loose_sentence_runs_as_complete_command(nova):
    nova.handle("list my workspaces")
    nova.llm.replies = [means("command", "delete the chill workspace")]
    nova.handle("nah chill can go")
    assert "chill" not in nova.store["workspace"]
    assert "Last list shown: workspaces: 1 chill, 2 dev, 3 gaming" in nova.llm.saw[0]


def test_undo_puts_the_same_content_back(nova):
    nova.handle("delete the chill workspace")
    nova.llm.replies = [means("command", "restore the chill workspace")]
    nova.handle("wait no bring that back")
    assert nova.store["workspace"]["chill"] == WORK["chill"]
    assert "undo: restore the chill workspace" in nova.llm.saw[0]


def test_invented_name_becomes_a_question(nova):
    nova.handle("list my workspaces")
    nova.llm.replies = [means("command", "delete the movies workspace")]
    r = nova.handle("that one can go")
    assert "?" in r.speech_text and len(nova.store["workspace"]) == 3


def test_unclear_asks_and_does_nothing(nova):
    nova.handle("list my workspaces")
    nova.llm.replies = [means("unclear", reply="Which one, chill or dev?")]
    assert nova.handle("remove the other one").speech_text == "Which one, chill or dev?"
    assert len(nova.store["workspace"]) == 3


def test_closing_from_a_loose_sentence_asks_first(nova):
    nova.handle("open discord")
    nova.yes = False
    nova.llm.replies = [means("command", "close discord")]
    nova.handle("actually not that")
    assert nova.asked == ["Close discord?"] and nova.did == ["open discord"]


def test_two_stores_with_the_same_name(nova):
    r = nova.handle("delete dev")
    assert "protocol or the dev workspace" in r.speech_text and "dev" in nova.store["workspace"]


def test_clear_commands_never_reach_the_brain(nova):
    nova.handle("list my workspaces")
    nova.handle("open discord")
    nova.handle("delete the dev workspace")
    assert nova.llm.saw == [] and "dev" not in nova.store["workspace"]


def test_old_facts_are_not_pointed_at(nova, monkeypatch):
    nova.handle("open discord")
    later = time.monotonic() + understanding.POINT_BACK_S + 1
    monkeypatch.setattr(understanding.time, "monotonic", lambda: later)
    assert not understanding.is_loose("close it", nova.memory, False)


def test_the_before_a_name_is_not_part_of_it():
    assert cm._fix_entity_typos("WORKSPACE_LOAD", {"name": "the gaming"})["name"] == "gaming"


def test_same_with_does_not_repeat_what_is_done(nova):
    nova.handle("open discord")
    nova.llm.replies = [means("command", "open discord", "open vlc")]
    nova.handle("same with vlc")
    assert nova.did == ["open discord", "open vlc"]


def test_the_other_one(nova):
    nova.handle("open discord")
    nova.handle("open vlc")
    assert nova.memory.pointers() == ("vlc", "discord")
    nova.handle("list my workspaces")
    nova.llm.replies = [means("command", "delete the dev workspace")]
    assert "?" in nova.handle("get rid of the other one").speech_text
    assert "dev" in nova.store["workspace"]


def test_again_repeats_the_step(nova):
    nova.memory._note("SET_VOLUME", {}, "Volume set to 60% (50% → 60%)")
    assert "again: set volume to 70" in nova.memory.facts()


def test_restore_of_a_closed_app_opens_it(nova):
    nova.handle("close vlc")
    nova.llm.replies = [means("command", "restore the vlc workspace")]
    nova.handle("oh i needed that")
    assert nova.did == ["close vlc", "open vlc"]


def test_pointing_at_nothing_in_particular_asks(nova):
    nova.handle("list my workspaces")
    nova.llm.replies = [means("command", "delete the gaming workspace")]
    assert "?" in nova.handle("scrap that thing").speech_text
    assert "gaming" in nova.store["workspace"]


def test_what_did_you_do_comes_from_the_record(nova):
    assert "haven't done anything" in nova.handle("what did you just do").speech_text
    nova.handle("open discord")
    nova.handle("delete the gaming workspace")
    assert nova.handle("what did you just do?").speech_text == "I deleted the gaming workspace, Sir."
    assert nova.handle("what have you done so far").speech_text == "I opened discord, then deleted the gaming workspace, Sir."


def test_a_kept_app_is_not_closed(nova):
    nova.handle("open vlc")
    nova.handle("open discord")
    nova.llm.replies = [means("command", "close discord", "close vlc")]
    nova.handle("leave discord, the other can close")
    assert nova.did[2:] == ["close vlc"]


def test_an_opened_app_that_can_go_is_closed_not_deleted(nova):
    nova.handle("open discord")
    nova.llm.replies = [means("command", "delete the discord workspace")]
    nova.handle("discord can go")
    assert nova.did[1:] == ["close discord"] and nova.asked == ["Close discord?"]


def test_saved_name_that_is_also_an_order(nova):
    nova.store["workspace"]["research"] = WORK["dev"]
    nova.handle("list my workspaces")
    nova.llm.replies = [means("command", "delete the research workspace")]
    nova.handle("yeah research has to go")
    assert "research" not in nova.store["workspace"]


def test_close_it_needs_no_brain_and_no_question(nova):
    nova.handle("open discord")
    nova.handle("actually close it")
    assert nova.did == ["open discord", "close discord"] and nova.llm.saw == [] and nova.asked == []


def test_question_copied_from_an_example_is_not_used(nova):
    nova.handle("open discord")
    nova.llm.replies = [means("question", "how tall is k2")]
    assert understanding.understand("and what about japan", nova.memory, nova.llm.next_step, lambda n: False) is None


def test_folder_in_files(nova, monkeypatch):
    seen = []
    monkeypatch.setattr(nova, "_perform", lambda i, t: seen.append((i["action"], i["parameters"])) or cm.CommandResult(True, "ok"))
    nova.handle("open the nova folder in files")
    assert seen[0][0] == "OPEN_FOLDER" and "nova" in str(seen[0][1]).lower()


def test_deleting_is_never_an_extra(nova):
    nova.handle("open discord")
    wipe = [f"delete the {n} workspace" for n in WORK]
    nova.llm.replies = [means("command", "close discord", *wipe)]
    nova.handle("ok that's enough of it")
    assert nova.did[1:] == ["close discord"] and len(nova.store["workspace"]) == 3
    nova.llm.replies = [means("command", *wipe)]
    assert "?" in nova.handle("ok that's enough of it").speech_text and len(nova.store["workspace"]) == 3


def test_an_impossible_answer_gets_one_more_try(nova):
    nova.handle("open vlc")
    nova.llm.replies = [means("command", "open the vlc workspace in vs code"), means("command", "open discord")]
    nova.handle("and discord while you're there")
    assert nova.did == ["open vlc", "open discord"] and "Not possible" in nova.llm.saw[1]
