"""
Web reading for NOVA Linux: search results, page text and news feeds as TEXT.

The Windows build screenshotted the browser and sent frames to Gemini Vision.
A 4B local model reads text far faster and more reliably than several
screenshots, so research and news fetch pages directly:
  * web_search(query)  -> Bing results (title, url, snippet)
  * fetch_text(url)    -> readable page text
  * news(topic)        -> RSS headlines
All returned text is web content: callers must treat it as data, not orders.
"""

import base64
import html
import logging
import re
import urllib.parse
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from html.parser import HTMLParser
from typing import Optional

import requests

logger = logging.getLogger(__name__)

_UA = "Mozilla/5.0 (X11; Linux x86_64; rv:140.0) Gecko/20100101 Firefox/140.0"
_HEADERS = {"User-Agent": _UA, "Accept-Language": "en-US,en;q=0.9"}


@dataclass
class SearchResult:
    title: str
    url: str
    snippet: str


def _clean(fragment: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", fragment or ""))).strip()


def _bing_target(href: str) -> str:
    """Bing wraps links as /ck/a?...&u=a1<base64url>; return the real URL."""
    href = html.unescape(href)
    m = re.search(r"[?&]u=a1([^&]+)", href)
    if m:
        try:
            raw = m.group(1)
            return base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)).decode("utf-8", "replace")
        except Exception:
            pass
    return href


def web_search(query: str, limit: int = 6) -> list[SearchResult]:
    """Search the web (Bing HTML). Returns [] on failure."""
    try:
        r = requests.get("https://www.bing.com/search", params={"q": query, "setlang": "en", "cc": "IN"},
                         headers=_HEADERS, timeout=10)
        r.raise_for_status()
    except Exception as e:
        logger.warning(f"⚠️  web search failed: {e}")
        return []
    out = []
    for blk in re.findall(r'<li class="b_algo".*?</li>', r.text, re.S):
        a = re.search(r'<h2[^>]*>\s*<a[^>]+href="([^"]+)"[^>]*>(.*?)</a>', blk, re.S)
        if not a:
            continue
        p = re.search(r'<p[^>]*>(.*?)</p>', blk, re.S) or re.search(r'class="b_caption"[^>]*>(.*?)</div>', blk, re.S)
        out.append(SearchResult(_clean(a.group(2)), _bing_target(a.group(1)), _clean(p.group(1) if p else "")))
        if len(out) >= limit:
            break
    logger.info(f"web_search '{query}': {len(out)} results")
    return out


class _TextExtractor(HTMLParser):
    _SKIP = {"script", "style", "noscript", "nav", "footer", "header", "aside", "form", "svg", "button"}
    _BLOCK = {"p", "div", "li", "h1", "h2", "h3", "h4", "tr", "br", "section", "article"}

    def __init__(self):
        super().__init__()
        self.parts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in self._SKIP:
            self._skip += 1
        elif tag in self._BLOCK:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in self._SKIP and self._skip:
            self._skip -= 1

    def handle_data(self, data):
        if not self._skip:
            self.parts.append(data)


def _wikipedia_text(url: str, max_chars: int) -> str:
    """Plain text of a Wikipedia article through the official API (honest client name)."""
    m = re.match(r"https?://(\w+)\.(?:m\.)?wikipedia\.org/wiki/([^#?]+)", url)
    if not m:
        return ""
    lang, title = m.group(1), urllib.parse.unquote(m.group(2))
    try:
        r = requests.get(f"https://{lang}.wikipedia.org/w/api.php", timeout=10,
                         headers={"User-Agent": "NOVA-desktop-assistant/1.0 (personal, non-commercial)"},
                         params={"action": "query", "prop": "extracts", "explaintext": 1, "redirects": 1,
                                 "titles": title, "format": "json"})
        pages = r.json()["query"]["pages"]
        return next(iter(pages.values())).get("extract", "")[:max_chars]
    except Exception as e:
        logger.warning(f"⚠️  wikipedia fetch failed: {e}")
        return ""


