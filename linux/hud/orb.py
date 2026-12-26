"""
The orb: a turning wireframe of broken shells, circuit traces and rings of letters.

Drawn with braille dots (2 x 4 per character cell), so lines are fine, not blocky.
Pure drawing: advance(dt) moves it, draw() returns cells, pulse() sends a wave through
it. Voice can drive it the same way later: level = loudness 0..1.
"""

import math
import random

SYMBOLS = "01∆∑Ω≈∞<>/\\|=+*#%&$[]{}:;ABCDEF23456789"
_DOT = ((0x01, 0x08), (0x02, 0x10), (0x04, 0x20), (0x40, 0x80))
BUCKETS = 24            # rings of equal radius that a wave moves together
SHADES = 20             # brightness steps

# mode → (dark, main, hot, accent)
PALETTES = {
    "idle": ((58, 28, 8), (236, 140, 44), (255, 236, 196), (96, 214, 255)),
    "quick": ((70, 42, 8), (255, 190, 70), (255, 250, 230), (150, 235, 255)),
    "brain": ((6, 34, 62), (44, 160, 240), (222, 248, 255), (255, 170, 70)),
    "ask": ((62, 46, 4), (250, 204, 60), (255, 250, 214), (255, 255, 255)),
    "error": ((66, 12, 10), (240, 78, 56), (255, 218, 205), (255, 190, 90)),
}
SPIN = {"idle": 1.0, "quick": 3.0, "brain": 2.6, "ask": 0.5, "error": 0.7}


def mix(a: tuple, b: tuple, k: float) -> tuple:
    """Colour between a (k=0) and b (k=1)."""
    k = max(0.0, min(1.0, k))
    return tuple(round(x + (y - x) * k) for x, y in zip(a, b))


def _turn(ax: float, ay: float, az: float) -> tuple:
    """Rotation matrix (rows) for angles about x, y and z."""
    ca, sa, cb, sb, cc, sc = math.cos(ax), math.sin(ax), math.cos(ay), math.sin(ay), math.cos(az), math.sin(az)
    return ((cb * cc, sa * sb * cc - ca * sc, ca * sb * cc + sa * sc),
            (cb * sc, sa * sb * sc + ca * cc, ca * sb * sc - sa * cc),
            (-sb, sa * cb, ca * cb))


