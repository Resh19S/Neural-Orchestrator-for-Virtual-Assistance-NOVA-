"""The full-screen display: keys, questions, long answers and readings, without a terminal or a brain."""
import io
import sys
import threading
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from hud import app  # noqa: E402
from hud.orb import Orb  # noqa: E402
from hud.stats import Card, Stats, read_card  # noqa: E402


class Brain:
    url, phase, calls = "http://127.0.0.1:8090", "", 0

    def is_available(self, refresh=False):
        return True


@pytest.fixture
def hud():
    h = app.Hud(lambda t: (f"did {t}", True), lambda: "Good evening, Sir.", Brain(), out=io.StringIO())
    h._running = True
    threading.Thread(target=h._work, daemon=True).start()
    yield h
    h._running = False


def screen(h, cols=110, rows=36):
    return ["".join(ch for ch, _ in row) for row in h.picture(cols, rows)]


def until(check, seconds=3):
    end = time.monotonic() + seconds
    while not check() and time.monotonic() < end:
        time.sleep(0.01)
    assert check()


def test_typing_editing_and_running(hud):
    hud.feed("opne\x7f\x7f\x7fpen discord\r")
    until(lambda: any(m["who"] == "nova" for m in hud.chat))
    assert [m["text"] for m in hud.chat] == ["open discord", "did open discord"]
    assert hud.last.startswith("quick")
    hud.feed("\x1b[A")
    assert hud.line.text == "open discord"


def test_arrow_split_over_two_reads_and_paste(hud):
    hud.feed("ab\x1b[")
    hud.feed("Dc")
    assert hud.line.text == "acb"
    hud.line.set("")
    hud.feed("\x1b[200~one\ntwo")
    hud.feed("\x1b[201~")
    assert hud.line.text == "one two" and not hud.chat      # a pasted new line does not run anything


@pytest.mark.parametrize("typed,expected", [("yes\r", True), ("\r", False), ("no\r", False), ("\x1b", False), ("\x03", False)])
def test_questions(hud, typed, expected, monkeypatch):
    monkeypatch.setattr(app, "ANSWER_GUARD_S", 0)
    hud.feed("half typed")
    got = []
    t = threading.Thread(target=lambda: got.append(hud.confirm("Delete notes.txt?")))
    t.start()
    until(lambda: hud._question)
    assert "Delete notes.txt?" in "\n".join(screen(hud)) and hud.mode() == "ask"
    hud.feed(typed)
    t.join(2)
    assert got == [expected] and hud.line.text == "half typed"


def test_enter_pressed_just_before_a_question_does_not_answer_it(hud):
    t = threading.Thread(target=hud.confirm, args=("Delete everything?",))
    t.start()
    until(lambda: hud._question)
    hud.feed("yes\r")
    assert hud._question
    hud.feed("\x1b")
    t.join(2)


def test_brain_work_is_told_apart_from_quick_commands(hud):
    release = threading.Event()

    def slow(text):
        hud.brain.calls, hud.brain.phase = hud.brain.calls + 1, "thinking"
        release.wait(3)
        hud.brain.phase = ""
        return "done", True
    hud.handle = slow
    hud.feed("why is the sky blue\r")
    until(lambda: hud.mode() == "brain")
    assert "T H I N K I N G" in "\n".join(screen(hud))
    release.set()
    until(lambda: hud.last)
    assert hud.last.startswith("brain")


def test_ctrl_c_drops_the_answer_then_leaves(hud):
    release = threading.Event()
    hud.handle = lambda t: (release.wait(3) and "late answer", True)
    hud.feed("slow\r")
    until(lambda: hud._job)
    assert hud.feed("\x03")
    release.set()
    until(lambda: not hud._job)
    assert "late answer" not in [m["text"] for m in hud.chat]
    assert not hud.feed("\x03")
    assert not hud.feed("quit\r")


def test_long_answer_starts_at_its_beginning_and_scrolls(hud, monkeypatch):
    monkeypatch.setattr(app, "REVEAL_S", 0)
    hud._say("nova", "\n".join(f"line {i:02d}" for i in range(40)))
    text = "\n".join(screen(hud))
    assert "line 00" in text and "PgDn" in text and "line 39" not in text


def test_text_from_outside_cannot_control_the_terminal(hud):
    hud._say("nova", "a\x1b[2Jb\x1b]0;title\x07c\x08d")
    assert hud.chat[-1]["text"] == "abcd"


@pytest.mark.parametrize("cols,rows", [(80, 24), (110, 36), (200, 60), (81, 50)])
def test_every_size_fills_the_screen_exactly(hud, cols, rows):
    hud._say("nova", "Größe 日本語 🎤 " * 20)
    hud.stats.latest = Stats(6, 16, 50, 70, .06, 3.1, "VEGA", True, 80, False,
                             {"VEGA": Card(90, 80), "RX 6500": Card(asleep=True)})
    grid = hud.picture(cols, rows)
    assert len(grid) == rows
    for row in grid:
        assert len(row) == cols and sum(app.cells_of(c) for c, _ in row if c) == cols
    text = "\n".join("".join(c for c, _ in r) for r in grid)
    assert all(w in text for w in ("RAM", "asleep", "on VEGA", "3.1 GB"))


def test_orb_answers_to_typing_and_voice():
    def light(o):
        return sum(sum(rgb) for row in o.draw(60, 28) for ch, rgb in row if ch != " ")
    calm, typed, loud = Orb(), Orb(), Orb()
    for o in (calm, typed, loud):
        for _ in range(60):
            o.advance(0.05)
    typed.pulse(1, "x")
    loud.level = 1.0
    for o in (calm, typed, loud):
        o.advance(0.15)
    assert light(typed) > light(calm) and light(loud) > light(calm) and "X" in typed.letters


def test_verdict_and_sleeping_card(tmp_path):
    assert Stats(8, 16).verdict()[0] == "ok"
    assert Stats(15.2, 16).verdict() == ("danger", "MEMORY FULL")
    assert Stats(8, 16, cards={"RX 6500": Card(90, 97, 105)}).verdict() == ("danger", "RX 6500 TOO HOT")
    (tmp_path / "power").mkdir()
    (tmp_path / "power/runtime_status").write_text("suspended\n")
    (tmp_path / "gpu_busy_percent").write_text("50")
    assert read_card(tmp_path) == Card(asleep=True)


def test_side_columns_show_saved_things_and_shorten_when_low(hud):
    hud.stats.latest = Stats(6, 16, disks=[("LINUX", .3, 100)], apps=[("Opera GX", 4000), ("Discord", 60)],
                             workspaces=[("chill", 3)], protocols=[(f"p{i}", 1) for i in range(30)])
    for v in (0, .5, 1):
        hud.stats.history["cpu"].append(v)
    big = "\n".join(screen(hud, 130, 50))
    assert all(w in big for w in ("WORKSPACES", "chill", "Opera GX", "1h 06m", "LINUX", "more", "LOAD"))
    assert "WORKSPACES" not in "\n".join(screen(hud, 90, 30))
