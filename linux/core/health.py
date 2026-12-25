"""
System health for NOVA (Linux): battery, temperatures, memory, disk, and heads-ups.

    report("battery")  → spoken answer
    warnings(read())   → [(key, text)] for things that need attention now
    Watcher(notify)    → background thread that calls notify(text) for new warnings

Everything is read from /sys and psutil; no root, no brain.
"""

import logging
import re
import threading
import time
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

import psutil

logger = logging.getLogger(__name__)

BATTERY_LOW, BATTERY_CRITICAL = 20, 10
CPU_HOT_C = 95              # Ryzen 5600H throttles at 105
LIMIT_MARGIN_C = 10         # warn this close to a sensor's own critical limit
RAM_FREE_MIN = 8            # percent
DISK_USED_MAX = 95          # percent
POLL_S = 10
REPEAT_S = 30 * 60          # same warning again after this
DEDICATED_GPU = "0000:03:00.0"


@dataclass
class Health:
    """One reading. Missing sensors stay None."""

    battery: Optional[int] = None
    charging: bool = False
    minutes_left: Optional[int] = None
    battery_wear: Optional[int] = None      # percent of the original capacity left
    cycles: Optional[int] = None
    cpu_c: Optional[float] = None
    gpu_c: Optional[float] = None           # hottest sensor of the graphics card
    gpu_limit_c: Optional[float] = None
    ssd_c: Optional[float] = None
    ssd_limit_c: Optional[float] = None
    fans: list[int] = field(default_factory=list)
    ram_free: float = 100.0                 # percent
    ram_free_gb: float = 0.0
    disks: dict[str, tuple[float, float]] = field(default_factory=dict)  # name → (used %, free GB)


def _num(path: Path) -> Optional[float]:
    try:
        return float(path.read_text())
    except (OSError, ValueError):
        return None


def read() -> Health:
    """Read every sensor once (a few milliseconds)."""
    h = Health()
    b = psutil.sensors_battery()
    if b:
        h.battery, h.charging = round(b.percent), bool(b.power_plugged)
        h.minutes_left = b.secsleft // 60 if b.secsleft and b.secsleft > 0 and not b.power_plugged else None
    for bat in Path("/sys/class/power_supply").glob("BAT*"):
        for kind in ("energy", "charge"):
            full, design = _num(bat / f"{kind}_full"), _num(bat / f"{kind}_full_design")
            if full and design:
                h.battery_wear = round(100 * full / design)
        cycles = _num(bat / "cycle_count")
        h.cycles = int(cycles) if cycles else None
    for hw in Path("/sys/class/hwmon").glob("hwmon*"):
        try:
            name, device = (hw / "name").read_text().strip(), (hw / "device").resolve().name
        except OSError:
            continue
        temps = [(t / 1000, (_num(Path(str(p)[:-5] + "crit")) or 0) / 1000)
                 for p in hw.glob("temp*_input") if (t := _num(p)) is not None]
        if name in ("k10temp", "coretemp") and temps:
            h.cpu_c = max(t for t, _ in temps)
        elif name == "amdgpu" and device == DEDICATED_GPU and temps:
            # the sensor closest to its own limit is the one that matters
            h.gpu_c, h.gpu_limit_c = min(((t, c) for t, c in temps if c), key=lambda x: x[1] - x[0], default=(None, None))
        elif name == "nvme" and any(c for _, c in temps):
            h.ssd_c, h.ssd_limit_c = next((t, c) for t, c in temps if c)
        h.fans += [int(f) for p in hw.glob("fan*_input") if (f := _num(p))]
    mem = psutil.virtual_memory()
    h.ram_free, h.ram_free_gb = 100 * mem.available / mem.total, mem.available / 1e9
    for name, mount in (("main drive", "/"), ("Windows drive", "/mnt/windows")):
        if mount == "/" or Path(mount).is_mount():
            try:
                d = psutil.disk_usage(mount)
                h.disks[name] = (d.percent, d.free / 1e9)
            except OSError:
                pass
    return h


