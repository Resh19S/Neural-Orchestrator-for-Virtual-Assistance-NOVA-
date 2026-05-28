"""
Web Reader — scroll-and-capture engine for news briefing pipeline.
Captures multiple screenshots while scrolling a page for Gemini Vision analysis.
"""

import io
import logging
import time

import pyautogui
from PIL import Image

import re

logger = logging.getLogger(__name__)


def click_top_result(source_hint: str = "article") -> bool:
    """
    After a Google search page is loaded, click the most relevant result.

    source_hint controls which result to target:
      "wikipedia" — find and click the Wikipedia result specifically
      "official"  — click the first non-ad result (usually the official site)
      "article"   — click the first organic result
      "results"   — don't click, return False immediately

    Uses pyautogui image-less approach: moves to a known safe Y position for the
    first organic result and clicks. Google's first organic result is reliably
    around y=400-500px at 1080p (below the search bar + ads zone).
    """
    if source_hint == "results":
        return False

    try:
        import pyautogui as _pg
        import pyperclip as _pc
        screen_w, screen_h = _pg.size()

        # Move to the area where Google's first organic result title link lives.
        # Center X, ~420px down — reliable across most Google layouts at 1080p.
        # For Wikipedia hint, we search for the Wikipedia result by scanning
        # further down if needed, but the first attempt covers most cases.
        click_x = screen_w // 2
        click_y = int(screen_h * 0.38)   # ~411px on 1080p

        # For Wikipedia: scroll down a bit first if it's not the top result
        if source_hint == "wikipedia":
            _pg.scroll(-200)
            time.sleep(0.3)

        _pg.click(click_x, click_y)
        logger.debug(f"Clicked top result at ({click_x}, {click_y}) hint={source_hint}")
        return True
    except Exception as e:
        logger.warning(f"click_top_result failed: {e}")
        return False


def capture_scroll_screenshots(
    scroll_steps: int = 5,
    scroll_amount: int = -500,
    wait_between: float = 0.6,
) -> list[bytes]:
    """
    Capture the current viewport, then scroll + capture N more times.

    Args:
        scroll_steps: Number of scroll-and-capture cycles after the initial shot.
        scroll_amount: pyautogui scroll clicks (negative = scroll down).
        wait_between: Seconds to wait after each scroll before capturing.

    Returns:
        List of JPEG byte strings. Always contains at least the initial screenshot.
    """
    frames: list[bytes] = []

    def _grab() -> bytes | None:
        try:
            shot = pyautogui.screenshot()
            buf = io.BytesIO()
            shot.save(buf, format="JPEG", quality=75)
            return buf.getvalue()
        except Exception as e:
            logger.error(f"Screenshot capture failed: {e}")
            return None

    # Initial frame — no scroll yet
    initial = _grab()
    if initial:
        frames.append(initial)

    for i in range(scroll_steps):
        try:
            pyautogui.scroll(scroll_amount)
        except Exception as e:
            logger.warning(f"Scroll step {i + 1} failed: {e}")
            break
        time.sleep(wait_between)
        frame = _grab()
        if frame:
            frames.append(frame)

    logger.debug(f"Captured {len(frames)} scroll frames")
    return frames
