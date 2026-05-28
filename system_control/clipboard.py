"""
Clipboard Control
Read, write, clear, and paste clipboard contents.
Uses pyperclip for clipboard access and pyautogui for paste simulation.
"""

import logging
import time
from typing import Optional

import pyperclip
import pyautogui

logger = logging.getLogger(__name__)


def read_clipboard() -> str:
    """
    Return the current clipboard text content.

    Returns:
        Clipboard text, or empty string if clipboard is empty or contains non-text.
    """
    try:
        text = pyperclip.paste()
        return text.strip() if text else ""
    except Exception as e:
        logger.error(f"Failed to read clipboard: {e}")
        return ""


def write_clipboard(text: str) -> bool:
    """
    Write text to the clipboard.

    Args:
        text: The text to copy.

    Returns:
        True on success, False on failure.
    """
    try:
        pyperclip.copy(text)
        logger.info(f"Copied to clipboard: {text[:60]}{'...' if len(text) > 60 else ''}")
        return True
    except Exception as e:
        logger.error(f"Failed to write clipboard: {e}")
        return False


def clear_clipboard() -> bool:
    """
    Clear the clipboard contents.

    Returns:
        True on success, False on failure.
    """
    try:
        pyperclip.copy("")
        logger.info("Clipboard cleared")
        return True
    except Exception as e:
        logger.error(f"Failed to clear clipboard: {e}")
        return False


def paste_to_window(app_name: str = "") -> bool:
    """
    Send Ctrl+V to paste clipboard contents.

    If app_name is provided, attempts to bring that window to focus first
    using pygetwindow before sending the keystroke.
    If no app_name, pastes into whatever window currently has focus.

    Args:
        app_name: Optional app window title fragment to target (e.g. "notepad").

    Returns:
        True on success, False on failure.
    """
    try:
        if app_name:
            try:
                import pygetwindow as gw
                # Find window by partial title match (case-insensitive)
                matches = gw.getWindowsWithTitle(app_name)
                if not matches:
                    # Try case-insensitive partial match
                    all_windows = gw.getAllWindows()
                    matches = [w for w in all_windows if app_name.lower() in w.title.lower()]

                if matches:
                    win = matches[0]
                    win.activate()
                    time.sleep(0.3)  # brief pause for focus to settle
                    logger.info(f"Focused window: '{win.title}'")
                else:
                    logger.warning(f"No window found matching '{app_name}' — pasting to current focus")
            except ImportError:
                logger.warning("pygetwindow not available — pasting to current focus")
            except Exception as e:
                logger.warning(f"Window focus failed for '{app_name}': {e} — pasting to current focus")

        pyautogui.hotkey("ctrl", "v")
        logger.info("Pasted via Ctrl+V")
        return True

    except Exception as e:
        logger.error(f"Paste failed: {e}")
        return False


if __name__ == "__main__":
    print("Testing clipboard module...")

    print("Writing 'Hello from NOVA' to clipboard...")
    write_clipboard("Hello from NOVA")

    print(f"Reading clipboard: '{read_clipboard()}'")

    print("Clearing clipboard...")
    clear_clipboard()
    print(f"After clear: '{read_clipboard()}'")
