"""
Clipboard on Wayland via wl-clipboard (wl-copy / wl-paste).
Pasting into another app focuses it and sends Ctrl+V through computer-use-linux.
"""

import logging
import subprocess
import time

logger = logging.getLogger(__name__)


def read_clipboard() -> str:
    """Current clipboard text, or ""."""
    try:
        r = subprocess.run(["wl-paste", "--no-newline", "--type", "text"], capture_output=True, text=True, timeout=3)
        return r.stdout.strip() if r.returncode == 0 else ""
    except Exception as e:
        logger.error(f"❌ read clipboard failed: {e}")
        return ""


def write_clipboard(text: str) -> bool:
    """Put text on the clipboard."""
    try:
        r = subprocess.run(["wl-copy"], input=text, text=True, timeout=3)
        return r.returncode == 0
    except Exception as e:
        logger.error(f"❌ write clipboard failed: {e}")
        return False


def clear_clipboard() -> bool:
    """Empty the clipboard."""
    try:
        return subprocess.run(["wl-copy", "--clear"], timeout=3).returncode == 0
    except Exception as e:
        logger.error(f"❌ clear clipboard failed: {e}")
        return False


def paste_to_window(app_name: str = "") -> bool:
    """Focus app_name's window (if given) and press Ctrl+V."""
    from system_control import cul
    from system_control.windows_control import focus_window_by_title
    if app_name and focus_window_by_title(app_name):
        time.sleep(0.3)
    return cul.try_call("press_key", {"key": "Ctrl+v"}) is not None
