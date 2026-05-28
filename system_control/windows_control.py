"""
Windows System Control
Screenshot, volume, lock, shutdown, restart, window management.
"""

import ctypes
import logging
import subprocess
from datetime import datetime
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)


def take_screenshot() -> Optional[str]:
    """
    Capture the full screen and save to the Desktop.

    Returns:
        Absolute path to saved PNG file, or None on failure.
    """
    try:
        import pyautogui
        from PIL import Image  # noqa: F401 — ensure pillow is available

        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        filename = f"nova_screenshot_{timestamp}.png"
        save_path = Path.home() / "Desktop" / filename

        screenshot = pyautogui.screenshot()
        screenshot.save(str(save_path))
        logger.info(f"Screenshot saved: {save_path}")
        return str(save_path)

    except ImportError as e:
        logger.error(f"Screenshot dependency missing: {e}")
        return None
    except Exception as e:
        logger.error(f"Screenshot failed: {e}")
        return None


def set_volume(level: int) -> bool:
    """
    Set system volume to an absolute level (0–100).

    Tries pycaw first (precise). Falls back to nircmd if available,
    then falls back to pyautogui key presses (approximate).

    Args:
        level: Target volume level, 0–100.

    Returns:
        True on success, False on failure.
    """
    level = max(0, min(100, level))

    # Attempt 1: pycaw (most precise)
    try:
        from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume
        from comtypes import CLSCTX_ALL

        devices = AudioUtilities.GetSpeakers()
        interface = devices.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
        volume_ctrl = interface.QueryInterface(IAudioEndpointVolume)

        # Convert 0-100 to scalar 0.0-1.0
        scalar = level / 100.0
        volume_ctrl.SetMasterVolumeLevelScalar(scalar, None)
        logger.info(f"Volume set to {level}% via pycaw")
        return True

    except ImportError:
        logger.debug("pycaw not available, trying fallback")
    except Exception as e:
        logger.debug(f"pycaw failed: {e}, trying fallback")

    # Attempt 2: nircmd (if present in data/tools/)
    nircmd = Path(__file__).parent.parent / "data" / "tools" / "nircmd.exe"
    if nircmd.exists():
        try:
            # nircmd setsysvolume takes 0-65535
            vol_val = int(level / 100 * 65535)
            subprocess.run([str(nircmd), "setsysvolume", str(vol_val)], check=True)
            logger.info(f"Volume set to {level}% via nircmd")
            return True
        except Exception as e:
            logger.debug(f"nircmd failed: {e}")

    # Attempt 3: pyautogui key simulation (approximate)
    try:
        import pyautogui

        # Mute first to get to 0, then press volume up N times
        # Each press is roughly 2% on most Windows systems
        pyautogui.press("volumemute")  # Toggle mute on
        pyautogui.press("volumemute")  # Toggle mute off (back to previous)

        # Simulate setting volume via key presses
        # Press volumedown 50 times to reach ~0, then press up to target
        for _ in range(50):
            pyautogui.press("volumedown")
        presses = int(level / 2)
        for _ in range(presses):
            pyautogui.press("volumeup")

        logger.info(f"Volume approximately set to {level}% via key simulation")
        return True

    except ImportError:
        logger.error("pyautogui not available for volume fallback")
        return False
    except Exception as e:
        logger.error(f"Volume key simulation failed: {e}")
        return False


def lock_computer() -> bool:
    """
    Lock the Windows workstation immediately.

    Returns:
        True on success.
    """
    try:
        ctypes.windll.user32.LockWorkStation()
        logger.info("Computer locked")
        return True
    except Exception as e:
        logger.error(f"Lock failed: {e}")
        return False


def shutdown() -> bool:
    """
    Initiate system shutdown with a 10-second delay.
    User can cancel with: shutdown /a

    Returns:
        True if shutdown command was issued.
    """
    try:
        subprocess.run(["shutdown", "/s", "/t", "10"], check=True)
        logger.info("Shutdown initiated (10 second delay)")
        return True
    except Exception as e:
        logger.error(f"Shutdown failed: {e}")
        return False


def restart() -> bool:
    """
    Initiate system restart with a 10-second delay.
    User can cancel with: shutdown /a

    Returns:
        True if restart command was issued.
    """
    try:
        subprocess.run(["shutdown", "/r", "/t", "10"], check=True)
        logger.info("Restart initiated (10 second delay)")
        return True
    except Exception as e:
        logger.error(f"Restart failed: {e}")
        return False


def cancel_shutdown() -> bool:
    """Cancel a pending shutdown or restart."""
    try:
        subprocess.run(["shutdown", "/a"], check=True)
        logger.info("Shutdown/restart cancelled")
        return True
    except Exception as e:
        logger.error(f"Cancel shutdown failed: {e}")
        return False


def minimize_all() -> bool:
    """
    Show desktop by minimizing all windows (Win+D).

    Returns:
        True on success.
    """
    try:
        import pyautogui
        pyautogui.hotkey("win", "d")
        logger.info("Minimized all windows")
        return True
    except ImportError:
        logger.error("pyautogui not available for minimize_all")
        return False
    except Exception as e:
        logger.error(f"minimize_all failed: {e}")
        return False


def maximize_window() -> bool:
    """
    Maximize the current foreground window (Win+Up).

    Returns:
        True on success.
    """
    try:
        import pyautogui
        pyautogui.hotkey("win", "up")
        logger.info("Maximized window")
        return True
    except ImportError:
        logger.error("pyautogui not available for maximize_window")
        return False
    except Exception as e:
        logger.error(f"maximize_window failed: {e}")
        return False


if __name__ == "__main__":
    print("Testing screenshot...")
    path = take_screenshot()
    if path:
        print(f"  screenshot saved: {path}")
    else:
        print("  screenshot failed")
