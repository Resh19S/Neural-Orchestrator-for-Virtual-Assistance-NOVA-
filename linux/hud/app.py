"""
The full-screen display: orb in the middle, live numbers in the corners, the
conversation and the input line below.

Commands run one after another on a worker thread, so the picture never freezes. The
drawing thread owns the screen and the keyboard. Nothing typed is written to disk.

For voice later: hud.voice(level) with the loudness (0..1) of the microphone or of
NOVA's own voice makes the orb move with it.
"""

import codecs
import logging
import os
import queue
import random
import re
import select
import shutil
import signal
import sys
import termios
import textwrap
import threading
import time
import tty
import unicodedata
from typing import Callable, Optional

from hud.orb import PALETTES, SYMBOLS, Orb, mix
from hud.stats import Sampler, Stats

logger = logging.getLogger(__name__)

MIN_COLS, MIN_ROWS = 80, 24
FULL_COLS = 104             # from here on, whole columns of information
FPS_ACTIVE, FPS_IDLE, FPS_AWAY = 20, 10, 3      # away = another window is in front (a game)
ACTIVE_S = 4
REVEAL_S = 1.0
ANSWER_GUARD_S = 0.4        # keys pressed just before a question do not answer it
TEXT, DIM, FAINT = (214, 222, 235), (120, 130, 152), (72, 80, 100)
AMBER, ICE, RED, GREEN = (236, 150, 60), (96, 214, 255), (255, 92, 72), (110, 226, 160)
YES = ("y", "yes", "yeah", "yep", "sure", "do it")
_KEY = re.compile(r"\x1b\[200~(?P<paste>.*?)\x1b\[201~|\x1b\[[0-9;?]*[A-Za-z~]|\x1bO[A-Za-z]|\x1b.|.", re.S)
_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]|\x1b\][^\x07]*\x07")


def clean(text: str) -> str:
    """Text that cannot move the cursor or recolour the screen (web pages, file names)."""
    text = _ANSI.sub("", str(text)).replace("\t", "  ")
    return "".join(c for c in text if c == "\n" or unicodedata.category(c)[0] != "C")


def cells_of(ch: str) -> int:
    """How many cells a character takes."""
    if unicodedata.combining(ch) or ch in "\ufe0e\ufe0f":
        return 0
    return 2 if unicodedata.east_asian_width(ch) in "WF" else 1


class Line:
    """The input line: text, cursor, and the commands of this session."""

    def __init__(self):
        self.text, self.at = "", 0
        self.past: list[str] = []
        self._back = 0

    def set(self, text: str) -> None:
        self.text, self.at = text, len(text)

    def insert(self, s: str) -> None:
        self.text = self.text[:self.at] + s + self.text[self.at:]
        self.at += len(s)

    def take(self) -> str:
        """Enter: hand over the text and start a new line."""
        text = self.text.strip()
        if text and (not self.past or self.past[-1] != text):
            self.past.append(text)
        self._back = 0
        self.set("")
        return text

    def recall(self, step: int) -> None:
        """Arrow up (+1) and down (-1)."""
        self._back = max(0, min(len(self.past), self._back + step))
        self.set(self.past[-self._back] if self._back else "")

    def key(self, k: str) -> bool:
        """Editing keys. False if k is not one."""
        if k in ("\x7f", "\x08"):
            if self.at:
                self.text, self.at = self.text[:self.at - 1] + self.text[self.at:], self.at - 1
        elif k == "\x1b[3~":
            self.text = self.text[:self.at] + self.text[self.at + 1:]
        elif k in ("\x1b[D", "\x1bOD"):
            self.at = max(0, self.at - 1)
        elif k in ("\x1b[C", "\x1bOC"):
            self.at = min(len(self.text), self.at + 1)
        elif k in ("\x1b[H", "\x1bOH", "\x01"):
            self.at = 0
        elif k in ("\x1b[F", "\x1bOF", "\x05"):
            self.at = len(self.text)
        elif k == "\x15":
            self.set(self.text[self.at:])
            self.at = 0
        elif k == "\x17":
            head = re.sub(r"\S+\s*$", "", self.text[:self.at])
            self.text, self.at = head + self.text[self.at:], len(head)
        elif k in ("\x1b[A", "\x1bOA"):
            self.recall(1)
        elif k in ("\x1b[B", "\x1bOB"):
            self.recall(-1)
        else:
            return False
        return True


