"""
Live numbers for the corners of the display: memory, processor, both graphics cards,
and where NOVA's brain runs. Read in a background thread, never on the drawing thread.
"""

import logging
import os
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

import psutil

logger = logging.getLogger(__name__)

EVERY_S = 1.5
BRAIN_CHECK_EVERY = 4       # × EVERY_S
CARDS = {"0000:08:00.0": "VEGA", "0000:03:00.0": "RX 6500"}
DEVICES = {"Vulkan0": "VEGA", "Vulkan1": "RX 6500"}     # llama.cpp's names on this laptop


@dataclass
class Card:
    """One graphics card. asleep = powered down, so its sensors are left alone."""

    busy: Optional[int] = None
    temp: Optional[float] = None
    limit: Optional[float] = None
    asleep: bool = False


@dataclass
class Stats:
    """One reading."""

    ram_used: float = 0.0       # GB
    ram_total: float = 0.0
    cpu: float = 0.0            # percent of the whole processor
    cpu_c: Optional[float] = None
    nova_gb: float = 0.0
    brain_gb: float = 0.0
    brain_on: str = ""          # "VEGA", "RX 6500" or "" when it is not running
    brain_ready: bool = False
    battery: Optional[int] = None
    charging: bool = False
    cards: dict[str, Card] = field(default_factory=dict)

    def verdict(self) -> tuple[str, str]:
        """("ok" | "heavy" | "danger", reason): is the laptop being pushed too much?"""
        ram = self.ram_used / self.ram_total if self.ram_total else 0
        for name, c in self.cards.items():
            if c.temp and c.limit and c.limit - c.temp <= 10:
                return "danger", f"{name} TOO HOT"
        if ram >= 0.92:
            return "danger", "MEMORY FULL"
        if self.cpu_c and self.cpu_c >= 95:
            return "danger", "CPU TOO HOT"
        for name, c in self.cards.items():
            if c.temp and c.limit and c.limit - c.temp <= 20:
                return "heavy", f"{name} HOT"
        if ram >= 0.80:
            return "heavy", "MEMORY HIGH"
        if self.cpu >= 85 or (self.cpu_c and self.cpu_c >= 88):
            return "heavy", "CPU BUSY"
        return "ok", "ALL GOOD"


def _num(path: Path) -> Optional[float]:
    try:
        return float(path.read_text())
    except (OSError, ValueError):
        return None


def read_card(device: Path) -> Card:
    """Load and temperature. Asking a sleeping card would wake it and cost battery."""
    try:
        if (device / "power/runtime_status").read_text().strip().startswith("suspend"):
            return Card(asleep=True)
    except OSError:
        pass
    busy = _num(device / "gpu_busy_percent")
    temps = []
    for p in device.glob("hwmon/hwmon*/temp*_input"):
        t, crit = _num(p), _num(Path(str(p)[:-5] + "crit"))
        if t is not None:
            temps.append((t / 1000, crit / 1000 if crit else None))
    # the sensor closest to its own limit is the one that matters
    temp, limit = min(temps, key=lambda x: (x[1] or 100) - x[0], default=(None, None))
    return Card(None if busy is None else int(busy), temp, limit)


def _brain_process(port: str) -> Optional[psutil.Process]:
    for p in psutil.process_iter(["name", "cmdline"]):
        cmd = p.info["cmdline"] or []
        if p.info["name"] == "llama-server" and port in cmd:
            return p
    return None


def _graphics_memory(pid: int) -> float:
    """GB of normal RAM a program uses as graphics memory (the Vega has none of its own)."""
    total: dict[str, float] = {}
    try:
        for f in Path(f"/proc/{pid}/fdinfo").iterdir():
            info = dict(ln.split(":", 1) for ln in f.read_text().splitlines() if ":" in ln)
            if "drm-client-id" in info and "drm-memory-gtt" in info:
                key = info.get("drm-pdev", "").strip() + info["drm-client-id"].strip()
                total[key] = float(info["drm-memory-gtt"].split()[0]) / 1e6 * 1.024
    except (OSError, ValueError):
        pass
    return sum(total.values())


class Sampler:
    """Keeps `latest` fresh. brain_check() → is the brain answering right now?"""

    def __init__(self, brain_check: Callable[[], bool], port: str = "8090"):
        self.latest = Stats()
        self._check, self._port = brain_check, port
        self._stop = threading.Event()
        self._me = psutil.Process(os.getpid())
        self._brain: Optional[psutil.Process] = None
        self._ready = False
        self._devices = {d.resolve().name: d for d in Path("/sys/class/drm").glob("card*/device")
                         if d.resolve().name in CARDS}

    def start(self) -> None:
        psutil.cpu_percent()
        threading.Thread(target=self._loop, daemon=True, name="hud-stats").start()

    def stop(self) -> None:
        self._stop.set()

    def _loop(self) -> None:
        n = 0
        while not self._stop.is_set():
            try:
                if n % BRAIN_CHECK_EVERY == 0:
                    self._ready = self._check()
                    self._brain = _brain_process(self._port)
                self.latest = self.read()
            except Exception as e:
                logger.debug(f"stats: {e}")
            n += 1
            self._stop.wait(EVERY_S)

    def read(self) -> Stats:
        """One full reading."""
        mem = psutil.virtual_memory()
        s = Stats(ram_used=(mem.total - mem.available) / 1e9, ram_total=mem.total / 1e9, cpu=psutil.cpu_percent(),
                  nova_gb=self._me.memory_info().rss / 1e9, brain_ready=self._ready)
        for hw in Path("/sys/class/hwmon").glob("hwmon*"):
            try:
                if (hw / "name").read_text().strip() == "k10temp":
                    s.cpu_c = (_num(hw / "temp1_input") or 0) / 1000 or None
            except OSError:
                continue
        battery = psutil.sensors_battery()
        if battery:
            s.battery, s.charging = round(battery.percent), bool(battery.power_plugged)
        s.cards = {CARDS[pci]: read_card(dev) for pci, dev in sorted(self._devices.items(), reverse=True)}
        if self._brain:
            try:
                cmd = self._brain.cmdline()
                s.brain_on = DEVICES.get(cmd[cmd.index("-dev") + 1], "CPU") if "-dev" in cmd else "CPU"
                s.brain_gb = self._brain.memory_info().rss / 1e9 + _graphics_memory(self._brain.pid)
            except (psutil.Error, IndexError):
                self._brain = None
        return s
