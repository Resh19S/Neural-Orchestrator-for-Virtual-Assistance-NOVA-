"""
The opening: symbols fall into a star, it explodes, the pieces form the word NOVA.

frame(t) is a pure function of time: a grid of (character, colour). terminal_ui draws it.
"""

import math
import random

ICE, VIOLET, WHITE = (94, 234, 255), (167, 120, 255), (240, 248, 255)
PINK, GOLD, NIGHT = (255, 110, 199), (255, 214, 130), (38, 44, 66)
SYMBOLS = "✦✧*+×<>/\\|=#%&$@∆∑Ω≈∞01{}[]"
FONT = {"N": ("X...X", "XX..X", "X.X.X", "X..XX", "X...X"),
        "O": (".XXX.", "X...X", "X...X", "X...X", ".XXX."),
        "V": ("X...X", "X...X", "X...X", ".X.X.", "..X.."),
        "A": (".XXX.", "X...X", "XXXXX", "X...X", "X...X")}
WIDTH, HEIGHT = 64, 13
FALL, BOOM, SETTLE, END = 0.9, 1.0, 2.1, 2.9     # seconds
Cell = tuple[str, tuple]


def mix(a: tuple, b: tuple, k: float) -> tuple:
    """Colour between a (k=0) and b (k=1)."""
    k = max(0.0, min(1.0, k))
    return tuple(round(x + (y - x) * k) for x, y in zip(a, b))


def _targets() -> list[tuple[int, int]]:
    """Every cell of the big letters; one font pixel is two cells wide."""
    left, top = (WIDTH - 46) // 2, (HEIGHT - 5) // 2
    return [(left + n * 12 + px * 2 + half, top + y) for n, letter in enumerate("NOVA")
            for y, row in enumerate(FONT[letter]) for px, on in enumerate(row) if on == "X" for half in (0, 1)]


class Burst:
    """One opening; the same seed gives the same show."""

    def __init__(self, seed: int = 7):
        r = random.Random(seed)
        self.cx, self.cy = WIDTH / 2, HEIGHT // 2
        self.stars = [(r.randrange(WIDTH), r.randrange(HEIGHT), r.random() * 6.3, r.choice("··.˙✧")) for _ in range(42)]
        # target x, y, start angle, start distance, delay, symbol offset
        self.parts = [(x, y, r.random() * 2 * math.pi, r.uniform(14, 36), r.random(), r.randrange(99)) for x, y in _targets()]
        self.sparks = [(r.random() * 2 * math.pi, r.uniform(18, 60), r.randrange(99)) for _ in range(90)]

    def frame(self, t: float) -> list[list[Cell]]:
        """The picture t seconds in. From END on it stays the same."""
        t = min(t, END)
        grid: list[list[Cell]] = [[(" ", NIGHT)] * WIDTH for _ in range(HEIGHT)]

        def put(x: float, y: float, ch: str, rgb: tuple) -> None:
            col, row = round(x), round(y)
            if 0 <= col < WIDTH and 0 <= row < HEIGHT:
                grid[row][col] = (ch, rgb)

        for x, y, phase, ch in self.stars:
            put(x, y, ch, mix(NIGHT, (120, 135, 175), (1 + math.sin(t * 4 + phase)) / 2))
        if t < BOOM:
            self._fall(t, put)
        else:
            self._explode(t, put)
        return grid

    def _fall(self, t: float, put) -> None:
        """Symbols spiral into the star, which grows brighter."""
        for _, _, angle, dist, delay, sym in self.parts:
            k = max(0.0, min(1.0, (t - delay * 0.25) / (FALL - 0.25)))
            if t < delay * 0.25 or k >= 1:
                continue
            d, a = dist * (1 - k ** 2), angle + k * 3.2
            put(self.cx + math.cos(a) * d, self.cy + math.sin(a) * d / 2.1,
                SYMBOLS[(sym + int(t * 22)) % len(SYMBOLS)], mix(mix(NIGHT, VIOLET, 0.6), PINK, k))
        size = t / BOOM * 2.4
        for dy in range(-2, 3):
            for dx in range(-5, 6):
                d = math.hypot(dx / 2, dy)
                if d <= size:
                    put(self.cx + dx, self.cy + dy, "█▓▒░"[min(3, int(d * 1.5))], mix(WHITE, GOLD, d / 2.4))

    def _explode(self, t: float, put) -> None:
        """A shock ring and sparks fly out while the pieces find their place in the name."""
        since = t - BOOM
        ring = since * 62
        if ring < 60:
            for i in range(150):
                a = i / 150 * 2 * math.pi
                put(self.cx + math.cos(a) * ring, self.cy + math.sin(a) * ring / 2.1, "░" if i % 3 else "✦",
                    mix(WHITE, VIOLET, ring / 40))
        for angle, speed, sym in self.sparks:
            fade = since / 0.95
            if fade < 1:
                d = speed * (1 - (1 - fade) ** 2)
                put(self.cx + math.cos(angle) * d, self.cy + math.sin(angle) * d / 2.1,
                    SYMBOLS[(sym + int(t * 18)) % len(SYMBOLS)], mix(mix(GOLD, PINK, fade * 1.6), NIGHT, fade ** 2))
        for x, y, angle, _, delay, sym in self.parts:
            k = max(0.0, min(1.0, (since - delay * 0.35) / (SETTLE - BOOM - 0.35)))
            ease = 1 - (1 - k) ** 3
            swirl = math.sin(k * math.pi) * 5
            base = mix(ICE, VIOLET, (x - 9) / 46)
            if k < 1:
                put(self.cx + (x - self.cx) * ease + math.cos(angle) * swirl,
                    self.cy + (y - self.cy) * ease + math.sin(angle) * swirl / 2,
                    SYMBOLS[(sym + int(t * 20)) % len(SYMBOLS)], mix(GOLD, base, k))
            else:   # a glint crosses the finished name
                edge = (t - SETTLE) / (END - SETTLE) * (WIDTH + 24) - 6
                put(x, y, "█", mix(base, WHITE, 1 - abs(x + y - edge) / 6))