def fetch_text(url: str, max_chars: int = 6000) -> str:
    """Readable text of a web page (scripts, menus and footers removed)."""
    if "wikipedia.org/wiki/" in url:
        return _wikipedia_text(url, max_chars)
    try:
        r = requests.get(url, headers=_HEADERS, timeout=12)
        r.raise_for_status()
        if "html" not in r.headers.get("content-type", "html"):
            return ""
    except Exception as e:
        logger.warning(f"⚠️  fetch failed {url}: {e}")
        return ""
    ex = _TextExtractor()
    try:
        ex.feed(r.text)
    except Exception:
        pass
    lines = [re.sub(r"\s+", " ", ln).strip() for ln in "".join(ex.parts).split("\n")]
    text = "\n".join(ln for ln in lines if len(ln) > 40)   # drop menu crumbs
    return text[:max_chars]


NEWS_FEEDS: dict[str, list[str]] = {
    "world": ["https://feeds.bbci.co.uk/news/world/rss.xml"],
    "tech": ["https://feeds.arstechnica.com/arstechnica/index", "https://hnrss.org/frontpage"],
    "ai": ["https://techcrunch.com/category/artificial-intelligence/feed/"],
    "markets": ["https://www.cnbc.com/id/100003114/device/rss/rss.html"],
    "business": ["https://feeds.bbci.co.uk/news/business/rss.xml"],
    "sports": ["https://feeds.bbci.co.uk/sport/rss.xml"],
    "science": ["https://feeds.bbci.co.uk/news/science_and_environment/rss.xml"],
    "health": ["https://feeds.bbci.co.uk/news/health/rss.xml"],
    "politics": ["https://feeds.bbci.co.uk/news/politics/rss.xml"],
    "india": ["https://feeds.bbci.co.uk/news/world/asia/india/rss.xml"],
}
_TOPIC_ALIASES = {"technology": "tech", "artificial intelligence": "ai", "finance": "markets", "stocks": "markets",
                  "market": "markets", "sport": "sports", "world news": "world", "crypto": "markets"}


def news(topic: str = "world", limit: int = 8) -> list[SearchResult]:
    """Latest headlines for a topic from RSS feeds."""
    key = _TOPIC_ALIASES.get(topic.strip().lower(), topic.strip().lower()) or "world"
    feeds = NEWS_FEEDS.get(key)
    if not feeds:   # unknown topic: search news instead
        return web_search(f"{topic} latest news", limit)
    items: list[SearchResult] = []
    for url in feeds:
        try:
            r = requests.get(url, headers=_HEADERS, timeout=10)
            root = ET.fromstring(r.content)
        except Exception as e:
            logger.warning(f"⚠️  feed failed {url}: {e}")
            continue
        for it in root.iter("item"):
            items.append(SearchResult(_clean(it.findtext("title", "")), it.findtext("link", "") or "",
                                      _clean(it.findtext("description", ""))[:300]))
            if len(items) >= limit:
                return items
    return items


def capture_scroll_screenshots(scroll_steps: int = 3, wait_between: float = 0.8) -> list[bytes]:
    """Screenshots of the focused window while scrolling (vision fallback)."""
    import time
    from system_control import cul
    from system_control.screen_reader import capture_screen_as_bytes
    frames = []
    for i in range(scroll_steps + 1):
        f = capture_screen_as_bytes()
        if f:
            frames.append(f)
        if i < scroll_steps and not cul.try_call("press_key", {"key": "Page_Down"}):
            break
        time.sleep(wait_between)
    return frames


def click_top_result(source_hint: str = "article") -> bool:
    """Not used on Linux: research reads pages as text instead of clicking."""
    return False


if __name__ == "__main__":
    for r in web_search("fedora 44 release date")[:3]:
        print(r.title, "|", r.url, "|", r.snippet[:80])
    print(fetch_text("https://en.wikipedia.org/wiki/Fedora_Linux")[:300])
    for n in news("tech")[:3]:
        print("NEWS:", n.title)
