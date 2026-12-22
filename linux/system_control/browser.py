"""
Browser actions for Linux: open URLs and searches in the user's default browser.

Uses `gio open`, which hands the URL to the default browser (Opera GX here,
a Flatpak), so an existing window gets a new tab.
"""

import logging
import subprocess
import urllib.parse
from typing import Optional

logger = logging.getLogger(__name__)


def open_url(url: str) -> bool:
    """Open a URL in the default browser. https:// is added when no scheme is given."""
    if not url or not url.strip():
        logger.warning("⚠️  open_url called with empty URL")
        return False
    url = url.strip()
    if not url.startswith(("http://", "https://", "file://", "about:")):
        url = ("http://" if url.startswith(("localhost", "127.")) else "https://") + url
    try:
        subprocess.Popen(["gio", "open", url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True)
        logger.info(f"✅ opened URL: {url}")
        return True
    except Exception as e:
        logger.error(f"❌ failed to open {url}: {e}")
        return False


def search_google(query: str) -> bool:
    """Open a Google search for query."""
    if not query or not query.strip():
        return False
    return open_url("https://www.google.com/search?q=" + urllib.parse.quote_plus(query.strip()))


def open_youtube(query: Optional[str] = None) -> bool:
    """Open YouTube, or a YouTube search when query is given."""
    if query and query.strip():
        return open_url("https://www.youtube.com/results?search_query=" + urllib.parse.quote_plus(query.strip()))
    return open_url("https://www.youtube.com")


def search_images(query: str) -> bool:
    """Open a Google Images search for query."""
    if not query or not query.strip():
        return False
    return open_url("https://www.google.com/search?tbm=isch&q=" + urllib.parse.quote_plus(query.strip()))


def open_gmail() -> bool:
    """Open Gmail."""
    return open_url("https://mail.google.com")


def open_github() -> bool:
    """Open GitHub."""
    return open_url("https://github.com")
