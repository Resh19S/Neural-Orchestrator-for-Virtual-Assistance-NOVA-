"""
Screen Reader
Captures the current screen and returns it as bytes for Gemini Vision.
Used by LLMManager.read_screen() to answer questions about on-screen content.
"""

import io
import logging

logger = logging.getLogger(__name__)


def capture_screen_as_bytes() -> bytes | None:
    """
    Capture the full screen and return it as JPEG bytes.

    Returns:
        JPEG image bytes, or None on failure.
    """
    try:
        import pyautogui
        screenshot = pyautogui.screenshot()
        buf = io.BytesIO()
        screenshot.save(buf, format="JPEG", quality=75)
        return buf.getvalue()
    except Exception as e:
        logger.error(f"Screen capture failed: {e}")
        return None
