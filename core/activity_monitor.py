"""
Activity Monitor
Background thread that watches the active window title every 15 seconds.
When it detects a study/research session, it fires a HUD suggestion.

Two-tier detection:
  Tier 1 (free): window title keyword heuristic — runs every 15s, no API calls
  Tier 2 (one Gemini Vision call): triggered only when Tier 1 flags something

Disabled by default — HUD monitor toggle must be ON for it to fire.
DND toggle suppresses suggestions without stopping the monitor loop.
"""

import logging
import re
import threading
import time
from typing import Optional, TYPE_CHECKING

if TYPE_CHECKING:
    from core.llm_manager import LLMManager

logger = logging.getLogger(__name__)

# Tier 1 heuristic: window title patterns that suggest active reading/study
_STUDY_TITLE_RE = re.compile(
    r"\b(?:"
    r"wikipedia|tutorial|course|lecture|lesson|documentation|docs|"
    r"guide|how\s+to|explained?|understanding|introduction\s+to|"
    r"learn|study|research|overview|deep\s+dive|primer|"
    r"arxiv|paper|journal|medium\.com|substack|"
    r"stackoverflow|github|devdocs|mdn|"
    r"youtube.*(?:tutorial|explained?|course|lecture|how\s+to|learn|guide)"
    r")\b",
    re.IGNORECASE,
)

# Topics too generic to surface a suggestion for
_SKIP_TOPICS = {"youtube", "google", "chrome", "browser", "new tab", ""}

# Cooldown per topic slug (seconds) — won't re-fire for same topic within this window
_TOPIC_COOLDOWN_S = 1800  # 30 minutes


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


def _slugify(text: str) -> str:
    return re.sub(r"\W+", "_", text.lower()).strip("_")[:60]


class ActivityMonitor:
    """
    Lightweight background watcher. Runs on its own daemon thread.
    Call start() once after HUD is up.

    Attributes:
        enabled:  Whether the monitor loop is active (HUD eye-toggle).
        dnd:      Suppress suggestions without stopping the loop (HUD DND toggle).
    """

    def __init__(self, llm: "LLMManager", poll_interval: float = 15.0):
        self._llm = llm
        self._poll_interval = poll_interval
        self._enabled = False          # off by default — user must turn on
        self._dnd = False
        self._cooldowns: dict[str, float] = {}   # slug → last_fired_time
        self._thread: Optional[threading.Thread] = None
        self._stop_event = threading.Event()
        self._suggestion_callback = None   # set by wire_callback()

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
        """
        Register the function to call when a suggestion is ready.
        callback(topic: str, message: str) will be called from the monitor thread.
        """
        self._suggestion_callback = callback

    def start(self) -> None:
        """Start the background monitoring thread."""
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
        if not title or not _STUDY_TITLE_RE.search(title):
            return

        # Tier 1 passed — extract a rough topic from the title
        topic = self._extract_topic_from_title(title)
        if not topic or _slugify(topic) in _SKIP_TOPICS:
            return

        slug = _slugify(topic)
        now = time.time()
        if now - self._cooldowns.get(slug, 0) < _TOPIC_COOLDOWN_S:
            return   # still in cooldown for this topic

        logger.debug(f"Tier 1 flagged: '{title}' → topic='{topic}'")

        # Tier 2 — one Gemini Vision call to confirm and refine topic
        confirmed_topic = self._confirm_with_vision(topic)
        if not confirmed_topic:
            return

        # Cooldown check again with confirmed topic (may differ slightly)
        confirmed_slug = _slugify(confirmed_topic)
        if now - self._cooldowns.get(confirmed_slug, 0) < _TOPIC_COOLDOWN_S:
            return

        self._cooldowns[confirmed_slug] = now

        # Update context graph with what the user is reading/studying
        try:
            from core import context_graph as _cg
            _cg.update_focus(confirmed_topic)
        except Exception:
            pass

        if self._dnd:
            logger.debug(f"DND active — suppressing suggestion for '{confirmed_topic}'")
            return

        msg = (
            f"Studying {confirmed_topic}, Sir? "
            f"Want me to research it and draft a report in the background?"
        )
        logger.info(f"ActivityMonitor suggestion: {confirmed_topic}")

        if self._suggestion_callback:
            self._suggestion_callback(confirmed_topic, msg)

    def _extract_topic_from_title(self, title: str) -> str:
        """
        Strip browser/app chrome from the window title to get the subject.
        e.g. "Quantum Computing - Wikipedia" → "Quantum Computing"
             "How Transformers Work - YouTube" → "How Transformers Work"
        """
        # Remove trailing app/site names after separators
        topic = re.split(r"\s*[-–|•·]\s*(?:Wikipedia|YouTube|Google|Chrome|Firefox|Edge|Brave|Safari)", title)[0]
        # Remove leading "Watch " from YouTube titles
        topic = re.sub(r"^Watch\s+", "", topic, flags=re.IGNORECASE)
        # Collapse and trim
        topic = re.sub(r"\s+", " ", topic).strip()
        # Drop if too short or looks like a URL
        if len(topic) < 4 or "://" in topic or topic.lower() in _SKIP_TOPICS:
            return ""
        return topic[:80]

    def _confirm_with_vision(self, hint_topic: str) -> Optional[str]:
        """
        One Gemini Vision call: capture screen, ask if this is a study/research session.
        Returns the confirmed topic string, or None if not a study session.
        """
        try:
            from system_control.screen_reader import capture_screen_as_bytes
            from google.genai import types as genai_types

            img_bytes = capture_screen_as_bytes()
            if not img_bytes:
                return None

            system_block = (self._llm._system_context + "\n\n") if self._llm._system_context else ""
            prompt = (
                f"{system_block}"
                f"Look at this screenshot. The active window title hints at the topic: \"{hint_topic}\".\n\n"
                f"Answer ONLY with a JSON object in this exact format:\n"
                f'  {{"is_study": true/false, "topic": "concise topic name or empty string"}}\n\n'
                f"is_study = true if the screen shows the user actively reading, watching, or studying "
                f"something substantive (article, tutorial, video, documentation, research paper).\n"
                f"is_study = false if it is: a movie/show for entertainment, social media scrolling, "
                f"gaming, email/chat, a file manager, or anything not clearly educational/research.\n"
                f"topic = the specific subject being studied, in 2-5 words (empty string if is_study=false).\n"
                f"Return ONLY the JSON. No explanation."
            )

            import time as _time
            elapsed = _time.time() - self._llm._last_call_time
            if elapsed < 1.0:
                _time.sleep(1.0 - elapsed)

            self._llm._last_call_time = _time.time()
            response = self._llm.client.models.generate_content(
                model=self._llm.config.model,
                contents=[
                    genai_types.Part.from_bytes(data=img_bytes, mime_type="image/jpeg"),
                    prompt,
                ],
            )
            raw = response.text.strip()

            import json as _json
            cleaned = raw.strip("`").strip()
            if cleaned.lower().startswith("json"):
                cleaned = cleaned[4:].strip()
            data = _json.loads(cleaned)

            if data.get("is_study") and data.get("topic"):
                return str(data["topic"]).strip()
            return None

        except Exception as e:
            logger.warning(f"Vision confirm failed: {e}")
            # Tier 1 was confident enough — fall back to hint topic
            return hint_topic
