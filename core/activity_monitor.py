"""
Activity Monitor
Background thread that watches the active window title every 15 seconds.
Detects what the user is doing and fires contextually appropriate suggestions.

Detection pipeline:
  Tier 1 (free):   window title keyword heuristic — runs every 15s, no API
  Tier 2 (vision): one Gemini vision call to confirm category + topic
                   only fires when Tier 1 passes, max 20 calls/day

Activity categories and their suggestion behaviour:
  study/research  → "Studying X? Want me to research in the background?"
  gaming          → "Noticed you're checking out X. Want me to open the games folder?"
  news/current    → "Following X? Want me to pull a live briefing?"
  coding/dev      → "Working on X? Want me to open it in VS Code?"
  entertainment   → silent (watching a show/movie — don't interrupt)

Disabled by default — HUD eye-toggle must be ON.
DND toggle suppresses suggestions without stopping the loop.
"""

import logging
import re
import threading
import time
from datetime import datetime
from typing import Optional, TYPE_CHECKING

if TYPE_CHECKING:
    from core.llm_manager import LLMManager

logger = logging.getLogger(__name__)

# ── Tier 1 patterns per category ─────────────────────────────────────────────

_CATEGORY_PATTERNS: dict[str, re.Pattern] = {
    "study": re.compile(
        r"\b(?:wikipedia|tutorial|course|lecture|lesson|documentation|docs|"
        r"guide|how\s+to|explained?|understanding|introduction\s+to|"
        r"learn|study|research|overview|deep\s+dive|primer|"
        r"arxiv|paper|journal|medium\.com|substack|"
        r"stackoverflow|devdocs|mdn|"
        r"youtube.*(?:tutorial|explained?|course|lecture|how\s+to|learn|guide))\b",
        re.IGNORECASE,
    ),
    "gaming": re.compile(
        r"\b(?:steam|ravenfield|minecraft|valorant|csgo|cs2|fortnite|"
        r"gta|cyberpunk|elden\s+ring|roblox|league\s+of\s+legends|lol|"
        r"twitch|ign\.com|gamespot|pcgamer|kotaku|"
        r"youtube.*(?:gameplay|gaming|playthrough|lets\s+play|game\s+review|"
        r"game\s+trailer|esports))\b",
        re.IGNORECASE,
    ),
    "news": re.compile(
        r"\b(?:bbc|cnn|reuters|bloomberg|techcrunch|theverge|wired|"
        r"hacker\s+news|ycombinator|reddit.*(?:news|world|tech|science)|"
        r"youtube.*(?:news|breaking|update|report|explained))\b",
        re.IGNORECASE,
    ),
    "coding": re.compile(
        r"\b(?:visual\s+studio\s+code|vscode|vs\s+code|"
        r"github\.com|gitlab|bitbucket|"
        r"stackoverflow\.com|"
        r"youtube.*(?:coding|programming|developer|python|javascript|react|"
        r"node|django|fastapi|rust|golang|typescript))\b",
        re.IGNORECASE,
    ),
}

# URL domain → category mapping (checked when title keywords miss)
# Covers the case where article titles don't contain site keywords
_DOMAIN_CATEGORIES: dict[str, str] = {
    # news
    "bbc.com": "news", "bbc.co.uk": "news", "cnn.com": "news",
    "reuters.com": "news", "bloomberg.com": "news", "theverge.com": "news",
    "techcrunch.com": "news", "wired.com": "news", "ycombinator.com": "news",
    "news.ycombinator.com": "news", "reddit.com": "news",
    # study
    "wikipedia.org": "study", "medium.com": "study", "substack.com": "study",
    "arxiv.org": "study", "scholar.google.com": "study",
    "stackoverflow.com": "study", "devdocs.io": "study", "mdn.io": "study",
    "developer.mozilla.org": "study",
    # coding
    "github.com": "coding", "gitlab.com": "coding", "bitbucket.org": "coding",
    # gaming
    "store.steampowered.com": "gaming", "steampowered.com": "gaming",
    "ign.com": "gaming", "gamespot.com": "gaming", "pcgamer.com": "gaming",
}

# Topics/titles too generic to surface a suggestion for
_SKIP_TOPICS = {"youtube", "google", "chrome", "browser", "new tab", "twitch", ""}

