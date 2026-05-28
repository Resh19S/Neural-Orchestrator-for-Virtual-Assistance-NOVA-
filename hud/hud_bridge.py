"""
HUD Bridge — owns QApplication on the main thread, exposes a command queue.

Architecture
------------
  main thread  →  QApplication + Qt event loop (hud.exec_app)
  nova-worker  →  all NOVA logic, blocks on hud.get_command() for input

Lifecycle:
    hud = get_bridge()
    ok  = hud.try_init_app()        # main thread — creates QApplication
    if ok:
        threading.Thread(target=worker, args=(hud,)).start()
        hud.exec_app()              # main thread blocks here
    else:
        worker(hud)                 # no Qt — fallback inline

Worker input loop:
    while True:
        cmd = hud.get_command()     # blocks until user hits Enter in HUD
        if cmd is None: break
        result = commander.process(cmd)
        hud.nova_spoke(result.speech_text)

Push API (all thread-safe via Qt signals):
    hud.set_status("processing...", "processing")
    hud.nova_spoke("Here is the answer.")
    hud.user_spoke("open chrome")
"""

import sys
import queue
import logging
import threading
from typing import Optional

logger = logging.getLogger(__name__)

_HUD_AVAILABLE = False

try:
    from PyQt6.QtWidgets import QApplication
    from PyQt6.QtCore import Qt
    import hud.nova_hud as _nova_hud
    _HUD_AVAILABLE = True
except ImportError:
    logger.info("PyQt6 not installed — HUD disabled.")
except Exception as e:
    logger.warning(f"HUD import failed: {e}")


class _WindowCreator:
    """
    Lives on the main Qt thread. Worker calls request_create() which sets
    a flag; the main thread polls via a QTimer and creates NOVAHud itself.
    """

    def __init__(self):
        self.hud_instance = None
        self._should_create = False
        self._on_command_cb = None

    def arm(self, on_command_cb) -> None:
        """Called from worker thread — set flag so Qt timer picks it up."""
        self._on_command_cb = on_command_cb
        self._should_create = True

    def poll(self) -> None:
        """Called by a QTimer on the main thread every 100ms."""
        if self._should_create and self.hud_instance is None:
            self._should_create = False
            self._create()

    def _create(self) -> None:
        try:
            if self._on_command_cb:
                _nova_hud.bus.command_entered.connect(self._on_command_cb)
            self.hud_instance = _nova_hud.NOVAHud()
        except Exception as e:
            logger.warning(f"NOVAHud creation failed: {e}")


class HUDBridge:
    def __init__(self):
        self._app        = None
        self._poll_timer = None
        self._creator    = _WindowCreator()
        self._ready      = False
        self._cmd_queue: queue.Queue = queue.Queue()

    # ── Lifecycle ─────────────────────────────────────────────────────────────

    def try_init_app(self) -> bool:
        if not _HUD_AVAILABLE:
            return False
        try:
            from PyQt6.QtCore import Qt as _Qt, QTimer
            QApplication.setHighDpiScaleFactorRoundingPolicy(
                _Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
            )
            self._app = QApplication.instance() or QApplication(sys.argv)
            # Start a repeating timer on the main thread that polls for window creation
            self._poll_timer = QTimer()
            self._poll_timer.timeout.connect(self._creator.poll)
            self._poll_timer.start(100)
            return True
        except Exception as e:
            logger.warning(f"QApplication init failed: {e}")
            return False

    def show_window(self) -> None:
        """Called from the worker thread — arms the main-thread poller."""
        if not _HUD_AVAILABLE or self._app is None:
            return
        self._creator.arm(self._on_command_entered)
        # Wait up to 3s for the main thread to create the window
        import time
        for _ in range(60):
            time.sleep(0.05)
            if self._creator.hud_instance is not None:
                break
        self._ready = True

    def exec_app(self) -> None:
        if self._app is not None:
            self._app.exec()

    # ── Command queue (worker reads from here) ────────────────────────────────

    def _on_command_entered(self, text: str) -> None:
        """Slot connected to HUDInput Enter — runs on Qt thread, posts to queue."""
        self._cmd_queue.put(text)

    def get_command(self, timeout: float = 1.0) -> Optional[str]:
        """
        Block until the user submits a command in the HUD input bar.
        Returns None on timeout (caller should loop).
        Returns the sentinel "" to signal quit.
        """
        try:
            return self._cmd_queue.get(timeout=timeout)
        except queue.Empty:
            return None

    def put_command(self, text: str) -> None:
        """Inject a command programmatically (e.g. from voice pipeline)."""
        self._cmd_queue.put(text)

    # ── Push API ──────────────────────────────────────────────────────────────

    def set_status(self, text: str, dot_mode: str = "idle") -> None:
        if _HUD_AVAILABLE and self._ready:
            try: _nova_hud.set_status(text, dot_mode)
            except Exception: pass

    def nova_spoke(self, text: str) -> None:
        if _HUD_AVAILABLE and self._ready:
            try: _nova_hud.nova_spoke(text)
            except Exception: pass

    def user_spoke(self, text: str) -> None:
        if _HUD_AVAILABLE and self._ready:
            try: _nova_hud.user_spoke(text)
            except Exception: pass

    def expand(self) -> None:
        if _HUD_AVAILABLE and self._ready:
            try: _nova_hud.expand()
            except Exception: pass

    def hide(self) -> None:
        if _HUD_AVAILABLE and self._ready:
            try: _nova_hud.hide_hud()
            except Exception: pass

    def typing_char(self, text: str) -> None:
        if _HUD_AVAILABLE and self._ready:
            try: _nova_hud.bus.typing_update.emit(text)
            except Exception: pass

    @property
    def tts_enabled(self) -> bool:
        """Returns False if the user has muted TTS via the HUD speaker icon."""
        if not _HUD_AVAILABLE or not self._ready:
            return True
        try:
            inst = self._creator.hud_instance
            return inst.tts_enabled if inst else True
        except Exception:
            return True

    @property
    def forced_mode(self) -> str:
        """Returns the user's forced mode: 'auto' | 'convo' | 'search' | 'research'."""
        if not _HUD_AVAILABLE or not self._ready:
            return "auto"
        try:
            inst = self._creator.hud_instance
            return inst.forced_mode if inst else "auto"
        except Exception:
            return "auto"


_bridge: Optional[HUDBridge] = None


def get_bridge() -> HUDBridge:
    global _bridge
    if _bridge is None:
        _bridge = HUDBridge()
    return _bridge
