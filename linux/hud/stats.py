"""
Live numbers for the corners of the display: memory, processor, both graphics cards,
and where NOVA's brain runs. Read in a background thread, never on the drawing thread.
"""

import logging
import os
import subprocess
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

import psutil

logger = logging.getLogger(__name__)

EVERY_S = 1.5
BRAIN_CHECK_EVERY = 4       # × EVERY_S
SLOW_EVERY = 10             # × EVERY_S: disks, open apps, saved protocols and workspaces
HISTORY = 160               # readings kept for the graphs (4 minutes)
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
    down: float = 0.0           # MB/s
    up: float = 0.0
    uptime: float = 0.0         # seconds
    disks: list[tuple[str, float, float]] = field(default_factory=list)     # name, used 0..1, free GB
    apps: list[tuple[str, float]] = field(default_factory=list)             # open app, seconds since it started
    protocols: list[tuple[str, int]] = field(default_factory=list)          # name, steps
    workspaces: list[tuple[str, int]] = field(default_factory=list)         # name, things it opens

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


def open_apps() -> list[tuple[str, float]]:
    """Apps open now, newest first, from systemd (no log reading, so it is cheap)."""
    from core import app_history
    from system_control import desktop_entries
    r = subprocess.run(["systemctl", "--user", "show", "app-*", "dbus-*", "--state=active", "--property=Id,ActiveEnterTimestampMonotonic"],
                       capture_output=True, text=True, timeout=5)
    known, now, found = desktop_entries.all_apps(), time.clock_gettime(time.CLOCK_MONOTONIC), {}
    for block in r.stdout.split("\n\n"):
        info = dict(ln.split("=", 1) for ln in block.splitlines() if "=" in ln)
        parsed = app_history._parse_unit(info.get("Id", ""))
        if parsed and parsed[0] in known:
            age = now - int(info.get("ActiveEnterTimestampMonotonic") or 0) / 1e6
            name = app_history.label(parsed[0])
            found[name] = max(age, found.get(name, 0.0))
    return sorted(found.items(), key=lambda a: a[1])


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
        self._net: tuple[float, int, int] = (0.0, 0, 0)
        self._slow = Stats()                # the readings that change slowly
        self.history: dict[str, deque] = {k: deque(maxlen=HISTORY) for k in ("cpu", "ram", "cpu_c", "gpu_c")}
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
                if n % SLOW_EVERY == 0:
                    self._read_slow()
                self.latest = self.read()
                self._remember(self.latest)
            except Exception as e:
                logger.debug(f"stats: {e}")
            n += 1
            self._stop.wait(EVERY_S)

    def _read_slow(self) -> None:
        """Disks, open apps, saved protocols and workspaces. One failing leaves the others."""
        from core import protocol_manager, workspace_manager
        s = self._slow

        def disks() -> list:
            found = []
            for name, mount in (("LINUX", "/"), ("WINDOWS", "/mnt/windows")):
                if mount == "/" or Path(mount).is_mount():
                    d = psutil.disk_usage(mount)
                    found.append((name, d.percent / 100, d.free / 1e9))
            return found
        for key, read in (("disks", disks), ("apps", open_apps),
                          ("protocols", lambda: sorted((k, len(v)) for k, v in protocol_manager._load().items())),
                          ("workspaces", lambda: sorted((k, sum(len(x) for x in v.values() if isinstance(x, list)))
                                                        for k, v in workspace_manager._load().items()))):
            try:
                setattr(s, key, read())
            except Exception as e:
                logger.debug(f"stats {key}: {e}")

    def _remember(self, s: Stats) -> None:
        """Add one reading to the graphs, each as a share 0..1 of its limit."""
        self.history["cpu"].append(s.cpu / 100)
        self.history["ram"].append(s.ram_used / s.ram_total if s.ram_total else 0)
        self.history["cpu_c"].append((s.cpu_c or 0) / 105)
        gpu = s.cards.get("RX 6500")
        self.history["gpu_c"].append((gpu.temp or 0) / (gpu.limit or 105) if gpu else 0)

    def _speed(self) -> tuple[float, float]:
        """Network MB/s down and up since the last reading."""
        io, now = psutil.net_io_counters(), time.monotonic()
        before, self._net = self._net, (now, io.bytes_recv, io.bytes_sent)
        dt = now - before[0]
        return (max(0, io.bytes_recv - before[1]) / dt / 1e6, max(0, io.bytes_sent - before[2]) / dt / 1e6) if before[0] and dt else (0.0, 0.0)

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
        s.down, s.up = self._speed()
        s.uptime = time.time() - psutil.boot_time()
        s.disks, s.apps, s.protocols, s.workspaces = self._slow.disks, self._slow.apps, self._slow.protocols, self._slow.workspaces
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