# Cooldown per topic slug (seconds) — won't re-fire for same topic in this window
_TOPIC_COOLDOWN_S = 1800  # 30 minutes

# Daily cap on Tier 2 (vision) calls — resets at midnight
_DAILY_VISION_CAP = 20

# Suggestion templates per category
_SUGGESTION_TEMPLATES: dict[str, str] = {
    "study":       "Studying {topic}, Sir? Want me to research it in the background?",
    "gaming":      "Noticed you're looking at {topic}, Sir. Want me to open the games folder or fire something up?",
    "news":        "Following {topic}, Sir? Want me to pull a live news briefing?",
    "coding":      "Working on {topic}, Sir? Want me to open it in VS Code?",
}

# Categories that should stay silent — don't interrupt
_SILENT_CATEGORIES = {"entertainment"}


def _get_active_window_title() -> str:
    """Return the title of the currently focused window. Empty string on failure."""
    try:
        import ctypes
        hwnd = ctypes.windll.user32.GetForegroundWindow()
        length = ctypes.windll.user32.GetWindowTextLengthW(hwnd)
        buf = ctypes.create_unicode_buffer(length + 1)
        ctypes.windll.user32.GetWindowTextW(hwnd, buf, length + 1)
        return buf.value.strip()
    except Exception:
        return ""


def _get_active_browser_url() -> str:
    """
    Read the current URL from the active browser window using Windows
    UI Automation — no keystrokes, no clipboard interference.
    Works with Chrome, Opera, Edge. Returns "" on any failure.
    """
    try:
        import ctypes
        import ctypes.wintypes

        hwnd = ctypes.windll.user32.GetForegroundWindow()
        length = ctypes.windll.user32.GetWindowTextLengthW(hwnd)
        buf = ctypes.create_unicode_buffer(length + 1)
        ctypes.windll.user32.GetWindowTextW(hwnd, buf, length + 1)
        title = buf.value.strip().lower()
        if not any(b in title for b in ("chrome", "opera", "edge", "firefox", "brave")):
            return ""

        # UI Automation via comtypes
        import comtypes.client
        import comtypes.gen

        UIAutomationCore = comtypes.client.GetModule("UIAutomationCore.dll")
        from comtypes.gen.UIAutomationClient import CUIAutomation8, IUIAutomation
        uia = comtypes.CoCreateInstance(CUIAutomation8, interface=IUIAutomation)

        element = uia.ElementFromHandle(hwnd)
        # Address bar in Chrome/Edge has AutomationId "address and search bar"
        # or ControlType Edit at the top of the window
        condition = uia.CreatePropertyCondition(
            30003,  # UIA_ControlTypePropertyId
            50004,  # UIA_Edit control type
        )
        edit = element.FindFirst(0x4, condition)  # TreeScope_Descendants
        if edit is None:
            return ""
        url = edit.CurrentValue
        return url.strip() if url and url.startswith("http") else ""
    except Exception:
        return ""


def _slugify(text: str) -> str:
    return re.sub(r"\W+", "_", text.lower()).strip("_")[:60]


def _classify_by_url(url: str) -> Optional[str]:
    """Check URL against known domain → category map."""
    if not url:
        return None
    try:
        from urllib.parse import urlparse
        host = urlparse(url).netloc.lower().lstrip("www.")
        # Exact match
        if host in _DOMAIN_CATEGORIES:
            return _DOMAIN_CATEGORIES[host]
        # Suffix match — e.g. "sport.bbc.com" → "bbc.com"
        for domain, cat in _DOMAIN_CATEGORIES.items():
            if host.endswith(domain):
                return cat
    except Exception:
        pass
    return None


def _tier1_classify(title: str, url: str = "") -> Optional[str]:
    """
    Run Tier 1 classification against title keywords then URL domain.
    Returns the matched category name or None.
    """
    # Title keywords first (fast, no subprocess)
    for category, pattern in _CATEGORY_PATTERNS.items():
        if pattern.search(title):
            return category
    # URL domain fallback — catches "Michael Dunlop: Ducati..." on bbc.com/sport
    if url:
        return _classify_by_url(url)
    return None


