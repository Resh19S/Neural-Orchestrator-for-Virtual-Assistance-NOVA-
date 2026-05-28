"""
Browser Automation
Opens Chrome with URLs, performs searches, opens YouTube.
Uses subprocess — no Selenium dependency for MVP.
"""

import os
import subprocess
import urllib.parse
import logging
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

_USERNAME = os.environ.get("USERNAME", "")

# Common Chrome install locations (checked in order)
_CHROME_PATHS = [
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    rf"C:\Users\{_USERNAME}\AppData\Local\Google\Chrome\Application\chrome.exe",
]

# Chrome user data dir and profile — bypasses the "Who's using Chrome?" picker
_CHROME_USER_DATA = rf"C:\Users\{_USERNAME}\AppData\Local\Google\Chrome\User Data"
_CHROME_PROFILE   = "Profile 8"   # Reshal Dahima


def _find_chrome() -> str:
    """
    Return the path to chrome.exe.
    Falls back to 'chrome' (relies on PATH) if no known path exists.
    """
    for p in _CHROME_PATHS:
        if Path(p).exists():
            return p
    return "chrome"


def open_url(url: str) -> bool:
    """
    Open a URL in Chrome. Uses --new-tab so an existing Chrome window gets
    a new tab instead of spawning a fresh process with the profile picker.

    Args:
        url: The URL to open. https:// is prepended if no scheme present.

    Returns:
        True on successful launch.
    """
    if not url or not url.strip():
        logger.warning("open_url called with empty URL")
        return False

    url = url.strip()
    if not url.startswith(("http://", "https://", "chrome://", "file://")):
        url = "https://" + url

    chrome = _find_chrome()
    try:
        subprocess.Popen([
            chrome,
            f"--user-data-dir={_CHROME_USER_DATA}",
            f"--profile-directory={_CHROME_PROFILE}",
            "--start-maximized",
            url,
        ])
        logger.info(f"Opened URL: {url}")
        return True
    except FileNotFoundError:
        try:
            subprocess.Popen(["start", "", url], shell=True)
            logger.info(f"Opened URL via start: {url}")
            return True
        except Exception as e:
            logger.error(f"Failed to open URL {url}: {e}")
            return False
    except Exception as e:
        logger.error(f"Browser error opening {url}: {e}")
        return False


def search_google(query: str) -> bool:
    """
    Open Chrome with a Google search for the given query.

    Args:
        query: Search query string.

    Returns:
        True on successful launch.
    """
    if not query or not query.strip():
        logger.warning("search_google called with empty query")
        return False

    encoded = urllib.parse.quote_plus(query.strip())
    url = f"https://www.google.com/search?q={encoded}"
    logger.info(f"Searching Google: '{query}'")
    return open_url(url)


def open_youtube(query: Optional[str] = None) -> bool:
    """
    Open YouTube homepage, or search YouTube if a query is provided.

    Args:
        query: Optional search query. If None, opens YouTube homepage.

    Returns:
        True on successful launch.
    """
    if query and query.strip():
        encoded = urllib.parse.quote_plus(query.strip())
        url = f"https://www.youtube.com/results?search_query={encoded}"
        logger.info(f"Searching YouTube: '{query}'")
    else:
        url = "https://www.youtube.com"
        logger.info("Opening YouTube homepage")

    return open_url(url)


def search_images(query: str) -> bool:
    """
    Open Chrome with a Google Images search for the given query.

    Args:
        query: Search query string.

    Returns:
        True on successful launch.
    """
    if not query or not query.strip():
        logger.warning("search_images called with empty query")
        return False

    encoded = urllib.parse.quote_plus(query.strip())
    url = f"https://www.google.com/search?q={encoded}&tbm=isch"
    logger.info(f"Searching Google Images: '{query}'")
    return open_url(url)


def open_gmail() -> bool:
    """Open Gmail in Chrome."""
    return open_url("https://mail.google.com")


def open_github() -> bool:
    """Open GitHub in Chrome."""
    return open_url("https://github.com")


if __name__ == "__main__":
    print("Testing browser module...")
    print("Chrome path:", _find_chrome())
    result = search_google("Python tutorials")
    print(f"Search result: {'ok' if result else 'failed'}")