class Hud:
    """
    Hud(handle, greet, brain).run()

    handle(text) → (reply, ok); greet() → first message; brain = LLMManager.local, whose
    `phase` ("", "thinking", "cooling") and `calls` tell brain work from quick commands.
    """

    def __init__(self, handle: Callable[[str], tuple[str, bool]], greet: Callable[[], str], brain, out=None):
        self.handle, self.greet, self.brain = handle, greet, brain
        self.out = out or sys.stdout
        self.orb, self.line = Orb(), Line()
        self.stats = Sampler(lambda: brain.is_available(refresh=True), port=brain.url.rsplit(":", 1)[-1])
        self.chat: list[dict] = []          # {"who", "text", "ok", "at"}
        self.last = ""                      # how the last command was done
        self._jobs: queue.Queue = queue.Queue()
        self._lock = threading.Lock()
        self._job: Optional[dict] = None
        self._question: Optional[dict] = None
        self._alert = ("", 0.0)
        self._scroll = 0
        self._focused, self._running = True, False
        self._touched = time.monotonic()
        self._error_until = 0.0
        self._shown: list[str] = []
        self._pending = ""
        self._true = os.environ.get("COLORTERM", "") in ("truecolor", "24bit")

    # ── For other threads ───────────────────────────────────────────────────
    def confirm(self, question: str) -> bool:
        """Ask yes/no. Called from the worker; waits for the user's Enter."""
        if not self._running:
            return False
        q = {"text": clean(question), "event": threading.Event(), "answer": False, "at": time.monotonic(), "kept": self.line.text}
        self.line.set("")
        self._question = q
        while self._running and not q["event"].wait(0.2):
            pass
        return q["answer"]

    def alert(self, text: str) -> None:
        """A heads-up line above the conversation for a while."""
        self._alert = (clean(text).replace("\n", " "), time.monotonic() + 20)

    def voice(self, level: float) -> None:
        """Loudness 0..1 of the microphone or of NOVA's voice."""
        self.orb.level = max(0.0, min(1.0, level))
        self._touched = time.monotonic()

    def write(self, text: str) -> None:
        """Stream interface: stray prints and log warnings become a heads-up line."""
        if text.strip():
            self.alert(text.strip())

    def flush(self) -> None:
        """Part of the stream interface."""

    # ── Commands ────────────────────────────────────────────────────────────
    def _work(self) -> None:
        while True:
            text = self._jobs.get()
            job = {"text": text, "at": time.monotonic(), "calls": self.brain.calls, "dropped": False}
            self._job = job
            try:
                reply, ok = self.handle(text) if text is not None else (self.greet(), True)
            except Exception as e:
                logger.exception("command failed")
                reply, ok = f"Error: {e}", False
            took = time.monotonic() - job["at"]
            if text is not None:
                self.last = f"{'brain' if self.brain.calls > job['calls'] else 'quick'} {took:.1f}s"
            self._job = None
            if not job["dropped"]:
                self._say("nova", reply or "Done.", ok)

    def _say(self, who: str, text: str, ok: bool = True) -> None:
        with self._lock:
            self.chat = (self.chat + [{"who": who, "text": clean(text).strip(), "ok": ok, "at": time.monotonic()}])[-200:]
        self._scroll = 0
        self._touched = time.monotonic()
        if who == "nova":
            self.orb.pulse(0.9)
            if not ok:
                self._error_until = time.monotonic() + 2.5

    def mode(self) -> str:
        """What NOVA is doing: idle, quick, brain, ask or error."""
        if self._question:
            return "ask"
        if self._job:
            return "brain" if self.brain.phase else "quick"
        return "error" if time.monotonic() < self._error_until else "idle"

    # ── Keyboard ────────────────────────────────────────────────────────────
    def feed(self, data: str) -> bool:
        """Handle typed characters. False = the user wants to leave."""
        data, self._pending = self._pending + data, ""
        cut = re.search(r"\x1b(?:\[[0-9;?]*|O)?$|\x1b\[200~(?!.*\x1b\[201~).*$", data, re.S)
        if cut and cut.group(0) != "\x1b":      # the rest of this key has not arrived yet
            data, self._pending = data[:cut.start()], cut.group(0)
        for m in _KEY.finditer(data):
            if not self._press(m.group(0), m.group("paste")):
                return False
        return True

    def _press(self, k: str, paste: Optional[str]) -> bool:
        if k == "\x1b[I" or k == "\x1b[O":
            self._focused = k == "\x1b[I"
            return True
        self._touched = time.monotonic()
        if paste is not None:
            self.line.insert(" ".join(clean(paste).split()))
        elif k in ("\r", "\n"):
            return self._enter()
        elif k == "\x03":
            return self._ctrl_c()
        elif k == "\x04":
            return bool(self.line.text)
        elif k == "\x1b" and self._question:
            self._answer(False)
        elif k in ("\x1b[5~", "\x1b[6~"):
            self._scroll = max(0, self._scroll + (3 if k == "\x1b[5~" else -3))
        elif k == "\x0c":
            self._shown = []
        elif not self.line.key(k) and len(k) == 1 and k.isprintable():
            self.line.insert(k)
            self.orb.pulse(0.45, k)
        return True

    def _enter(self) -> bool:
        q = self._question
        if q:
            if time.monotonic() - q["at"] > ANSWER_GUARD_S:
                self._answer(self.line.text.strip().lower() in YES)
            return True
        text = self.line.take()
        if text.lower() in ("quit", "exit"):
            return False
        if text:
            self._say("you", text)
            self.orb.pulse(1.0)
            self._jobs.put(text)
        return True

    def _answer(self, yes: bool) -> None:
        q, self._question = self._question, None
        self._say("you", "yes" if yes else "no")
        self.line.set(q["kept"])
        q["answer"] = yes
        q["event"].set()

    def _ctrl_c(self) -> bool:
        """Say no, stop waiting, clear the line, or leave: whichever fits."""
        if self._question:
            self._answer(False)
        elif self._job and not self._job["dropped"]:
            self._job["dropped"] = True
            while not self._jobs.empty():
                self._jobs.get_nowait()
            self._say("nova", "I'll ignore that answer. Anything already started may still finish.", False)
        elif self.line.text:
            self.line.set("")
        else:
            return False
        return True

    # ── Picture ─────────────────────────────────────────────────────────────
    def picture(self, cols: int, rows: int) -> list[list[tuple[str, tuple]]]:
        """The whole screen as cells."""
        grid = [[(" ", TEXT)] * cols for _ in range(rows)]
        talk = max(5, min(12, rows // 4))
        orb_rows = rows - talk - 4
        full = cols >= FULL_COLS            # room for whole columns beside the orb
        side = min(34, 28 + (cols - FULL_COLS) // 8) if full else 26 if cols >= 96 else 22
        orb_cols = min(cols - 2 * side + (-6 if full else 10), orb_rows * 2 + 4)
        left = (cols - orb_cols) // 2
        for y, row in enumerate(self.orb.draw(orb_cols, orb_rows)):
            grid[y][left:left + orb_cols] = row
        s = self.stats.latest
        self._column(grid, 2, side, orb_rows, [("SYSTEM", self._system(s, side))] + ([
            ("LOAD", self._graphs((("CPU", "cpu", ICE), ("RAM", "ram", GREEN)), side)),
            ("DISKS", self._disks(s, side)), ("NETWORK", self._network(s)), ("OPEN NOW", self._apps(s, side))] if full else []))
        self._column(grid, cols - side - 2, side, orb_rows, [("COMPUTE", self._compute(s, side))] + ([
            ("HEAT", self._graphs((("CPU", "cpu_c", AMBER), ("RX", "gpu_c", RED)), side)),
            ("WORKSPACES", self._names(s.workspaces, side, "item")), ("PROTOCOLS", self._names(s.protocols, side, "step"))] if full else []))
        self._status(grid, orb_rows, cols)
        self._talk(grid, orb_rows + 1, talk, cols)
        self._input(grid, rows - 2, cols)
        return grid

    @staticmethod
    def _put(grid: list, x: int, y: int, text: str, rgb: tuple) -> int:
        """Write text; returns the column after it."""
        for ch in text:
            n = cells_of(ch)
            if not n:
                continue
            if not 0 <= y < len(grid) or x + n > len(grid[0]) or x < 0:
                break
            grid[y][x] = (ch, rgb)
            if n == 2:
                grid[y][x + 1] = ("", rgb)
            x += n
        return x

    def _column(self, grid: list, x: int, width: int, height: int, blocks: list) -> None:
        """Blocks under each other. The last one that fits is shortened, the rest are left out."""
        y = 1
        for title, lines in blocks:
            room = height - y - 1
            if not lines:
                continue
            if room < min(len(lines), 2):
                break
            if len(lines) > room:
                lines = lines[:room - 1] + [[(f"+ {len(lines) - room + 1} more", FAINT)]]
            self._panel(grid, x, y, width, title, lines)
            y += len(lines) + 2

    def _graphs(self, wanted: tuple, width: int) -> list:
        """The last minutes as small braille graphs, two rows each."""
        lines = []
        for name, key, rgb in wanted:
            cells = width - 5
            values = list(self.stats.history[key])[-cells * 2:]
            values = [0.0] * (cells * 2 - len(values)) + values
            for row in (1, 0):
                text = ""
                for i in range(0, cells * 2, 2):
                    bits = 0
                    for side, v in enumerate(values[i:i + 2]):
                        dots = max(1 if v else 0, round(max(0.0, min(1.0, v)) * 8)) - row * 4
                        bits |= sum((0x40, 0x04, 0x02, 0x01)[d] << (0, (1, 3, 3, 3)[d])[side] for d in range(max(0, min(4, dots))))
                    text += chr(0x2800 + bits)
                lines.append([(f"{name if row else '':<5}", DIM), (text, rgb)])
        return lines

    def _disks(self, s: Stats, width: int) -> list:
        """How full each drive is."""
        return [[(f"{name:<8}", DIM), *self._bar(used, width - 14, 0.85, 0.95), (f" {free:4.0f}G", TEXT), ("", FAINT)]
                for name, used, free in s.disks]

    @staticmethod
    def _network(s: Stats) -> list:
        """Speed now, and how long the laptop has been on."""
        hours, minutes = int(s.uptime // 3600), int(s.uptime % 3600 // 60)
        return [[("DOWN ", DIM), (f"{s.down:5.1f} MB/s", TEXT)], [("UP   ", DIM), (f"{s.up:5.1f} MB/s", TEXT)],
                [("ON FOR ", DIM), (f"{hours}h {minutes:02d}m", TEXT)]]

    @staticmethod
    def _names(items: list, width: int, unit: str) -> list:
        """Saved protocols or workspaces with their size."""
        rows = []
        for name, count in items:
            size = f"{count} {unit}{'s' * (count != 1)}"
            name = clean(name)[:width - 11]
            rows.append([("· ", AMBER), (f"{name:<{width - 10}}", TEXT), (f"{size:>8}", FAINT)])
        return rows

    @staticmethod
    def _apps(s: Stats, width: int) -> list:
        """Open apps and for how long."""
        rows = []
        for name, age in s.apps:
            m = int(age // 60)
            since = f"{m // 60}h {m % 60:02d}m" if m >= 60 else f"{m}m"
            name = clean(name)[:width - 11]
            rows.append([("· ", ICE), (f"{name:<{width - 10}}", TEXT), (f"{since:>8}", FAINT)])
        return rows

    def _panel(self, grid: list, x: int, y: int, width: int, title: str, lines: list) -> None:
        """A corner block: title with a thin rule, then rows of (text, colour) pieces."""
        accent = PALETTES[self.mode()][1]
        self._put(grid, x, y, title, accent)
        self._put(grid, x + len(title) + 1, y, "─" * (width - len(title) - 1), FAINT)
        for n, pieces in enumerate(lines, 1):
            for cx in range(x, x + width):      # keep the orb out from behind the text
                grid[y + n][cx] = (" ", TEXT)
            at = x
            for text, rgb in pieces:
                at = self._put(grid, at, y + n, text, rgb)

    @staticmethod
    def _bar(part: float, width: int, warn: float = 0.8, bad: float = 0.92) -> list:
        """A thin meter that turns amber, then red."""
        part = max(0.0, min(1.0, part))
        full = round(part * width)
        return [("━" * full, RED if part >= bad else AMBER if part >= warn else ICE), ("━" * (width - full), FAINT)]

    def _system(self, s: Stats, width: int) -> list:
        """Memory and processor, and how much of it NOVA causes."""
        bar = width - 13
        hot = s.cpu_c or 0
        level, reason = s.verdict()
        rows = [
            [("RAM ", DIM), *self._bar(s.ram_used / s.ram_total if s.ram_total else 0, bar),
             (f" {s.ram_used:4.1f}", TEXT), (f"/{s.ram_total:.0f}G", DIM)],
            [("CPU ", DIM), *self._bar(s.cpu / 100, bar, 0.85, 0.97), (f" {s.cpu:3.0f}%", TEXT),
             (f" {hot:.0f}°" if hot else "", RED if hot >= 95 else AMBER if hot >= 88 else DIM)],
            [("NOVA  ", DIM), (f"{s.nova_gb * 1000:.0f} MB", TEXT)],
            [("BRAIN ", DIM), (f"{s.brain_gb:.1f} GB" if s.brain_on else "off", TEXT if s.brain_on else FAINT)],
            [("● ", {"ok": GREEN, "heavy": AMBER, "danger": RED}[level]), (reason, TEXT if level == "ok" else AMBER if level == "heavy" else RED)],
        ]
        if s.battery is not None:
            rows.append([("BATT  ", DIM), (f"{s.battery}%{' charging' if s.charging and s.battery < 100 else ''}",
                                           RED if s.battery <= 20 and not s.charging else TEXT)])
        return rows

    def _compute(self, s: Stats, width: int) -> list:
        """Both graphics cards, which one the brain is on, and what is running now."""
        rows = []
        for name, card in s.cards.items():
            mark = ("◆ ", ICE) if s.brain_on == name else ("  ", DIM)
            if card.asleep:
                rows.append([mark, (f"{name:<8}", DIM), ("asleep", FAINT)])
                continue
            room = card.limit - card.temp if card.limit and card.temp else 99
            rows.append([mark, (f"{name:<8}", DIM), *self._bar((card.busy or 0) / 100, width - 20, 1.1, 1.2),
                         (f" {card.busy or 0:3d}%", TEXT),
                         (f" {card.temp:.0f}°" if card.temp else "", RED if room <= 10 else AMBER if room <= 20 else DIM)])
        if s.brain_on and s.brain_ready:
            rows.append([("BRAIN ", DIM), (f"on {s.brain_on}", ICE)])
        else:
            rows.append([("BRAIN ", DIM), ("loading" if s.brain_on else "ready" if s.brain_ready else "not running", AMBER)])
        mode, job = self.mode(), self._job
        took = f" {time.monotonic() - job['at']:.0f}s" if job else ""
        now = {"idle": ("idle", DIM), "error": ("problem", RED), "ask": ("waiting for you", AMBER), "quick": (f"quick command{took}", AMBER),
               "brain": ((f"cooling GPU{took}" if self.brain.phase == "cooling" else f"brain{took}"), ICE)}[mode]
        rows.append([("NOW   ", DIM), now])
        if self.last:
            rows.append([("LAST  ", DIM), (self.last, TEXT)])
        waiting = self._jobs.qsize()
        if waiting:
            rows.append([("NEXT  ", DIM), (f"{waiting} waiting", TEXT)])
        return rows

    def _status(self, grid: list, y: int, cols: int) -> None:
        """One word under the orb, or a heads-up."""
        text, until = self._alert
        if text and time.monotonic() < until:
            room = cols - 6
            text = text if len(text) <= room else text[:room - 1] + "…"
            self._put(grid, (cols - len(text)) // 2, y, text, AMBER)
            return
        mode = self.mode()
        word = {"idle": "R E A D Y", "quick": "W O R K I N G", "brain": "T H I N K I N G", "ask": "C O N F I R M", "error": "P R O B L E M"}[mode]
        self._put(grid, (cols - len(word)) // 2, y, word, PALETTES[mode][1])

    def _talk(self, grid: list, y: int, rows: int, cols: int) -> None:
        """The conversation, newest at the bottom; a long answer starts at its beginning."""
        width = min(cols - 12, 100)
        x = (cols - width) // 2
        now, lines, start = time.monotonic(), [], 0
        with self._lock:
            chat = self.chat[-40:]
        for n, m in enumerate(chat):
            wrapped = [w for part in m["text"].splitlines() for w in (textwrap.wrap(part, width - 2) or [""])] or [""]
            total = sum(map(len, wrapped))
            seen = total
            if m["who"] == "nova" and now - m["at"] < REVEAL_S:
                seen = int(total * (now - m["at"]) / REVEAL_S)
                self.orb.pulse(0.12)
            start = len(lines)
            for i, w in enumerate(wrapped):
                part = w[:max(0, seen)]
                noise = "".join(c if c == " " else random.choice(SYMBOLS) for c in w[len(part):len(part) + 7]) if seen > -7 else ""
                seen -= len(w)
                last = n >= len(chat) - 2
                rgb = (TEXT if last else DIM) if m["who"] == "nova" else (AMBER if last else mix(AMBER, FAINT, 0.6))
                lines.append((m, i, part, noise, rgb))
        end = len(lines)
        if end - start > rows:                  # answer longer than the space: show its start
            end = start + rows
        end = max(min(rows, len(lines)), min(len(lines), end - self._scroll if self._scroll >= 0 else end))
        self._scroll = min(self._scroll, max(0, len(lines) - rows))
        for i, (m, first, part, noise, rgb) in enumerate(lines[max(0, end - rows):end]):
            if first == 0:
                mark = ("❯", AMBER) if m["who"] == "you" else ("◆", ICE if m["ok"] else RED)
                self._put(grid, x, y + i, *mark)
            after = self._put(grid, x + 2, y + i, part, rgb)
            self._put(grid, after, y + i, noise, ICE)
        if end < len(lines):
            self._put(grid, cols - 14, y + rows - 1, "PgDn: more", AMBER)

    def _input(self, grid: list, y: int, cols: int) -> None:
        """The line being typed, with its cursor."""
        width = min(cols - 12, 100)
        x = (cols - width) // 2
        self._put(grid, x, y - 1, "─" * width, FAINT)
        if self._question:
            q = self._question["text"].replace("\n", " ")
            room = width - 24
            x = self._put(grid, x, y, (q if len(q) <= room else q[:room - 1] + "…") + "  yes / no  ", PALETTES["ask"][1])
        x = self._put(grid, x, y, "❯ ", AMBER)
        room = max(8, (cols + width) // 2 - x - 1)
        skip = max(0, self.line.at - room)
        text = self.line.text[skip:skip + room]
        if not self.line.text and not self._question:
            self._put(grid, x + 1, y, "type a command", FAINT)
        for i, ch in enumerate(text + " "):
            here = i == self.line.at - skip
            if here and (ch == " " or not self._focused):
                x = self._put(grid, x, y, "▏" if ch == " " else ch, ICE)
            else:
                x = self._put(grid, x, y, ch, ICE if here else TEXT)
        hint = "quit to exit"
        self._put(grid, (cols - len(hint)) // 2, y + 1, hint, FAINT)

    def _code(self, rgb: tuple) -> str:
        r, g, b = rgb
        return f"\x1b[38;2;{r};{g};{b}m" if self._true else \
            f"\x1b[38;5;{16 + 36 * round(r / 51) + 6 * round(g / 51) + round(b / 51)}m"

    def paint(self, grid: list) -> str:
        """Cells → terminal codes, only for rows that changed."""
        rows, out = [], []
        for row in grid:
            line, now = [], None
            for ch, rgb in row:
                if ch != " " and ch and rgb != now:
                    line.append(self._code(rgb))
                    now = rgb
                line.append(ch)
            rows.append("".join(line))
        for y, line in enumerate(rows):
            if y >= len(self._shown) or self._shown[y] != line:
                out.append(f"\x1b[{y + 1};1H{line}")
        self._shown = rows
        return "\x1b[?2026h" + "".join(out) + "\x1b[0m\x1b[?2026l" if out else ""

    # ── Running ─────────────────────────────────────────────────────────────
    def run(self) -> None:
        """Take over the terminal until the user quits. Always gives it back."""
        fd = sys.stdin.fileno()
        before = termios.tcgetattr(fd)
        old_out, old_err = sys.stdout, sys.stderr
        old_term = signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
        decode = codecs.getincrementaldecoder("utf-8")("ignore")
        self._running = True
        try:
            tty.setraw(fd)
            self._send("\x1b[?1049h\x1b[?25l\x1b[?1004h\x1b[?2004h\x1b[2J")
            sys.stdout = sys.stderr = self
            self.stats.start()
            threading.Thread(target=self._work, daemon=True, name="hud-work").start()
            self._jobs.put(None)
            self._loop(fd, decode)
        finally:
            self._running = False
            self.stats.stop()
            sys.stdout, sys.stderr = old_out, old_err
            self._send("\x1b[?2004l\x1b[?1004l\x1b[?25h\x1b[0m\x1b[?1049l")
            termios.tcsetattr(fd, termios.TCSADRAIN, before)
            signal.signal(signal.SIGTERM, old_term)

    def _send(self, text: str) -> None:
        self.out.write(text)
        self.out.flush()

    def _loop(self, fd: int, decode) -> None:
        size, last = None, time.monotonic()
        while True:
            now = time.monotonic()
            active = self._job or self._question or now - self._touched < ACTIVE_S or self.orb.age < 3
            fps = FPS_ACTIVE if active else FPS_IDLE
            if not self._focused and self.orb.level == 0:
                fps = FPS_AWAY
            if select.select([fd], [], [], max(0.0, 1 / fps - (now - last)))[0]:
                data = os.read(fd, 4096)
                if not data or not self.feed(decode.decode(data)):
                    return
                if time.monotonic() - last < 1 / FPS_ACTIVE:
                    continue
            now = time.monotonic()
            cols, rows = shutil.get_terminal_size()
            if (cols, rows) != size:
                size, self._shown = (cols, rows), []
                self._send("\x1b[0m\x1b[2J")
            self.orb.mode = self.mode()
            self.orb.advance(now - last)
            last = now
            if cols < MIN_COLS or rows < MIN_ROWS:
                self._shown = []
                self._send(f"\x1b[2J\x1b[1;1HMake the window bigger ({MIN_COLS} x {MIN_ROWS}). Now {cols} x {rows}.\r\n> {self.line.text}")
            else:
                self._send(self.paint(self.picture(cols, rows)))


def fits() -> bool:
    """Can the full display run here?"""
    cols, rows = shutil.get_terminal_size()
    return sys.stdin.isatty() and sys.stdout.isatty() and cols >= MIN_COLS and rows >= MIN_ROWS \
        and os.environ.get("NOVA_HUD", "1") != "0"