class Orb:
    """One orb. Sizes are in character cells."""

    def __init__(self, seed: int = 11):
        self.seed = seed
        self.mode = "idle"
        self.level = 0.0                    # steady loudness, for a microphone or a voice
        self.energy = 0.0
        self.time = 0.0
        self.age = 0.0                      # seconds since it appeared
        self.waves: list[list[float]] = []  # [age, strength]
        self._spin = 1.0
        self._colors = [tuple(map(float, c)) for c in PALETTES["idle"]]
        self._size = (0, 0)
        self._rng = random.Random(seed)
        self.letters = [self._rng.choice(SYMBOLS) for _ in range(64)]
        self._scramble = 0.0

    # ── Life ────────────────────────────────────────────────────────────────
    def pulse(self, strength: float = 0.5, letter: str = "") -> None:
        """One beat: a wave runs outward. A typed letter joins the ring."""
        self.energy = min(1.0, self.energy + strength * 0.6)
        if not self.waves or self.waves[-1][0] > 0.07:
            self.waves = (self.waves + [[0.0, strength]])[-5:]
        if letter.strip():
            self.letters = [letter.upper()[:1]] + self.letters[:-1]

    def advance(self, dt: float) -> None:
        """Move everything dt seconds on."""
        dt = min(dt, 0.25)
        self.age += dt
        soft = min(1.0, dt * 4)
        self._spin += (SPIN[self.mode] + 1.5 * self.energy - self._spin) * soft
        self.time += dt * self._spin
        self.energy *= math.exp(-dt * 2.4)
        self.waves = [[a + dt, s] for a, s in self.waves if a < 1.1]
        self._colors = [tuple(c + (t - c) * soft for c, t in zip(now, goal))
                        for now, goal in zip(self._colors, PALETTES[self.mode])]
        self._scramble += dt * (30 if self.mode == "brain" else 3)
        while self._scramble >= 1:
            self._scramble -= 1
            self.letters[self._rng.randrange(len(self.letters))] = self._rng.choice(SYMBOLS)

    # ── Shape ───────────────────────────────────────────────────────────────
    def _build(self, radius: float) -> None:
        """All lines for one size, as points one dot apart."""
        r = random.Random(self.seed)
        step = 1.15 / radius
        self.flat, self.solid = [], []      # (points, bucket, weight, speed[, tilt])

        def arcs(rad: float, spans: list, keep: float, speed: float, weight: float) -> None:
            pts, a = [], 0.0
            on, left = True, 0.0
            while a < 2 * math.pi:
                if left <= 0:
                    on = r.random() < keep
                    left = r.uniform(0.05, 0.34) if on else r.uniform(0.02, 0.10)
                if on and any(lo <= a <= hi for lo, hi in spans):
                    jitter = r.uniform(-0.006, 0.006)
                    pts.append((math.cos(a) * (rad + jitter), math.sin(a) * (rad + jitter)))
                a += step / rad
                left -= step / rad
            self.flat.append((pts, rad, weight, speed))

        top, low = [(3.5, 5.9)], [(0.55, 2.75)]
        for i in range(5):                                      # heavy broken shells
            arcs(0.90 + i * 0.024, top + low, 0.80, 0.16, 0.9)
        for i in range(3):
            arcs(0.80 + i * 0.022, [(0.2, 1.5), (2.2, 3.9), (4.6, 6.0)], 0.72, -0.24, 0.7)
        arcs(0.47, [(0, 6.3)], 0.9, 0.5, 0.8)
        for _ in range(int(16 + radius / 2)):                   # circuit traces on a sphere
            th, ph, pts = r.uniform(0, 2 * math.pi), math.acos(r.uniform(-0.95, 0.95)), []
            for _ in range(r.randint(3, 7)):
                along, length = r.random() < 0.6, r.uniform(0.05, 0.2)
                sign = r.choice((-1, 1))
                for _ in range(max(2, int(length / step))):
                    if along:
                        th += sign * step / max(0.25, math.sin(ph))
                    else:
                        ph = max(0.15, min(3.0, ph + sign * step))
                    pts.append((0.76 * math.sin(ph) * math.cos(th), 0.76 * math.cos(ph), 0.76 * math.sin(ph) * math.sin(th)))
            self.solid.append((pts, 0.76, 0.62, "sphere", 0.0))
        for i in range(8):                                      # the tangled core
            rad = 0.14 + 0.03 * i
            n = max(10, int(2 * math.pi * rad / step * 0.8))
            pts = [(math.cos(a) * rad, math.sin(a) * rad, 0.0) for a in (k / n * 2 * math.pi for k in range(n)) if r.random() < 0.86]
            self.solid.append((pts, rad, 0.75, "core", i * 0.8))
        for i in range(3):                                      # the band around the middle
            rad = 0.955 + i * 0.02
            n = int(2 * math.pi * rad / step)
            pts = [(math.cos(a) * rad, (i - 1) * 0.022, math.sin(a) * rad) for a in (k / n * 2 * math.pi for k in range(n)) if r.random() < 0.88]
            self.solid.append((pts, rad, 0.8, "band", 0.0))
        n = int(1.3 / step)                                     # the needle
        for off in (-0.012, 0.012):
            self.flat.append(([(k / n * 1.3 - 0.65, off * (1 - abs(2 * k / n - 1))) for k in range(n + 1)], 0.5, 1.0, "needle"))

    def _matrix(self, kind: str, phase: float) -> tuple:
        t = self.time
        if kind == "sphere":
            return _turn(0.35, t * 0.35, 0.12)
        if kind == "core":
            return _turn(t * 0.9 + phase, t * 0.6 + phase * 1.7, phase)
        return _turn(0.30 + 0.10 * math.sin(t * 0.3), t * 0.5, -0.10 + 0.12 * math.sin(t * 0.21))

    # ── Picture ─────────────────────────────────────────────────────────────
    def draw(self, cols: int, rows: int) -> list[list[tuple[str, tuple]]]:
        """rows x cols cells of (character, colour)."""
        radius = min(cols, rows * 2) - 2.0
        if (cols, rows) != self._size:
            self._size = (cols, rows)
            self._build(radius)
        bits, light = [0] * (cols * rows), [0.0] * (cols * rows)
        wide, high = cols * 2, rows * 4
        cx, cy = wide / 2, high / 2
        breath = 0.90 + 0.012 * math.sin(self.time * 1.3) + 0.035 * self.energy + 0.05 * self.level

        grow, glow = [], []
        for b in range(BUCKETS):
            rad = b / (BUCKETS - 1)
            k = max(0.0, min(1.0, (self.age - rad * 0.7) / 0.9))        # it assembles from outside
            ease = 1 - (1 - k) ** 3
            push = sum(s * (1 - a / 1.1) * math.exp(-((rad - a * 1.5) / 0.13) ** 2) for a, s in self.waves)
            grow.append(radius * breath * (1 + (1 - ease) * 1.6 + 0.07 * push))
            glow.append(ease * (0.85 + 0.5 * self.energy + 0.6 * self.level + 1.4 * push))

        def bucket(rad: float) -> int:
            return min(BUCKETS - 1, int(rad * (BUCKETS - 1)))

        for pts, rad, weight, speed in self.flat:
            a = -1.05 + 0.25 * math.sin(self.time * 0.23) if speed == "needle" else self.time * speed
            c, s, k, w = math.cos(a), math.sin(a), grow[bucket(rad)], weight * glow[bucket(rad)]
            for x, y in pts:
                px, py = int(cx + (x * c - y * s) * k), int(cy + (x * s + y * c) * k)
                if 0 <= px < wide and 0 <= py < high:
                    i = (py >> 2) * cols + (px >> 1)
                    bits[i] |= _DOT[py & 3][px & 1]
                    light[i] += w
        for pts, rad, weight, kind, phase in self.solid:
            (a, b, c), (d, e, f), (g, h, j) = self._matrix(kind, phase)
            k, w = grow[bucket(rad)], weight * glow[bucket(rad)]
            for x, y, z in pts:
                px, py = int(cx + (a * x + b * y + c * z) * k), int(cy + (d * x + e * y + f * z) * k)
                if 0 <= px < wide and 0 <= py < high:
                    i = (py >> 2) * cols + (px >> 1)
                    bits[i] |= _DOT[py & 3][px & 1]
                    light[i] += w * (0.62 + 0.38 * (g * x + h * y + j * z) / rad)      # the far side is dimmer

        dark, main, hot, accent = self._colors
        shades = [mix(dark, main, i / 9) if i < 10 else mix(main, hot, (i - 9) / (SHADES - 10)) for i in range(SHADES)]
        cells = [[(" ", dark)] * cols for _ in range(rows)]
        for i, b in enumerate(bits):
            if b:
                cells[i // cols][i % cols] = (chr(0x2800 + b), shades[min(SHADES - 1, int(light[i] * 2.7))])
        self._letter_ring(cells, cols, rows, radius * breath, 0.61, 0.32, mix(dark, accent, 0.55 + 0.45 * min(1.0, glow[14])))
        self._name(cells, cols, rows, mix(accent, hot, 0.35 + 0.65 * self.energy))
        return cells

    def _letter_ring(self, cells: list, cols: int, rows: int, radius: float, at: float, speed: float, rgb: tuple) -> None:
        """Symbols and the letters just typed, circling the core."""
        if self.age < 0.9:
            return
        count = max(8, min(len(self.letters), int(math.pi * at * radius / 2.4)))
        for i in range(count):
            a = -i / count * 2 * math.pi - self.time * speed      # typed words read clockwise
            col, row = int(cols / 2 + math.cos(a) * at * radius / 2), int(rows / 2 + math.sin(a) * at * radius / 4)
            if 0 <= col < cols and 0 <= row < rows:
                cells[row][col] = (self.letters[i], rgb)

    def _name(self, cells: list, cols: int, rows: int, rgb: tuple) -> None:
        """N.O.V.A in the heart of it."""
        name = "N.O.V.A"
        left = cols // 2 - len(name) // 2
        if self.age > 1.2 and left > 0:
            for i, ch in enumerate(f" {name} "):
                cells[rows // 2][left - 1 + i] = (ch, rgb)
