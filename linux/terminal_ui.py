"""
NOVA's look in the terminal: an exploding star that becomes the name, a wave while
it thinks, replies that decode out of symbols. Only the standard library.

Motion never delays work: quick commands show no spinner, a reply takes at most
REVEAL_S to appear, and pipes, NO_COLOR or `dumb` terminals get plain text.
Ctrl+C skips the opening. NOVA_MOTION=0 keeps the colours but turns the movement off.
"""

import math
import os
import random
import re
import shutil
import sys
import textwrap
import threading
import time
from typing import Callable, TypeVar

from terminal_burst import END, HEIGHT, ICE, SYMBOLS, VIOLET, WHITE, WIDTH, Burst, mix

T = TypeVar("T")

DIM, AMBER = (90, 100, 125), (255, 184, 92)
LETTERS = ("█▄ █ █▀█ █ █ ▄▀█",       # for small windows
           "█ ▀█ █▄█ ▀▄▀ █▀█")
SPINNER_DELAY_S = 0.15
REVEAL_S = 0.7
SCRAMBLE = 7            # letters still scrambled at the end of the line
FRAME_S = 1 / 30
_WAVE = 22              # cells
_DOTS = ((0x01, 0x02, 0x04, 0x40), (0x08, 0x10, 0x20, 0x80))    # braille dots, left and right column


def wave_frame(t: float) -> str:
    """Two crossing waves drawn in braille, t seconds in."""
    out = []
    for cell in range(_WAVE):
        bits = 0
        for side in (0, 1):
            x = cell * 2 + side
            swell = math.sin(math.pi * (x + 0.5) / (_WAVE * 2))     # flat at both ends
            for speed, length in ((6.0, 0.42), (-4.3, 0.31)):
                y = 1.5 + 1.5 * swell * math.sin(x * length + t * speed)
                bits |= _DOTS[side][max(0, min(3, round(y)))]
        out.append(chr(0x2800 + bits))
    return "".join(out)


