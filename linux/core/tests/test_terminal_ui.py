"""The terminal look: plain when piped, tidy when animated, never in the way of the work."""
import io
import re
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import terminal_ui as tu  # noqa: E402


class Screen(io.StringIO):
    def isatty(self):
        return True


@pytest.fixture
def ui(monkeypatch):
    monkeypatch.setenv("TERM", "xterm-256color")
    monkeypatch.setenv("COLORTERM", "truecolor")
    monkeypatch.delenv("NO_COLOR", raising=False)
    monkeypatch.delenv("NOVA_MOTION", raising=False)
    return tu.TerminalUI(Screen())


def test_piped_output_is_plain():
    out = io.StringIO()
    ui = tu.TerminalUI(out)
    ui.intro("brain ready")
    ui.reply("Hello")
    assert ui.think(lambda: 5) == 5
    assert "\x1b" not in out.getvalue() and "🤖 Hello" in out.getvalue()


def test_quick_work_shows_no_light(ui):
    assert ui.think(lambda: "x") == "x"
    assert ui.out.getvalue() == "\x1b[?25h"


def test_slow_work_shows_the_light_then_clears_it(ui):
    ui.think(lambda: time.sleep(0.4))
    shown = ui.out.getvalue()
    assert any(0x2800 < ord(c) < 0x2900 for c in shown) and shown.endswith("\r\x1b[K\x1b[?25h")


def test_errors_and_ctrl_c_pass_through_and_the_cursor_returns(ui):
    for error in (ValueError, KeyboardInterrupt):
        with pytest.raises(error):
            ui.think(lambda: (_ for _ in ()).throw(error()))
        assert ui.out.getvalue().endswith("\x1b[?25h")


def test_the_light_stays_away_while_asking(ui, monkeypatch):
    seen = []

    def answer(prompt):
        time.sleep(0.1)
        before = ui.out.getvalue()
        time.sleep(0.2)
        seen.append(before == ui.out.getvalue())
        return "y"
    monkeypatch.setattr("builtins.input", answer)
    assert ui.think(lambda: time.sleep(0.3) or ui.confirm("Delete x?")) is True
    assert seen == [True]


def on_screen(text: str) -> str:
    """What is left on screen after cursor moves and overwriting."""
    rows, r, c = [[]], 0, 0
    for tok in re.findall(r"\x1b\[[?0-9;]*[a-zA-Z]|.|\n", text):
        if tok == "\n":
            r, c = r + 1, 0
        elif tok == "\r":
            c = 0
        elif tok[0] == "\x1b":
            n = int(tok[2:-1]) if tok[2:-1].isdigit() else 0
            r, c = r - n * (tok[-1] == "A"), c - n * (tok[-1] == "D")
            if tok[-1] == "K":
                del rows[r][c:]
        else:
            rows[r] += [" "] * (c + 1 - len(rows[r]))
            rows[r][c] = tok
            c += 1
        while len(rows) <= r:
            rows.append([])
    return "\n".join("".join(x).rstrip() for x in rows)


def test_long_reply_decodes_completely_and_quickly(ui):
    text = "word " * 300
    start = time.monotonic()
    ui.reply(text)
    assert time.monotonic() - start < 2.5
    assert on_screen(ui.out.getvalue()).split()[1:] == text.split()


def test_burst_ends_as_the_name():
    from terminal_burst import END, HEIGHT, WIDTH, Burst
    show = Burst()
    for i in range(100):
        grid = show.frame(i * 0.03)
        assert len(grid) == HEIGHT and all(len(row) == WIDTH for row in grid)
    last = ["".join("#" if ch == "█" else " " for ch, _ in row) for row in show.frame(END)]
    assert last[4].strip() == "##      ##    ######    ##      ##    ######"


def test_burst_fits_or_falls_back(ui, monkeypatch):
    import os as _os
    monkeypatch.setattr(tu.shutil, "get_terminal_size", lambda: _os.terminal_size((40, 10)))
    ui.intro("ready")
    assert "▀▄▀" in on_screen(ui.out.getvalue()) and "ready" in ui.out.getvalue()