def warnings(h: Health) -> list[tuple[str, str]]:
    """What needs attention, most urgent first."""
    out = []
    if h.gpu_c and h.gpu_limit_c and h.gpu_limit_c - h.gpu_c <= LIMIT_MARGIN_C:
        out.append(("gpu", f"The graphics card is at {h.gpu_c:.0f} degrees, close to its {h.gpu_limit_c:.0f} degree limit. "
                           "Past that the laptop switches itself off."))
    if h.battery is not None and not h.charging and h.battery <= BATTERY_LOW:
        level = "battery critical" if h.battery <= BATTERY_CRITICAL else "battery"
        left = f", about {h.minutes_left} minutes left" if h.minutes_left else ""
        out.append((level, f"Battery is at {h.battery} percent{left}. Plug in soon."))
    if h.cpu_c and h.cpu_c >= CPU_HOT_C:
        out.append(("cpu", f"The processor is at {h.cpu_c:.0f} degrees. Check that the vents are clear."))
    if h.ssd_c and h.ssd_limit_c and h.ssd_limit_c - h.ssd_c <= LIMIT_MARGIN_C:
        out.append(("ssd", f"The SSD is at {h.ssd_c:.0f} degrees, close to its limit."))
    if h.ram_free < RAM_FREE_MIN:
        out.append(("ram", f"Memory is nearly full, {h.ram_free_gb:.1f} gigabytes free. Biggest: {top_apps('memory')}."))
    for name, (used, free) in h.disks.items():
        if used >= DISK_USED_MAX:
            out.append((f"disk {name}", f"The {name} is {used:.0f} percent full, {free:.0f} gigabytes left."))
    return out


def top_apps(kind: str, n: int = 3) -> str:
    """Biggest users of "memory" or "processor", processes of one program summed."""
    total: dict[str, float] = defaultdict(float)
    procs = list(psutil.process_iter(["name"]))
    if kind == "processor":
        for p in procs:
            try:
                p.cpu_percent()
            except psutil.Error:
                pass
        time.sleep(0.5)
    for p in procs:
        try:
            total[p.info["name"] or "?"] += (p.cpu_percent() / psutil.cpu_count() if kind == "processor"
                                             else p.memory_info().rss / 1e9)
        except psutil.Error:
            continue
    unit = "percent" if kind == "processor" else "gigabytes"
    top = sorted(total.items(), key=lambda kv: -kv[1])[:n]
    return ", ".join(f"{name} {v:.0f} {unit}" if kind == "processor" else f"{name} {v:.1f} {unit}" for name, v in top)


# ── Questions ────────────────────────────────────────────────────────────────

_MACHINE = r"(?:laptop|computer|pc|system|machine|cpu|processor|gpu|graphics\s+card|ssd)"
_TOPICS = [
    ("battery", r"\bbattery\b|\bhow\s+much\s+charge\b|\b(?:is\s+(?:it|my\s+laptop)|am\s+i)\s+(?:charging|plugged\s+in)\b"),
    ("slow", rf"\bwhy\s+(?:is|are)\s+(?:my\s+|the\s+)?{_MACHINE}\s+(?:so\s+|this\s+)?(?:slow|laggy|lagging|hot|loud)|"
             r"\bwhat(?:'s|\s+is)\s+(?:using|eating|hogging)\s+(?:all\s+)?(?:my\s+|the\s+)?(?:ram|memory|cpu|processor)\b"),
    ("temperature", rf"\bhow\s+hot\s+(?:is|are)\s+(?:my\s+|the\s+)?{_MACHINE}|\b{_MACHINE}\s+(?:temps?|temperatures?)\b|"
                    rf"\b(?:temps?|temperatures?)\s+of\s+(?:my\s+|the\s+)?{_MACHINE}|\bis\s+(?:my\s+|the\s+)?{_MACHINE}\s+"
                    r"(?:over)?(?:heating|hot|too\s+hot)|^(?:check\s+)?(?:my\s+|the\s+)?(?:temps|temperatures)$"),
    ("disk", r"\b(?:disk|storage|drive)\s+(?:space|usage|left|full)\b|\bhow\s+much\s+(?:space|storage)\b|\bis\s+my\s+(?:disk|drive|storage)\s+full\b"),
    ("memory", r"\bhow\s+much\s+(?:ram|memory)\b|\b(?:ram|memory)\s+usage\b"),
    ("all", rf"\b(?:{_MACHINE}|my)\s+(?:health|status|diagnostics?|vitals)\b|\bhealth\s+check\b|"
            rf"\bhow(?:'s|\s+is)\s+my\s+(?:laptop|computer|pc|system|machine)(?:\s+doing)?$|"
            rf"\bis\s+(?:my\s+|the\s+)?{_MACHINE}\s+(?:ok|okay|fine|healthy|alright)\b|\bcheck\s+(?:on\s+)?my\s+{_MACHINE}\b"),
]


