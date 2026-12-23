"""
GPU temperature guard for NOVA's local brain (Linux).

On 2026-12-23 the RX 6500M hit its critical temperature under a long run of
back-to-back brain requests and the amdgpu driver powered the laptop off
("GPU SW CTF"). This guard reads the GPU sensors (no root needed) and holds a
brain request while any sensor is close to its limit, so the GPU cools first.

    from core import thermal
    if not thermal.wait_until_cool():   # False: still too hot after the wait
        ...
"""

import logging
import time
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

PAUSE_MARGIN_C = 15      # pause when a sensor is within this many °C of its critical limit
RESUME_MARGIN_C = 22     # resume once it is this far below the limit again
MAX_WAIT_S = 90.0


def _gpu_hwmon(pci: str = "0000:03:00.0") -> Optional[Path]:
    """hwmon folder of the dedicated GPU (the one the brain runs on)."""
    for name in Path("/sys/class/hwmon").glob("hwmon*/name"):
        try:
            if name.read_text().strip() == "amdgpu" and name.parent.joinpath("device").resolve().name == pci:
                return name.parent
        except OSError:
            continue
    return None


def headroom() -> Optional[tuple[float, str]]:
    """Smallest (critical - current) in °C over the GPU's sensors, and that sensor's label."""
    h = _gpu_hwmon()
    if h is None:
        return None
    best = None
    for inp in h.glob("temp*_input"):
        base = str(inp)[: -len("_input")]
        try:
            cur = int(inp.read_text()) / 1000
            crit = int(Path(base + "_crit").read_text()) / 1000
            label = Path(base + "_label").read_text().strip() if Path(base + "_label").exists() else inp.name
        except (OSError, ValueError):
            continue
        if best is None or crit - cur < best[0]:
            best = (crit - cur, f"{label} {cur:.0f}°C / {crit:.0f}°C")
    return best


def wait_until_cool(max_wait: float = MAX_WAIT_S) -> bool:
    """Block while the GPU is near its limit. True when it is safe to use the brain."""
    hr = headroom()
    if hr is None or hr[0] > PAUSE_MARGIN_C:
        return True
    logger.warning(f"🌡️  GPU hot ({hr[1]}) — pausing the brain to let it cool")
    deadline = time.time() + max_wait
    while time.time() < deadline:
        time.sleep(3)
        hr = headroom()
        if hr is None or hr[0] >= RESUME_MARGIN_C:
            logger.info(f"✅ GPU cooled ({hr[1] if hr else 'no sensor'})")
            return True
    logger.error(f"❌ GPU still hot after {max_wait:.0f}s ({hr[1] if hr else '?'})")
    return False


if __name__ == "__main__":
    print(headroom())
