"""
Screen capture for vision: returns a downscaled JPEG of the desktop.
Capture goes through computer-use-linux (GNOME Wayland blocks direct capture).
"""

import io
import logging
import tempfile
from pathlib import Path

logger = logging.getLogger(__name__)

MAX_SIDE = 1024   # ~640 image tokens: ~12 s on the RX 6500; 1344 px doubles that for no gain in tests


def to_jpeg(png_path: str, max_side: int = MAX_SIDE) -> bytes:
    """Load an image file, downscale, return JPEG bytes."""
    from PIL import Image
    img = Image.open(png_path).convert("RGB")
    img.thumbnail((max_side, max_side))
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=80)
    return buf.getvalue()


def capture_screen_as_bytes() -> bytes | None:
    """Capture the full screen and return JPEG bytes, or None on failure."""
    from system_control.windows_control import take_screenshot
    with tempfile.TemporaryDirectory() as d:
        path = take_screenshot(str(Path(d) / "screen.png"))
        if not path:
            return None
        try:
            return to_jpeg(path)
        except Exception as e:
            logger.error(f"❌ screen capture conversion failed: {e}")
            return None