def parse_query(text: str) -> Optional[str]:
    """Topic of a question about this laptop's health, or None."""
    t = re.sub(r"\s+", " ", text.strip().rstrip("?.!")).lower()
    if re.match(r"(?:search|google|look up|research|open|play|remember|note|write)\b", t) or len(t.split()) > 12:
        return None
    return next((topic for topic, rx in _TOPICS if re.search(rx, t)), None)


def report(topic: str = "all", h: Optional[Health] = None) -> str:
    """Spoken answer for one topic, or a summary that leads with any problem."""
    h = h or read()
    parts: dict[str, str] = {}
    if h.battery is not None:
        s = f"Battery is at {h.battery} percent, " + ("plugged in" if h.charging else "on battery")
        parts["battery"] = s + (f", about {h.minutes_left // 60} hours {h.minutes_left % 60} minutes left." if h.minutes_left else ".")
    temps = [f"processor {h.cpu_c:.0f}" if h.cpu_c else "",
             f"graphics card {h.gpu_c:.0f} with a limit of {h.gpu_limit_c:.0f}" if h.gpu_c and h.gpu_limit_c else "",
             f"SSD {h.ssd_c:.0f}" if h.ssd_c else ""]
    if any(temps):
        parts["temperature"] = "Temperatures in degrees: " + ", ".join(t for t in temps if t) + "."
    parts["memory"] = f"{h.ram_free_gb:.1f} gigabytes of memory free."
    parts["disk"] = " ".join(f"The {n} has {free:.0f} gigabytes free, {used:.0f} percent used." for n, (used, free) in h.disks.items())
    if topic == "slow":
        return f"Processor: {top_apps('processor')}. Memory: {top_apps('memory')}. {parts.get('temperature', '')}".strip()
    if topic == "battery" and h.battery is not None:
        wear = f" It holds {h.battery_wear} percent of its original capacity" if h.battery_wear else ""
        return parts["battery"] + (wear + (f" after {h.cycles} charge cycles." if h.cycles else ".") if wear else "")
    if topic != "all":
        return parts.get(topic) or f"I can't read the {topic} on this machine, Sir."
    issues = [text for _, text in warnings(h)]
    head = "Heads up, Sir. " + " ".join(issues) if issues else "All good, Sir."
    return " ".join([head, parts.get("battery", ""), parts.get("temperature", ""), parts["memory"]]).replace("  ", " ")


# ── Heads-ups ────────────────────────────────────────────────────────────────

class Watcher:
    """Checks the sensors in the background and reports each problem once per half hour."""

    def __init__(self, notify: Callable[[str], None], reader: Callable[[], Health] = read, greeted: bool = False):
        """greeted: the start-up message already named today's problems, do not repeat them."""
        self._notify, self._read = notify, reader
        self._told: dict[str, float] = {k: time.time() for k, _ in warnings(reader())} if greeted else {}
        self._stop = threading.Event()

    def check(self, now: Optional[float] = None) -> list[str]:
        """One round. Returns what was reported."""
        now = time.time() if now is None else now
        new = [(k, t) for k, t in warnings(self._read())
               if now - self._told.get(k, float("-inf")) >= (24 * 3600 if k.startswith("disk") else REPEAT_S)]
        for key, text in new:
            self._told[key] = now
            self._notify(text)
        return [t for _, t in new]

    def start(self) -> "Watcher":
        threading.Thread(target=self._loop, name="nova-health", daemon=True).start()
        return self

    def stop(self) -> None:
        self._stop.set()

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.check()
            except Exception as e:
                logger.debug(f"health check failed: {e}")
            self._stop.wait(POLL_S)


if __name__ == "__main__":
    for t in ("all", "battery", "temperature", "memory", "disk", "slow"):
        print(f"{t}: {report(t)}")