class TerminalUI:
    """Everything NOVA draws. One instance per program."""

    def __init__(self, out=None):
        self.out = out or sys.stdout
        tty = self.out.isatty() and os.environ.get("TERM", "dumb") != "dumb"
        self.color = tty and "NO_COLOR" not in os.environ
        self.motion = self.color and os.environ.get("NOVA_MOTION", "1") != "0"
        self._true = os.environ.get("COLORTERM", "") in ("truecolor", "24bit")
        self._lock = threading.RLock()
        self._spinning = False      # a spinner line is on screen
        self._paused = False
        if self.color:
            try:
                import readline  # noqa: F401  arrow keys and history of this session; nothing is saved
            except ImportError:
                pass

    # ── Drawing ─────────────────────────────────────────────────────────────
    def paint(self, text: str, rgb: tuple, bold: bool = False) -> str:
        """Text in a colour, or unchanged when colours are off."""
        if not self.color:
            return text
        r, g, b = rgb
        code = f"38;2;{r};{g};{b}" if self._true else \
            f"38;5;{16 + 36 * round(r / 51) + 6 * round(g / 51) + round(b / 51)}"
        return f"\x1b[{'1;' if bold else ''}{code}m{text}\x1b[0m"

    def _write(self, text: str) -> None:
        with self._lock:
            self.out.write(text)
            self.out.flush()

    def _cursor(self, show: bool) -> None:
        if self.motion:
            self._write("\x1b[?25h" if show else "\x1b[?25l")

    # ── Opening and closing ─────────────────────────────────────────────────
    def intro(self, status: str, ok: bool = True) -> None:
        """The name lights up from the left, a glint runs over it, then the status line."""
        if not self.color:
            print(f"NOVA (text mode): {status}. Type a command, 'quit' to exit.", file=self.out)
            return
        size = shutil.get_terminal_size()
        self._cursor(False)
        try:
            if size.columns > WIDTH and size.lines > HEIGHT + 6:
                self._burst()
            else:
                self._write("\n" + "".join("  " + "".join(
                    self.paint(ch, mix(ICE, VIOLET, x / len(row)), bold=True) for x, ch in enumerate(row)) + "\n" for row in LETTERS))
        finally:
            self._cursor(True)
        dot = self.paint("●", (110, 231, 160) if ok else AMBER)
        self._write(f"\n  {dot} {self.paint(status, DIM)}\n  {self.paint('quit to exit', DIM)}\n\n")

    def _burst(self) -> None:
        """Play the exploding star and leave the finished name on screen."""
        show, start, drawn, t = Burst(random.randrange(10_000)), time.monotonic(), False, 0.0
        while True:
            t = END if not self.motion else time.monotonic() - start
            rows = ["".join(ch if ch == " " else self.paint(ch, rgb) for ch, rgb in row) for row in show.frame(t)]
            self._write((f"\x1b[{HEIGHT}A" if drawn else "") + "".join(f"\r{r}\x1b[K\n" for r in rows))
            drawn = True
            if t >= END:
                return
            try:
                time.sleep(FRAME_S)
            except KeyboardInterrupt:
                start -= END    # skip to the last picture

    def goodbye(self) -> None:
        """A last line on the way out."""
        self._write(f"  {self.paint('✦', VIOLET)} {self.paint('Goodbye, Sir.', DIM)}\n" if self.color else "Goodbye, Sir.\n")

    # ── Talking ─────────────────────────────────────────────────────────────
    def prompt(self) -> str:
        """Read one command."""
        if not self.color:
            return input("you › ")
        mark = re.sub(r"(\x1b\[[0-9;]*m)", "\001\\1\002", self.paint("❯", ICE, bold=True))  # readline must not count colours
        return input(f"{mark} ")

    def reply(self, text: str, ok: bool = True) -> None:
        """NOVA's answer, decoding from left to right."""
        if not self.color:
            print(f"🤖 {text}", file=self.out)
            return
        width = max(20, min(shutil.get_terminal_size().columns - 6, 90))
        lines = [w for part in (text or "Done.").splitlines() for w in (textwrap.wrap(part, width) or [""])]
        total = sum(map(len, lines)) or 1
        chunk = max(1, math.ceil(total / (REVEAL_S / FRAME_S)))
        self._cursor(False)
        try:
            self._write(f"  {self.paint('✦' if ok else '!', VIOLET if ok else AMBER, bold=True)} ")
            for n, line in enumerate(lines):
                self._write("    " if n else "")
                if not self.motion:
                    self._write(line)
                for i in range(0, len(line) if self.motion else 0, chunk):
                    ahead = line[i + chunk:i + chunk + SCRAMBLE]
                    noise = "".join(c if c == " " else random.choice(SYMBOLS) for c in ahead)
                    back = f"\x1b[{len(noise)}D" if noise else ""
                    self._write(line[i:i + chunk] + self.paint(noise, mix(ICE, VIOLET, random.random())) + back)
                    time.sleep(FRAME_S)
                self._write("\n")
            self._write("\n")
        finally:
            self._cursor(True)

    def confirm(self, question: str) -> bool:
        """Yes/no on the keyboard; the thinking wave waits meanwhile."""
        with self._lock:
            self._paused = True
            self._clear()
        self._cursor(True)
        try:
            mark = self.paint("?", AMBER, bold=True) if self.color else "⚠️ "
            self._write(f"  {mark} {question} ")
            return input("[y/N] ").strip().lower() in ("y", "yes", "yeah", "yep", "sure", "do it")
        except EOFError:
            return False
        finally:
            self._paused = False

    # ── Thinking ────────────────────────────────────────────────────────────
    def think(self, work: Callable[[], T]) -> T:
        """Run work() here while a wave moves on the current line. Errors pass through."""
        if not self.motion:
            return work()
        stop = threading.Event()
        light = threading.Thread(target=self._spin, args=(stop,), daemon=True, name="nova-ui")
        light.start()
        try:
            return work()
        finally:
            stop.set()
            light.join()
            self._clear()
            self._cursor(True)

    def _spin(self, stop: threading.Event) -> None:
        start = time.monotonic()
        if stop.wait(SPINNER_DELAY_S):
            return      # quick command: nothing to show
        while not stop.wait(FRAME_S):
            t = time.monotonic() - start
            lights = "".join(self.paint(ch, mix(ICE, VIOLET, (1 + math.sin(t * 3 - i / 4)) / 2))
                             for i, ch in enumerate(wave_frame(t)))
            seconds = f"  {int(t)}s" if t >= 2 else ""
            with self._lock:
                if not self._paused:
                    self._write(f"\x1b[?25l\r  {lights}{self.paint(seconds, DIM)}\x1b[K")
                    self._spinning = True

    def _clear(self) -> None:
        with self._lock:
            if self._spinning:
                self._write("\r\x1b[K")
                self._spinning = False

    # ── Log lines (this object is the stream of the console log handler) ────
    def write(self, text: str) -> None:
        """A warning printed while NOVA thinks goes on its own line."""
        with self._lock:
            self._clear()
            sys.stderr.write(text)

    def flush(self) -> None:
        """Part of the stream interface."""
        sys.stderr.flush()


if __name__ == "__main__":      # a look at everything, no brain needed
    ui = TerminalUI()
    ui.intro("brain ready")
    ui.think(lambda: time.sleep(4))
    ui.reply("Nothing was open last night at 11pm, Sir. The last app before that was Opera GX, yesterday until 10:19 PM.")
    ui.reply("I don't have a protocol called party.", ok=False)
    ui.goodbye()