class ActivityMonitor:
    """
    Lightweight background watcher. Runs on its own daemon thread.
    Call start() once after HUD is up.
    """

    def __init__(self, llm: "LLMManager", poll_interval: float = 15.0):
        self._llm = llm
        self._poll_interval = poll_interval
        self._enabled = False
        self._dnd = False
        self._cooldowns: dict[str, float] = {}
        self._thread: Optional[threading.Thread] = None
        self._stop_event = threading.Event()
        self._suggestion_callback = None

        # Daily vision cap tracking
        self._vision_calls_today = 0
        self._vision_cap_date = datetime.now().date()

    # ── Public API ────────────────────────────────────────────────────────────

    @property
    def enabled(self) -> bool:
        return self._enabled

    @enabled.setter
    def enabled(self, value: bool) -> None:
        self._enabled = value
        logger.info(f"ActivityMonitor {'enabled' if value else 'disabled'}")

    @property
    def dnd(self) -> bool:
        return self._dnd

    @dnd.setter
    def dnd(self, value: bool) -> None:
        self._dnd = value
        logger.info(f"ActivityMonitor DND {'on' if value else 'off'}")

    def wire_callback(self, callback) -> None:
        """Register suggestion callback: callback(topic, message) called from monitor thread."""
        self._suggestion_callback = callback

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._loop, daemon=True, name="nova-activity-monitor"
        )
        self._thread.start()
        logger.info("ActivityMonitor started")

    def stop(self) -> None:
        self._stop_event.set()

    # ── Internal loop ─────────────────────────────────────────────────────────

    def _loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                if self._enabled:
                    self._tick()
            except Exception as e:
                logger.warning(f"ActivityMonitor tick error: {e}")
            self._stop_event.wait(self._poll_interval)

    def _tick(self) -> None:
        title = _get_active_window_title()
        if not title:
            return

        # Tier 1 — classify by title keywords, fall back to URL domain
        # URL fetch only attempted when title keywords miss (avoids subprocess cost)
        category = _tier1_classify(title)
        if not category:
            url = _get_active_browser_url()
            category = _tier1_classify(title, url)
        if not category:
            return

        # Silent categories — detect and save to context graph but don't interrupt
        if category in _SILENT_CATEGORIES:
            self._update_context_graph(self._extract_topic(title), category)
            return

        topic = self._extract_topic(title)
        if not topic or _slugify(topic) in _SKIP_TOPICS:
            return

        # Normalise topic slug — strip truncation artifacts (…, -, trailing noise)
        # so "Review context documenta…" always maps to the same cooldown key
        clean_topic = re.sub(r'[…\-]+$', '', topic).strip()
        # Use first 40 chars as the cooldown key so minor title variations hit same slot
        slug = _slugify(clean_topic)[:40]

        now = time.time()
        if now - self._cooldowns.get(slug, 0) < _TOPIC_COOLDOWN_S:
            return

        logger.debug(f"Tier 1: category='{category}' topic='{topic}' title='{title[:60]}'")

        # Set Tier 1 cooldown immediately — prevents repeated Tier 2 calls if
        # vision takes a long time or the same window is still active next tick
        self._cooldowns[slug] = now

        # Tier 2 — vision confirm if under daily cap
        confirmed = self._confirm_with_vision(topic, category)
        if not confirmed:
            return

        confirmed_topic, confirmed_category = confirmed

        # Also apply cooldown to the confirmed topic slug
        confirmed_slug = _slugify(confirmed_topic)[:40]
        self._cooldowns[confirmed_slug] = now

        # Always update context graph regardless of DND
        self._update_context_graph(confirmed_topic, confirmed_category)

        if self._dnd:
            logger.debug(f"DND active — suppressing suggestion for '{confirmed_topic}'")
            return

        if confirmed_category in _SILENT_CATEGORIES:
            return

        template = _SUGGESTION_TEMPLATES.get(
            confirmed_category,
            "Noticed you're looking at {topic}, Sir. Want me to help?"
        )
        message = template.format(topic=confirmed_topic)
        logger.info(f"ActivityMonitor suggestion: [{confirmed_category}] {confirmed_topic}")

        if self._suggestion_callback:
            self._suggestion_callback(confirmed_topic, message)

    def _extract_topic(self, title: str) -> str:
        """
        Strip browser/app chrome from window title to get the subject.
        e.g. "Ducati V4 specs - YouTube"  → "Ducati V4 specs"
             "How Rust works - Wikipedia"  → "How Rust works"
        """
        # Remove trailing app/site names after separators
        topic = re.split(
            r"\s*[-–|•·]\s*(?:Wikipedia|YouTube|Google|Chrome|Firefox|Edge|"
            r"Brave|Safari|Steam|Twitch|Reddit|Twitter|Instagram)\b",
            title,
        )[0]
        topic = re.sub(r"^Watch\s+", "", topic, flags=re.IGNORECASE)
        topic = re.sub(r"\s+", " ", topic).strip()
        if len(topic) < 4 or "://" in topic or topic.lower() in _SKIP_TOPICS:
            return ""
        return topic[:80]

    def _vision_cap_ok(self) -> bool:
        """Reset counter if date changed, then check cap."""
        today = datetime.now().date()
        if today != self._vision_cap_date:
            self._vision_calls_today = 0
            self._vision_cap_date = today
        if self._vision_calls_today >= _DAILY_VISION_CAP:
            logger.warning(f"ActivityMonitor: daily vision cap ({_DAILY_VISION_CAP}) reached")
            return False
        return True

    def _confirm_with_vision(
        self, hint_topic: str, hint_category: str
    ) -> Optional[tuple[str, str]]:
        """
        Tier 2 — one Gemini vision call.
        Returns (confirmed_topic, confirmed_category) or None if not interesting.
        Falls back to hint values if vision fails (Tier 1 was confident enough).
        """
        if not self._vision_cap_ok():
            # Cap hit — trust Tier 1 directly
            return (hint_topic, hint_category)

        try:
            from system_control.screen_reader import capture_screen_as_bytes
            from google.genai import types as genai_types

            img_bytes = capture_screen_as_bytes()
            if not img_bytes:
                return (hint_topic, hint_category)

            self._vision_calls_today += 1

            system_block = (self._llm._system_context + "\n\n") if self._llm._system_context else ""
            prompt = (
                f"{system_block}"
                f"Look at this screenshot. The window title hints: category='{hint_category}', topic='{hint_topic}'.\n\n"
                f"Classify what the user is actually doing. Return ONLY this JSON:\n"
                f'{{"active": true/false, "category": "<cat>", "topic": "<2-5 word topic>"}}\n\n'
                f"Categories:\n"
                f"  study      — reading docs, tutorial, Wikipedia, research paper, educational video\n"
                f"  gaming     — browsing games, watching gameplay, on Steam, game review/trailer\n"
                f"  news       — reading news, current events, tech news, live updates\n"
                f"  coding     — writing code in VS Code, reading GitHub, Stack Overflow\n"
                f"  entertainment — movie, TV show, music, social media, casual YouTube\n"
                f"  other      — anything else not worth interrupting for\n\n"
                f"active = false if the screen is idle, locked, empty, or not clearly in one of the above.\n"
                f"topic = specific subject in 2-5 words (empty string if active=false or category=other/entertainment).\n"
                f"Return ONLY the JSON. No explanation."
            )

            # Rate limit guard
            elapsed = time.time() - self._llm._last_call_time
            if elapsed < 1.0:
                time.sleep(1.0 - elapsed)
            self._llm._last_call_time = time.time()

            response = self._llm.client.models.generate_content(
                model=self._llm.config.model,
                contents=[
                    genai_types.Part.from_bytes(data=img_bytes, mime_type="image/jpeg"),
                    prompt,
                ],
            )
            raw = response.text.strip().strip("`").strip()
            if raw.lower().startswith("json"):
                raw = raw[4:].strip()

            import json as _json
            data = _json.loads(raw)

            if not data.get("active", False):
                return None
            category = data.get("category", "other").strip().lower()
            topic = data.get("topic", "").strip()

            if category in ("other", "entertainment") or not topic:
                if category == "entertainment":
                    # Still update context graph silently
                    self._update_context_graph(hint_topic, "entertainment")
                return None

            return (topic, category)

        except Exception as e:
            logger.warning(f"Vision confirm failed: {e} — using Tier 1 result")
            return (hint_topic, hint_category)

    def _update_context_graph(self, topic: str, category: str) -> None:
        """Silently update context graph with detected activity."""
        if not topic:
            return
        try:
            from core import context_graph as cg
            cg.update_focus(topic)
        except Exception:
            pass
