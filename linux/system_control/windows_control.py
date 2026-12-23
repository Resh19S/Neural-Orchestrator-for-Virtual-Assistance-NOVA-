"""
System control for Linux (GNOME): screenshot, volume, lock, power, windows.

Kept under the Windows-era module name so the ported commander keeps its
imports. Volume uses PipeWire (wpctl); lock uses logind; screenshots and
window actions go through computer-use-linux, because GNOME Wayland only
lets privileged helpers capture the screen or move focus.
"""

import logging
import re
import subprocess
from datetime import datetime
from pathlib import Path
from typing import Optional

from system_control import cul

logger = logging.getLogger(__name__)

_SINK = "@DEFAULT_AUDIO_SINK@"


def _run(cmd: list[str], timeout: float = 10) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)


def _pictures_dir() -> Path:
    try:
        out = _run(["xdg-user-dir", "PICTURES"]).stdout.strip()
        if out:
            return Path(out) / "Screenshots"
    except Exception:
        pass
    return Path.home() / "Pictures" / "Screenshots"


def take_screenshot(path: Optional[str] = None) -> Optional[str]:
    """Capture the whole desktop to a PNG. Returns the file path, or None."""
    target = Path(path) if path else _pictures_dir() / f"nova_screenshot_{datetime.now():%Y%m%d_%H%M%S}.png"
    target.parent.mkdir(parents=True, exist_ok=True)
    r = cul.try_call("screenshot", {"full_screen": True, "screenshot_file_path": str(target)})
    if r and target.exists():
        logger.info(f"✅ screenshot saved: {target}")
        return str(target)
    logger.error("❌ screenshot failed (GNOME needs the computer-use-linux extension loaded: log out and in once)")
    return None


def get_volume() -> Optional[int]:
    """Current output volume 0-100, or None."""
    try:
        m = re.search(r"Volume:\s*([\d.]+)", _run(["wpctl", "get-volume", _SINK]).stdout)
        return round(float(m.group(1)) * 100) if m else None
    except Exception:
        return None


def set_mute(muted: bool) -> bool:
    """Mute or unmute the default output without changing its level."""
    try:
        return _run(["wpctl", "set-mute", _SINK, "1" if muted else "0"]).returncode == 0
    except Exception as e:
        logger.error(f"❌ set_mute failed: {e}")
        return False


def set_volume(level: int) -> bool:
    """Set output volume to an absolute level 0-100 (and unmute)."""
    level = max(0, min(100, int(level)))
    try:
        r = _run(["wpctl", "set-volume", _SINK, f"{level / 100:.2f}"])
        _run(["wpctl", "set-mute", _SINK, "1" if level == 0 else "0"])
        if r.returncode == 0:
            logger.info(f"✅ volume set to {level}%")
            return True
        logger.error(f"❌ wpctl failed: {r.stderr.strip()}")
    except Exception as e:
        logger.error(f"❌ set_volume failed: {e}")
    return False


def lock_computer() -> bool:
    """Lock the session."""
    try:
        return _run(["loginctl", "lock-session"]).returncode == 0
    except Exception as e:
        logger.error(f"❌ lock failed: {e}")
        return False


def shutdown() -> bool:
    """Power off in one minute (cancel with cancel_shutdown)."""
    try:
        return _run(["shutdown", "-h", "+1", "NOVA: shutting down in 1 minute"]).returncode == 0
    except Exception as e:
        logger.error(f"❌ shutdown failed: {e}")
        return False


def restart() -> bool:
    """Reboot in one minute (cancel with cancel_shutdown)."""
    try:
        return _run(["shutdown", "-r", "+1", "NOVA: restarting in 1 minute"]).returncode == 0
    except Exception as e:
        logger.error(f"❌ restart failed: {e}")
        return False


def cancel_shutdown() -> bool:
    """Cancel a scheduled shutdown or restart."""
    try:
        return _run(["shutdown", "-c"]).returncode == 0
    except Exception:
        return False


def list_windows() -> list[dict]:
    """Open windows (title, app_id, window_id, pid...). Empty when unavailable."""
    r = cul.try_call("list_windows")
    data = (r or {}).get("data") or []
    if isinstance(data, dict):
        data = data.get("windows", [])
    return data if isinstance(data, list) else []


def focused_window() -> Optional[dict]:
    """The window holding keyboard focus, or None."""
    r = cul.try_call("focused_window")
    data = (r or {}).get("data")
    if isinstance(data, dict):
        return data.get("window", data)
    return None


def focus_window_by_title(fragment: str) -> bool:
    """Bring the first window whose title or app id contains fragment to the front."""
    frag = fragment.lower()
    for w in list_windows():
        ident = f"{w.get('title', '')} {w.get('app_id', '')} {w.get('wm_class', '')}".lower()
        if frag in ident and w.get("window_id") is not None:
            return cul.try_call("activate_window", {"window_id": w["window_id"]}) is not None
    return False


def minimize_all() -> bool:
    """Minimise every window (GNOME's Super+H on each, since show-desktop is unbound)."""
    wins = list_windows()
    if not wins:
        logger.error("❌ minimize_all: window list unavailable")
        return False
    ok = 0
    for w in wins:
        if w.get("window_id") is None:
            continue
        if cul.try_call("activate_window", {"window_id": w["window_id"]}) and \
                cul.try_call("press_key", {"key": "Super+h"}):
            ok += 1
    return ok > 0


def maximize_window() -> bool:
    """Maximise the focused window (Super+Up)."""
    return cul.try_call("press_key", {"key": "Super+Up"}) is not None
