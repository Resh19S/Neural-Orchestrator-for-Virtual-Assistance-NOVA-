"""
NOVA HUD — Floating pill interface

Two states:
  IDLE   — micro pill (340 × 36px) bottom-right, status dot + one-line text
  ACTIVE — expands horizontally (660 × dynamic px):
             • TabStrip: [chat] [settings]
             • Chat panel: scrollable NOVA messages + input bar
             • Settings panel: Controls tab + Data tab

Expand/collapse behaviour:
  • Mouse hovers pill   → expand immediately, focus input
  • Mouse leaves + input empty + NOVA idle → 5s countdown → collapse
  • NOVA is typing (typewriter running) → hold expanded until done + 5s
  • User is typing (input non-empty) → never collapse mid-sentence

TTS toggle:
  • Speaker icon on right side of pill — click to mute/unmute
  • When muted: typewriter still runs, dot animates, TTS.speak() is skipped

Hotkey Ctrl+Space also toggles expand/collapse.
X button (hover-only) hides overlay — does not kill the process.
"""

import sys
import time
import math
import ctypes
import ctypes.wintypes
import threading
from pathlib import Path
from typing import Optional

from PyQt6.QtWidgets import (
    QApplication, QWidget, QLabel, QLineEdit, QHBoxLayout, QVBoxLayout,
    QScrollArea, QStackedWidget, QSizePolicy, QSlider, QComboBox,
    QPushButton, QFrame,
)
from PyQt6.QtCore import Qt, QTimer, pyqtSignal, QObject, QSize
from PyQt6.QtGui import QColor, QPainter, QPainterPath, QFont, QPen, QKeyEvent

try:
    import keyboard as _keyboard
    _KEYBOARD_AVAILABLE = True
except ImportError:
    _KEYBOARD_AVAILABLE = False

import json as _json
import os as _os

_HUD_PREFS_PATH = _os.path.join(
    _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))),
    "data", "hud_prefs.json"
)

def _load_hud_prefs() -> dict:
    try:
        with open(_HUD_PREFS_PATH) as f:
            return _json.load(f)
    except Exception:
        return {}

def _save_hud_prefs(prefs: dict) -> None:
    try:
        _os.makedirs(_os.path.dirname(_HUD_PREFS_PATH), exist_ok=True)
        with open(_HUD_PREFS_PATH, "w") as f:
            _json.dump(prefs, f)
    except Exception:
        pass

# ── Config write utility ──────────────────────────────────────────────────────

import yaml as _yaml

_CONFIG_PATH = Path(__file__).parent.parent / "config" / "config.yaml"
_config_lock = threading.Lock()


def update_config(key_path: list, value) -> bool:
    """Thread-safe read-modify-write for config.yaml."""
    with _config_lock:
        try:
            if _CONFIG_PATH.exists():
                data = _yaml.safe_load(_CONFIG_PATH.read_text(encoding="utf-8")) or {}
            else:
                data = {}
            node = data
            for k in key_path[:-1]:
                node = node.setdefault(k, {})
            node[key_path[-1]] = value
            _CONFIG_PATH.write_text(
                _yaml.dump(data, default_flow_style=False, allow_unicode=True),
                encoding="utf-8",
            )
            return True
        except Exception:
            return False


def _load_config() -> dict:
    try:
        return _yaml.safe_load(_CONFIG_PATH.read_text(encoding="utf-8")) or {}
    except Exception:
        return {}


# ── Data file paths ───────────────────────────────────────────────────────────

_DATA_DIR        = Path(__file__).parent.parent / "data"
_LOCATIONS_FILE  = _DATA_DIR / "learned_locations.json"
_APPS_FILE       = _DATA_DIR / "learned_apps.json"
_PROTOCOLS_FILE  = _DATA_DIR / "protocols.json"
_URLS_FILE       = _DATA_DIR / "quick_urls.json"


def _load_json(path: Path) -> dict:
    try:
        if path.exists():
            return _json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        pass
    return {}


def _save_json(path: Path, data: dict) -> bool:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(_json.dumps(data, indent=2), encoding="utf-8")
        return True
    except Exception:
        return False


# ── Geometry ──────────────────────────────────────────────────────────────────
PILL_W,   PILL_H   = 340, 36
ACTIVE_W            = 660
CHAT_MIN_H          = 160       # window height with short/no response
CHAT_MAX_H          = 340       # window height cap for very long responses
SETTINGS_H          = 460       # settings tab — enough for all controls
ACTIVE_H            = CHAT_MIN_H  # current default (mutable at runtime via _resize_to)
CORNER_R      = 18
MARGIN_RIGHT  = 20
MARGIN_BOTTOM = 60

# ── Timings ───────────────────────────────────────────────────────────────────
HOTKEY           = "ctrl+space"
LEAVE_DELAY_MS   = 5000
NOVA_HOLD_MS     = 5000

# ── Palette ───────────────────────────────────────────────────────────────────
BG_COLOR     = QColor(10,  14,  18,  220)
BORDER_COLOR = QColor(0,  200, 140,  55)
ACCENT       = QColor(0,  220, 150)
DIM_ACCENT   = QColor(0,  160, 110, 170)
TEXT_WHITE   = QColor(220, 230, 225)
TEXT_DIM     = QColor(120, 140, 135, 180)
DOT_IDLE     = QColor(70,  85,  82)
DOT_ACTIVE   = QColor(0,  220, 150)
DOT_SPEAKING = QColor(0,  180, 255)
SEPARATOR    = QColor(0,  200, 140,  28)
INPUT_BG     = QColor(0,   20,  14,  90)

# ── Fonts ─────────────────────────────────────────────────────────────────────
MONO        = "Cascadia Code"
SIZE_STATUS = 9
SIZE_MSG    = 10
SIZE_INPUT  = 10
TYPEWRITER_MS = 28


# ── DWM blur ──────────────────────────────────────────────────────────────────

def _apply_dwm_blur(hwnd: int) -> None:
    try:
        dwm = ctypes.windll.dwmapi

        class _MARGINS(ctypes.Structure):
            _fields_ = [("left", ctypes.c_int), ("right", ctypes.c_int),
                        ("top",  ctypes.c_int), ("bottom", ctypes.c_int)]

        class _BB(ctypes.Structure):
            _fields_ = [("dwFlags", ctypes.c_uint), ("fEnable", ctypes.c_bool),
                        ("hRgnBlur", ctypes.c_void_p),
                        ("fTransitionOnMaximized", ctypes.c_bool)]

        bb = _BB(dwFlags=0x1, fEnable=True, hRgnBlur=None, fTransitionOnMaximized=False)
        dwm.DwmEnableBlurBehindWindow(hwnd, ctypes.byref(bb))
        dwm.DwmExtendFrameIntoClientArea(hwnd, ctypes.byref(_MARGINS(-1, -1, -1, -1)))
    except Exception:
        pass


# ── Signal bus ────────────────────────────────────────────────────────────────

class HUDBus(QObject):
    status_changed   = pyqtSignal(str, str)
    nova_spoke       = pyqtSignal(str)
    user_spoke       = pyqtSignal(str)
    typing_update    = pyqtSignal(str)
    expand_toggle    = pyqtSignal()
    hide_hud         = pyqtSignal()
    command_entered  = pyqtSignal(str)
    tts_toggled      = pyqtSignal(bool)
    monitor_toggled  = pyqtSignal(bool)
    dnd_toggled      = pyqtSignal(bool)
    show_suggestion  = pyqtSignal(str, str)
    mode_forced      = pyqtSignal(str)   # "convo" | "search" | "research" | "auto"
    backend_changed  = pyqtSignal(str)   # "auto" | "local" | "gemini"


bus = HUDBus()


# ── Pulse dot ─────────────────────────────────────────────────────────────────

class PulseDot(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(10, 10)
        self._color = DOT_IDLE
        self._alpha = 255
        self._dir   = -1
        t = QTimer(self); t.timeout.connect(self._tick); t.start(40)

    def set_mode(self, mode: str) -> None:
        self._color = {"processing": DOT_ACTIVE, "speaking": DOT_SPEAKING}.get(mode, DOT_IDLE)

    def _tick(self) -> None:
        self._alpha = max(90, min(255, self._alpha + self._dir * 6))
        if self._alpha in (90, 255): self._dir *= -1
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        c = QColor(self._color); c.setAlpha(self._alpha)
        p.setBrush(c); p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(1, 1, 8, 8)


# ── Waveform ──────────────────────────────────────────────────────────────────

class WaveformWidget(QWidget):
    _N = 4; _BW = 3; _BG = 2; _MAX = 14; _MIN = 3

    def __init__(self, parent=None):
        super().__init__(parent)
        w = self._N * self._BW + (self._N - 1) * self._BG
        self.setFixedSize(w, self._MAX)
        self._phase = 0.0
        t = QTimer(self); t.timeout.connect(self._tick); t.start(40)

    def _tick(self):
        self._phase += 0.25; self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        for i in range(self._N):
            h = int(self._MIN + (self._MAX - self._MIN) *
                    (0.5 + 0.5 * math.sin(self._phase + i * math.pi / 2)))
            x = i * (self._BW + self._BG); y = (self._MAX - h) // 2
            c = QColor(DOT_SPEAKING); c.setAlpha(200)
            p.setBrush(c); p.drawRoundedRect(x, y, self._BW, h, 1, 1)


# ── Typewriter label ──────────────────────────────────────────────────────────

class TypewriterLabel(QLabel):
    finished     = pyqtSignal()
    size_changed = pyqtSignal()

    def __init__(self, parent=None, color: QColor = TEXT_WHITE, font_size: int = SIZE_MSG):
        super().__init__(parent)
        self._full = ""; self._pos = 0
        f = QFont(MONO, font_size); f.setStyleHint(QFont.StyleHint.Monospace)
        self.setFont(f)
        self.setStyleSheet(
            f"color: rgba({color.red()},{color.green()},{color.blue()},"
            f"{color.alpha()}); background: transparent; border: none;")
        self.setWordWrap(True)
        self.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)
        self._timer = QTimer(self); self._timer.timeout.connect(self._tick)

    def instant(self, text: str) -> None:
        self._timer.stop(); self._full = text; self._pos = len(text); self.setText(text)

    def animate(self, text: str) -> None:
        self._timer.stop(); self._full = text; self._pos = 0
        self.setText(""); self._timer.start(TYPEWRITER_MS)

    def is_animating(self) -> bool:
        return self._timer.isActive()

    def _tick(self) -> None:
        if self._pos < len(self._full):
            self._pos += 1; self.setText(self._full[:self._pos])
            self.size_changed.emit()
        else:
            self._timer.stop(); self.finished.emit()


# ── Scrollable message area ───────────────────────────────────────────────────

class ScrollableMessage(QWidget):
    """
    Fixed-height scrollable message area.
    Emits content_height_changed(int) so NOVAHud can grow/shrink the window
    up to CHAT_MAX_H. The widget itself never changes its own height —
    that is always driven from outside via setFixedHeight().
    """
    finished              = pyqtSignal()
    size_changed          = pyqtSignal()          # kept for API compat
    content_height_changed = pyqtSignal(int)      # natural label height in px

    def __init__(self, parent=None, color: QColor = TEXT_WHITE, font_size: int = SIZE_MSG):
        super().__init__(parent)
        self._label = TypewriterLabel(color=color, font_size=font_size)
        self._label.finished.connect(self.finished)
        self._label.size_changed.connect(self._on_label_size)

        self._scroll = QScrollArea(self)
        self._scroll.setWidget(self._label)
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self._scroll.setStyleSheet(
            "background: transparent; border: none;"
            "QScrollBar:vertical { background: rgba(0,20,14,60); width: 4px; border-radius: 2px; }"
            "QScrollBar::handle:vertical { background: rgba(0,200,140,80); border-radius: 2px; }"
            "QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0px; }"
        )

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(self._scroll)

        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def animate(self, text: str) -> None:
        self._label.animate(text)

    def instant(self, text: str) -> None:
        self._label.instant(text)
        self._emit_content_height()

    def clear(self) -> None:
        self._label.instant("")
        self.content_height_changed.emit(0)

    def is_animating(self) -> bool:
        return self._label.is_animating()

    def _emit_content_height(self) -> None:
        self.content_height_changed.emit(self._label.sizeHint().height())

    def _on_label_size(self) -> None:
        # Scroll to bottom while animating
        sb = self._scroll.verticalScrollBar()
        if sb:
            sb.setValue(sb.maximum())
        self._emit_content_height()
        self.size_changed.emit()


# ── Tab strip ────────────────────────────────────────────────────────────────

class TabStrip(QWidget):
    """Two-tab strip: [chat] [settings]. Active tab has green underline."""
    tab_changed = pyqtSignal(int)   # 0 = chat, 1 = settings

    _LABELS = ["chat", "settings"]

    def __init__(self, parent=None):
        super().__init__(parent)
        self._active = 0
        self.setFixedHeight(24)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._tab_rects: list = []

    def set_active(self, idx: int) -> None:
        if idx != self._active:
            self._active = idx
            self.update()

    def mousePressEvent(self, e) -> None:
        for i, rect in enumerate(self._tab_rects):
            if rect[0] <= e.position().x() < rect[0] + rect[2]:
                if i != self._active:
                    self._active = i
                    self.update()
                    self.tab_changed.emit(i)
                return

    def paintEvent(self, _) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        f = QFont(MONO, 8); f.setStyleHint(QFont.StyleHint.Monospace)
        p.setFont(f)
        fm = p.fontMetrics()

        x = 0
        self._tab_rects = []
        for i, label in enumerate(self._labels()):
            tw = fm.horizontalAdvance(label) + 16
            is_active = (i == self._active)

            if is_active:
                color = ACCENT
            else:
                color = QColor(100, 120, 115, 160)

            p.setPen(QPen(color))
            p.drawText(x + 8, 0, tw - 8, 18, Qt.AlignmentFlag.AlignVCenter, label)

            if is_active:
                p.setPen(QPen(ACCENT, 1.5))
                p.drawLine(x + 4, 22, x + tw - 4, 22)

            self._tab_rects.append((x, 0, tw, 24))
            x += tw + 4

    def _labels(self) -> list:
        return self._LABELS


# ── Text toggle button (mode selector style) ──────────────────────────────────

class _TextToggle(QLabel):
    """Single labelled button in a toggle group. Active = green, inactive = dim."""
    clicked = pyqtSignal()

    def __init__(self, text: str, parent=None):
        super().__init__(text, parent)
        f = QFont(MONO, 8); f.setStyleHint(QFont.StyleHint.Monospace)
        self.setFont(f)
        self.setFixedHeight(20)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setContentsMargins(8, 0, 8, 0)
        self._active = False
        self._refresh()

    def set_active(self, v: bool) -> None:
        self._active = v
        self._refresh()

    def _refresh(self) -> None:
        if self._active:
            self.setStyleSheet(
                f"color: rgba({ACCENT.red()},{ACCENT.green()},{ACCENT.blue()},230);"
                f"background: rgba(0,200,140,22); border: 1px solid rgba(0,200,140,60);"
                f"border-radius: 3px;")
        else:
            self.setStyleSheet(
                "color: rgba(120,140,135,160); background: rgba(255,255,255,6);"
                "border: 1px solid rgba(255,255,255,12); border-radius: 3px;")

    def mousePressEvent(self, e) -> None:
        self.clicked.emit()


class TextToggleGroup(QWidget):
    """Row of _TextToggle buttons — only one active at a time."""
    changed = pyqtSignal(str)   # emits the label of the newly active option

    def __init__(self, options: list[str], initial: str = "", parent=None):
        super().__init__(parent)
        self._buttons: dict[str, _TextToggle] = {}
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(4)
        for opt in options:
            btn = _TextToggle(opt, self)
            btn.set_active(opt == initial)
            btn.clicked.connect(lambda _=None, o=opt: self._select(o))
            self._buttons[opt] = btn
            row.addWidget(btn)
        row.addStretch()

    def _select(self, opt: str) -> None:
        for k, b in self._buttons.items():
            b.set_active(k == opt)
        self.changed.emit(opt)

    def current(self) -> str:
        for k, b in self._buttons.items():
            if b._active:
                return k
        return ""

    def set_current(self, opt: str) -> None:
        for k, b in self._buttons.items():
            b.set_active(k == opt)


# ── Settings panel ────────────────────────────────────────────────────────────

def _section_label(text: str) -> QLabel:
    lbl = QLabel(text)
    f = QFont(MONO, 7); f.setStyleHint(QFont.StyleHint.Monospace)
    lbl.setFont(f)
    lbl.setStyleSheet(
        f"color: rgba({ACCENT.red()},{ACCENT.green()},{ACCENT.blue()},140);"
        "background: transparent; border: none; letter-spacing: 1px;")
    return lbl


def _field_label(text: str) -> QLabel:
    lbl = QLabel(text)
    f = QFont(MONO, 8); f.setStyleHint(QFont.StyleHint.Monospace)
    lbl.setFont(f)
    lbl.setStyleSheet("color: rgba(180,200,195,180); background: transparent; border: none;")
    return lbl


def _sep_line() -> QWidget:
    w = QWidget()
    w.setFixedHeight(1)
    w.setStyleSheet(f"background: rgba({SEPARATOR.red()},{SEPARATOR.green()},{SEPARATOR.blue()},60);")
    return w


class SettingsPanel(QWidget):
    """
    Two inner tabs — Controls (mode, TTS rate, model, wake word…)
                   — Data (learned locations, apps, protocols, URLs)
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self._build()

    def _build(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(4, 4, 4, 4)
        outer.setSpacing(4)

        # Inner tab strip
        self._inner_strip = TabStrip(self)
        self._inner_strip._LABELS = ["controls", "data"]
        outer.addWidget(self._inner_strip)

        self._stack = QStackedWidget(self)
        self._stack.setStyleSheet("background: transparent;")
        self._stack.addWidget(self._build_controls())
        self._stack.addWidget(self._build_data())
        outer.addWidget(self._stack)

        self._inner_strip.tab_changed.connect(self._stack.setCurrentIndex)

    def _build_controls(self) -> QWidget:
        w = QWidget()
        w.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        lay = QVBoxLayout(w)
        lay.setContentsMargins(4, 4, 4, 4)
        lay.setSpacing(8)

        cfg = _load_config()

        # ── Mode ──────────────────────────────────────────────────────────────
        lay.addWidget(_section_label("MODE"))
        prefs = _load_hud_prefs()
        self._mode_toggle = TextToggleGroup(
            ["auto", "convo", "search", "research"],
            initial=prefs.get("forced_mode", "auto"),
        )
        self._mode_toggle.changed.connect(self._on_mode_changed)
        lay.addWidget(self._mode_toggle)
        lay.addWidget(_sep_line())

        # ── TTS Rate ──────────────────────────────────────────────────────────
        lay.addWidget(_section_label("TTS SPEED"))
        rate_row = QHBoxLayout()
        rate_row.setSpacing(8)
        self._rate_slider = QSlider(Qt.Orientation.Horizontal)
        self._rate_slider.setRange(80, 280)
        self._rate_slider.setValue(cfg.get("tts", {}).get("rate", 180))
        self._rate_slider.setFixedHeight(16)
        self._rate_slider.setStyleSheet(self._slider_style())
        self._rate_val = _field_label(str(self._rate_slider.value()))
        self._rate_slider.valueChanged.connect(
            lambda v: (self._rate_val.setText(str(v)), update_config(["tts", "rate"], v))
        )
        rate_row.addWidget(self._rate_slider)
        rate_row.addWidget(self._rate_val)
        lay.addLayout(rate_row)
        lay.addWidget(_sep_line())

        # ── AI Backend ────────────────────────────────────────────────────────
        lay.addWidget(_section_label("AI BACKEND"))
        self._backend_toggle = TextToggleGroup(
            ["auto", "local", "gemini"],
            initial=cfg.get("llm", {}).get("backend", "auto"),
        )
        self._backend_toggle.changed.connect(self._on_backend_changed)
        lay.addWidget(self._backend_toggle)
        lay.addWidget(_sep_line())

        # ── LLM Model (Gemini tier) ───────────────────────────────────────────
        lay.addWidget(_section_label("GEMINI MODEL"))
        self._model_toggle = TextToggleGroup(
            ["flash", "pro"],
            initial="pro" if "pro" in cfg.get("llm", {}).get("model", "flash") else "flash",
        )
        self._model_toggle.changed.connect(self._on_model_changed)
        lay.addWidget(self._model_toggle)
        lay.addWidget(_sep_line())

        # ── Wake word ─────────────────────────────────────────────────────────
        lay.addWidget(_section_label("WAKE WORD"))
        self._wake_toggle = TextToggleGroup(
            ["clap", "keyword"],
            initial=cfg.get("wake_word", {}).get("mode", "clap"),
        )
        self._wake_toggle.changed.connect(
            lambda v: update_config(["wake_word", "mode"], v)
        )
        lay.addWidget(self._wake_toggle)
        lay.addWidget(_sep_line())

        # ── Title (how NOVA addresses you) ────────────────────────────────────
        lay.addWidget(_section_label("ADDRESS ME AS"))
        title_row = QHBoxLayout()
        title_row.setSpacing(6)
        self._title_input = QLineEdit(cfg.get("user_profile", {}).get("title", "Sir"))
        self._title_input.setFixedHeight(20)
        self._title_input.setMaximumWidth(120)
        self._title_input.setFont(QFont(MONO, 8))
        self._title_input.setStyleSheet(
            f"color: rgba({TEXT_WHITE.red()},{TEXT_WHITE.green()},{TEXT_WHITE.blue()},200);"
            f"background: rgba(0,20,14,90); border: 1px solid rgba(0,200,140,40);"
            f"border-radius: 3px; padding: 1px 5px;")
        self._title_input.editingFinished.connect(
            lambda: update_config(["user_profile", "title"], self._title_input.text().strip())
        )
        title_row.addWidget(self._title_input)
        title_row.addStretch()
        lay.addLayout(title_row)

        lay.addStretch()
        return w

    def _build_data(self) -> QWidget:
        outer = QWidget()
        outer.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        lay = QVBoxLayout(outer)
        lay.setContentsMargins(4, 4, 4, 4)
        lay.setSpacing(6)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        scroll.setStyleSheet(
            "background: transparent; border: none;"
            "QScrollBar:vertical { background: rgba(0,20,14,60); width: 4px; border-radius: 2px; }"
            "QScrollBar::handle:vertical { background: rgba(0,200,140,80); border-radius: 2px; }"
            "QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0px; }"
        )

        self._data_container = QWidget()
        self._data_container.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self._data_layout = QVBoxLayout(self._data_container)
        self._data_layout.setContentsMargins(0, 0, 4, 0)
        self._data_layout.setSpacing(6)

        self._populate_data()
        self._data_layout.addStretch()

        scroll.setWidget(self._data_container)
        lay.addWidget(scroll)

        # Refresh button
        refresh_btn = _TextToggle("↻ refresh")
        refresh_btn.setAlignment(Qt.AlignmentFlag.AlignLeft)
        refresh_btn.clicked.connect(self._refresh_data)
        lay.addWidget(refresh_btn)

        return outer

    def _populate_data(self) -> None:
        lay = self._data_layout
        # Clear existing items except stretch
        while lay.count():
            item = lay.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

        locs   = _load_json(_LOCATIONS_FILE)
        apps   = _load_json(_APPS_FILE)
        protos = _load_json(_PROTOCOLS_FILE)
        urls   = _load_json(_URLS_FILE)

        if locs:
            lay.addWidget(_section_label("LEARNED LOCATIONS"))
            for name, path in locs.items():
                lay.addWidget(self._data_row(name, path, _LOCATIONS_FILE, locs))
            lay.addWidget(_sep_line())

        if apps:
            lay.addWidget(_section_label("LEARNED APPS"))
            for name, exe in apps.items():
                lay.addWidget(self._data_row(name, exe, _APPS_FILE, apps))
            lay.addWidget(_sep_line())

        if protos:
            lay.addWidget(_section_label("PROTOCOLS"))
            for name, steps in protos.items():
                count = len(steps) if isinstance(steps, list) else "?"
                lay.addWidget(self._data_row(name, f"{count} step(s)", _PROTOCOLS_FILE, protos))
            lay.addWidget(_sep_line())

        if urls:
            lay.addWidget(_section_label("SAVED URLS"))
            for name, info in urls.items():
                display = info.get("url", str(info)) if isinstance(info, dict) else str(info)
                lay.addWidget(self._data_row(name, display, _URLS_FILE, urls))
            lay.addWidget(_sep_line())

        if not any([locs, apps, protos, urls]):
            lbl = _field_label("No data stored yet.")
            lay.addWidget(lbl)

        lay.addStretch()

    def _data_row(self, name: str, detail: str, json_path: Path, data_ref: dict) -> QWidget:
        row = QWidget()
        row.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        rl = QHBoxLayout(row)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.setSpacing(6)

        name_lbl = _field_label(name)
        name_lbl.setFixedWidth(110)
        detail_lbl = _field_label(detail)
        detail_lbl.setStyleSheet(
            "color: rgba(100,120,115,160); background: transparent; border: none;")
        detail_lbl.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)

        del_btn = _TextToggle("✕")
        del_btn.setFixedWidth(20)
        del_btn.clicked.connect(lambda _=None, n=name, p=json_path: self._delete_entry(n, p))

        rl.addWidget(name_lbl)
        rl.addWidget(detail_lbl, 1)
        rl.addWidget(del_btn)
        return row

    def _delete_entry(self, name: str, json_path: Path) -> None:
        data = _load_json(json_path)
        if name in data:
            del data[name]
            _save_json(json_path, data)
            self._refresh_data()

    def _refresh_data(self) -> None:
        self._populate_data()

    @staticmethod
    def _slider_style() -> str:
        ac = ACCENT
        return (
            "QSlider::groove:horizontal { background: rgba(0,200,140,30); height: 3px; border-radius: 1px; }"
            f"QSlider::handle:horizontal {{ background: rgba({ac.red()},{ac.green()},{ac.blue()},220);"
            f" width: 10px; height: 10px; margin: -4px 0; border-radius: 5px; }}"
            "QSlider::sub-page:horizontal { background: rgba(0,200,140,100); border-radius: 1px; }"
        )

    def _on_mode_changed(self, mode: str) -> None:
        prefs = _load_hud_prefs()
        prefs["forced_mode"] = mode
        _save_hud_prefs(prefs)
        bus.mode_forced.emit(mode)

    def _on_backend_changed(self, backend: str) -> None:
        update_config(["llm", "backend"], backend)
        bus.backend_changed.emit(backend)

    def _on_model_changed(self, choice: str) -> None:
        model_id = "gemini-2.5-pro" if choice == "pro" else "gemini-2.5-flash"
        update_config(["llm", "model"], model_id)

    def refresh_controls(self) -> None:
        """Call when switching to this panel to ensure values are current."""
        cfg = _load_config()
        self._rate_slider.setValue(cfg.get("tts", {}).get("rate", 180))
        wm = cfg.get("wake_word", {}).get("mode", "clap")
        self._wake_toggle.set_current(wm)
        model = cfg.get("llm", {}).get("model", "flash")
        self._model_toggle.set_current("pro" if "pro" in model else "flash")
        backend = cfg.get("llm", {}).get("backend", "auto")
        self._backend_toggle.set_current(backend)
        title = cfg.get("user_profile", {}).get("title", "Sir")
        self._title_input.setText(title)
        prefs = _load_hud_prefs()
        self._mode_toggle.set_current(prefs.get("forced_mode", "auto"))


# ── Base icon button (drawn, no emoji) ───────────────────────────────────────

class _IconButton(QWidget):
    clicked = pyqtSignal()

    def __init__(self, parent=None, tooltip: str = ""):
        super().__init__(parent)
        self.setFixedSize(16, 16)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        if tooltip:
            self.setToolTip(tooltip)
        self._active  = False
        self._hovered = False
        self.setMouseTracking(True)

    def _color_active(self) -> QColor:
        return ACCENT

    def _color_inactive(self) -> QColor:
        return QColor(70, 85, 82, 160)

    def mousePressEvent(self, e) -> None:
        e.accept()
        self.clicked.emit()

    def enterEvent(self, e) -> None:
        self._hovered = True; self.update()

    def leaveEvent(self, e) -> None:
        self._hovered = False; self.update()

    def paintEvent(self, _) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self._hovered:
            p.setBrush(QColor(0, 200, 140, 18))
            p.setPen(Qt.PenStyle.NoPen)
            p.drawEllipse(0, 0, 16, 16)
        color = self._color_active() if self._active else self._color_inactive()
        self._draw(p, color)

    def _draw(self, p: QPainter, color: QColor) -> None:
        raise NotImplementedError


# ── Mute button ───────────────────────────────────────────────────────────────

class MuteButton(_IconButton):
    def __init__(self, parent=None):
        super().__init__(parent, tooltip="Toggle voice (TTS)")
        self._muted = _load_hud_prefs().get("muted", False)
        self._active = not self._muted
        self.clicked.connect(self._toggle)

    def _toggle(self) -> None:
        self._muted = not self._muted
        self._active = not self._muted
        self.update()
        prefs = _load_hud_prefs()
        prefs["muted"] = self._muted
        _save_hud_prefs(prefs)
        bus.tts_toggled.emit(not self._muted)

    def _color_active(self) -> QColor:
        return ACCENT

    def _color_inactive(self) -> QColor:
        return QColor(180, 55, 55, 200)

    def _draw(self, p: QPainter, color: QColor) -> None:
        p.setPen(QPen(color, 1.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.setBrush(Qt.BrushStyle.NoBrush)
        from PyQt6.QtGui import QPolygonF
        from PyQt6.QtCore import QPointF
        body = QPolygonF([QPointF(3,5), QPointF(6,5), QPointF(9,2),
                          QPointF(9,14), QPointF(6,11), QPointF(3,11)])
        p.drawPolygon(body)
        if self._active:
            p.drawArc(10, 4, 4, 8, -30*16, 60*16)
        else:
            p.drawLine(11, 4, 5, 12)

    @property
    def muted(self) -> bool:
        return self._muted


# ── Monitor toggle ────────────────────────────────────────────────────────────

class MonitorToggle(_IconButton):
    def __init__(self, parent=None):
        super().__init__(parent, tooltip="Toggle proactive activity monitor")
        self._on = _load_hud_prefs().get("monitor_on", False)
        self._active = self._on
        self.clicked.connect(self._toggle)

    def _toggle(self) -> None:
        self._on = not self._on
        self._active = self._on
        self.update()
        prefs = _load_hud_prefs()
        prefs["monitor_on"] = self._on
        _save_hud_prefs(prefs)
        bus.monitor_toggled.emit(self._on)

    def _draw(self, p: QPainter, color: QColor) -> None:
        p.setPen(QPen(color, 1.3, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawArc(1, 4, 14, 8, 0, 180*16)
        p.drawArc(1, 4, 14, 8, 180*16, 180*16)
        if self._active:
            p.setBrush(color)
            p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(6, 6, 4, 4)

    @property
    def monitor_on(self) -> bool:
        return self._on


# ── DND toggle ────────────────────────────────────────────────────────────────

class DNDButton(_IconButton):
    def __init__(self, parent=None):
        super().__init__(parent, tooltip="Do Not Disturb — silence proactive suggestions")
        self._dnd = _load_hud_prefs().get("dnd", False)
        self._active = self._dnd
        self.clicked.connect(self._toggle)

    def _toggle(self) -> None:
        self._dnd = not self._dnd
        self._active = self._dnd
        self.update()
        prefs = _load_hud_prefs()
        prefs["dnd"] = self._dnd
        _save_hud_prefs(prefs)
        bus.dnd_toggled.emit(self._dnd)

    def _color_active(self) -> QColor:
        return QColor(80, 160, 255, 220)

    def _draw(self, p: QPainter, color: QColor) -> None:
        p.setPen(QPen(color, 1.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawArc(2, 1, 12, 14, 60*16, 240*16)
        p.drawArc(5, 3, 8, 10, 240*16, -200*16)

    @property
    def dnd(self) -> bool:
        return self._dnd


# ── Suggestion banner ─────────────────────────────────────────────────────────

BANNER_H = 52
BANNER_AUTO_DISMISS_MS = 12000

class SuggestionBanner(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._topic = ""
        self.setFixedSize(PILL_W, BANNER_H)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint |
            Qt.WindowType.WindowStaysOnTopHint |
            Qt.WindowType.Tool
        )

        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 6, 10, 6)
        layout.setSpacing(4)

        self._label = QLabel(self)
        self._label.setWordWrap(True)
        f = QFont(MONO, 8); f.setStyleHint(QFont.StyleHint.Monospace)
        self._label.setFont(f)
        self._label.setStyleSheet(
            f"color: rgba({ACCENT.red()},{ACCENT.green()},{ACCENT.blue()},230);"
            f"background: transparent; border: none;")

        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)
        btn_row.setContentsMargins(0, 0, 0, 0)

        self._yes_btn = QLabel("▶ Research it", self)
        self._yes_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._yes_btn.setFont(QFont(MONO, 8))
        self._yes_btn.setStyleSheet(
            f"color: rgba({ACCENT.red()},{ACCENT.green()},{ACCENT.blue()},220);"
            f"background: transparent; border: none;")
        self._yes_btn.mousePressEvent = self._on_yes

        self._dismiss_btn = QLabel("✕ Dismiss", self)
        self._dismiss_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._dismiss_btn.setFont(QFont(MONO, 8))
        self._dismiss_btn.setStyleSheet(
            "color: rgba(160,80,80,200); background: transparent; border: none;")
        self._dismiss_btn.mousePressEvent = lambda _: self.hide()

        btn_row.addWidget(self._yes_btn)
        btn_row.addStretch()
        btn_row.addWidget(self._dismiss_btn)

        layout.addWidget(self._label)
        layout.addLayout(btn_row)

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.hide)

        self.hide()

    def show_suggestion(self, topic: str, message: str) -> None:
        self._topic = topic
        self._label.setText(message)
        self._position()
        self.show()
        self._timer.start(BANNER_AUTO_DISMISS_MS)
        QTimer.singleShot(10, lambda: _apply_dwm_blur(int(self.winId())))

    def _position(self) -> None:
        try:
            s = QApplication.primaryScreen().availableGeometry()
            self.move(
                s.right() - PILL_W - MARGIN_RIGHT,
                s.bottom() - PILL_H - MARGIN_BOTTOM - BANNER_H - 6,
            )
        except Exception:
            pass

    def _on_yes(self, _) -> None:
        self.hide()
        if self._topic:
            bus.command_entered.emit(f"research {self._topic}")

    def paintEvent(self, _) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        path = QPainterPath()
        path.addRoundedRect(0, 0, self.width(), self.height(), CORNER_R, CORNER_R)
        p.fillPath(path, BG_COLOR)
        p.setPen(QPen(BORDER_COLOR, 1)); p.drawPath(path)


# ── Input bar ─────────────────────────────────────────────────────────────────

class HUDInput(QLineEdit):
    def __init__(self, parent=None):
        super().__init__(parent)
        f = QFont(MONO, SIZE_INPUT); f.setStyleHint(QFont.StyleHint.Monospace)
        self.setFont(f); self.setFrame(False)
        self.setPlaceholderText("type a command...")
        self.setStyleSheet(
            f"color: rgba({TEXT_WHITE.red()},{TEXT_WHITE.green()},{TEXT_WHITE.blue()},210);"
            f"background: rgba({INPUT_BG.red()},{INPUT_BG.green()},{INPUT_BG.blue()},{INPUT_BG.alpha()});"
            f"border: none; border-radius: 4px; padding: 2px 6px;"
            f"selection-background-color: rgba(0,180,120,80);")

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            text = self.text().strip()
            if text:
                bus.command_entered.emit(text)
                self.clear()
        elif event.key() == Qt.Key.Key_Escape:
            bus.expand_toggle.emit()
        else:
            super().keyPressEvent(event)
            bus.typing_update.emit(self.text())


# ── Main HUD widget ───────────────────────────────────────────────────────────

class NOVAHud(QWidget):
    def __init__(self):
        super().__init__()
        self._expanded        = False
        self._messages: list[str] = []
        self._press_pos       = None
        self._drag_pos        = None
        self._did_drag        = False
        self._close_visible   = False
        self._mouse_inside    = False
        self._nova_typing     = False
        self._current_active_h = CHAT_MIN_H
        self._last_content_h  = 0
        self._active_tab      = 0   # 0 = chat, 1 = settings
        self._initializing    = True  # suppress enterEvent auto-expand during startup

        self.tts_enabled = not _load_hud_prefs().get("muted", False)
        self.forced_mode: str = _load_hud_prefs().get("forced_mode", "auto")

        self._leave_timer = QTimer(self)
        self._leave_timer.setSingleShot(True)
        self._leave_timer.timeout.connect(self._maybe_collapse)

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint |
            Qt.WindowType.WindowStaysOnTopHint |
            Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setMouseTracking(True)

        self._build_ui()
        self._connect_signals()
        self._position()
        QTimer.singleShot(50, self._blur)
        self.show()
        self._register_hotkey()
        # Allow enter events after the window has fully settled on screen
        QTimer.singleShot(1500, self._finish_init)

        self._banner = SuggestionBanner()

        self.monitor_on = self._monitor_btn.monitor_on
        self.dnd_on     = self._dnd_btn.dnd

    # ── Build ─────────────────────────────────────────────────────────────────

    def _build_ui(self) -> None:
        self.setFixedSize(PILL_W, PILL_H)

        root = QVBoxLayout(self)
        root.setContentsMargins(12, 0, 10, 0)
        root.setSpacing(0)

        # ── Pill row ──────────────────────────────────────────────────────────
        self._pill_row = QWidget(self)
        self._pill_row.setFixedHeight(PILL_H)
        pl = QHBoxLayout(self._pill_row)
        pl.setContentsMargins(0, 0, 0, 0); pl.setSpacing(6)

        self._dot      = PulseDot(self._pill_row)
        self._waveform = WaveformWidget(self._pill_row)
        self._waveform.setVisible(False)

        self._status = QLabel("listening...", self._pill_row)
        self._status.setFont(QFont(MONO, SIZE_STATUS))
        self._status.setStyleSheet(
            f"color: rgba({TEXT_DIM.red()},{TEXT_DIM.green()},{TEXT_DIM.blue()},180);"
            f"background: transparent; border: none;")

        self._mute_btn    = MuteButton(self._pill_row)
        self._monitor_btn = MonitorToggle(self._pill_row)
        self._dnd_btn     = DNDButton(self._pill_row)

        self._close_btn = QLabel("✕", self._pill_row)
        self._close_btn.setFixedSize(16, 16)
        self._close_btn.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._close_btn.setFont(QFont("Segoe UI", 8))
        self._close_btn.setStyleSheet("color: rgba(220,80,80,0); background: transparent; border: none;")
        self._close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._close_btn.mousePressEvent = lambda _: self.hide()

        pl.addWidget(self._dot)
        pl.addWidget(self._waveform)
        pl.addWidget(self._status, 1)
        pl.addWidget(self._mute_btn)
        pl.addWidget(self._monitor_btn)
        pl.addWidget(self._dnd_btn)
        pl.addWidget(self._close_btn)

        # ── Expansion container (chat + settings, tabbed) ─────────────────────
        self._expansion = QWidget(self)
        self._expansion.setVisible(False)
        self._expansion.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self._expansion.setFixedHeight(ACTIVE_H - PILL_H)
        ex_lay = QVBoxLayout(self._expansion)
        ex_lay.setContentsMargins(2, 2, 2, 4)
        ex_lay.setSpacing(3)

        # Separator line
        sep = QWidget(); sep.setFixedHeight(1)
        sep.setStyleSheet(
            f"background: rgba({SEPARATOR.red()},{SEPARATOR.green()},{SEPARATOR.blue()},80);")
        ex_lay.addWidget(sep)

        # Tab strip
        self._tab_strip = TabStrip(self)
        ex_lay.addWidget(self._tab_strip)

        # Stacked: index 0 = chat, index 1 = settings
        self._tab_stack = QStackedWidget(self)
        self._tab_stack.setStyleSheet("background: transparent;")
        ex_lay.addWidget(self._tab_stack, 1)

        # ── Chat panel ────────────────────────────────────────────────────────
        self._chat_panel = QWidget()
        self._chat_panel.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        cp_lay = QVBoxLayout(self._chat_panel)
        cp_lay.setContentsMargins(4, 4, 4, 4)
        cp_lay.setSpacing(6)

        # Previous response — single elided line, never wraps
        self._msg_old = QLabel()
        self._msg_old.setFixedHeight(18)
        self._msg_old.setFont(QFont(MONO, SIZE_MSG))
        self._msg_old.setStyleSheet(
            f"color: rgba({DIM_ACCENT.red()},{DIM_ACCENT.green()},{DIM_ACCENT.blue()},"
            f"{DIM_ACCENT.alpha()}); background: transparent; border: none;")
        self._msg_old.setWordWrap(False)
        self._msg_old.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)
        self._msg_old.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._msg_old.setVisible(False)

        # Current response — height is driven by NOVAHud._on_content_height
        self._msg_new = ScrollableMessage(color=ACCENT, font_size=SIZE_MSG)
        self._msg_new.setFixedHeight(80)   # initial; grows dynamically
        self._msg_new.finished.connect(self._on_typewriter_done)
        self._msg_new.content_height_changed.connect(self._on_content_height)

        # Input row — pinned to bottom
        inp_sep = QWidget()
        inp_sep.setFixedHeight(1)
        inp_sep.setStyleSheet(
            f"background: rgba({SEPARATOR.red()},{SEPARATOR.green()},{SEPARATOR.blue()},50);")

        inp_row = QHBoxLayout()
        inp_row.setSpacing(5)
        inp_row.setContentsMargins(0, 0, 0, 0)

        self._inp_prefix = QLabel(">")
        self._inp_prefix.setFixedSize(12, 20)
        self._inp_prefix.setFont(QFont(MONO, SIZE_INPUT))
        self._inp_prefix.setStyleSheet(
            f"color: rgba({ACCENT.red()},{ACCENT.green()},{ACCENT.blue()},200);"
            f"background: transparent; border: none;")

        self._input = HUDInput()

        inp_row.addWidget(self._inp_prefix)
        inp_row.addWidget(self._input, 1)

        cp_lay.addWidget(self._msg_old)
        cp_lay.addWidget(self._msg_new, 1)
        cp_lay.addWidget(inp_sep)
        cp_lay.addLayout(inp_row)

        # ── Settings panel ────────────────────────────────────────────────────
        self._settings_panel = SettingsPanel()

        self._tab_stack.addWidget(self._chat_panel)
        self._tab_stack.addWidget(self._settings_panel)

        root.addWidget(self._pill_row)
        root.addWidget(self._expansion)

    def _connect_signals(self) -> None:
        bus.status_changed.connect(self._on_status)
        bus.nova_spoke.connect(self._on_nova_spoke)
        bus.user_spoke.connect(self._on_user_spoke)
        bus.typing_update.connect(self._on_typing_update)
        bus.expand_toggle.connect(self.toggle_expand)
        bus.hide_hud.connect(self.hide)
        bus.tts_toggled.connect(self._on_tts_toggled)
        bus.monitor_toggled.connect(self._on_monitor_toggled)
        bus.dnd_toggled.connect(self._on_dnd_toggled)
        bus.show_suggestion.connect(self._on_show_suggestion)
        bus.mode_forced.connect(self._on_mode_forced)
        self._tab_strip.tab_changed.connect(self._on_tab_changed)

    def _position(self) -> None:
        try:
            s = QApplication.primaryScreen().availableGeometry()
            self.move(s.right() - PILL_W - MARGIN_RIGHT,
                      s.bottom() - PILL_H - MARGIN_BOTTOM)
        except Exception:
            self.move(1600, 900)

    def _blur(self) -> None:
        _apply_dwm_blur(int(self.winId()))

    def _register_hotkey(self) -> None:
        if not _KEYBOARD_AVAILABLE:
            return
        try:
            def _listen():
                _keyboard.add_hotkey(HOTKEY, lambda: bus.expand_toggle.emit())
                _keyboard.wait()
            threading.Thread(target=_listen, daemon=True, name="nova-hotkey").start()
        except Exception:
            pass

    # ── Tab switching ─────────────────────────────────────────────────────────

    def _on_tab_changed(self, idx: int) -> None:
        self._active_tab = idx
        self._tab_stack.setCurrentIndex(idx)
        self._tab_strip.set_active(idx)
        if idx == 1:
            self._settings_panel.refresh_controls()
            self._resize_to(SETTINGS_H)
        else:
            self._resize_to(ACTIVE_H)

    def _resize_to(self, h: int) -> None:
        if self._current_active_h == h:
            return
        self._current_active_h = h
        self._expansion.setFixedHeight(h - PILL_H)
        if not self._expanded:
            return
        s = QApplication.primaryScreen().availableGeometry()
        self.setMinimumSize(0, 0)
        self.setMaximumSize(16777215, 16777215)
        self.resize(ACTIVE_W, h)
        self.move(s.right() - ACTIVE_W - MARGIN_RIGHT,
                  s.bottom() - h - MARGIN_BOTTOM)
        QTimer.singleShot(10, self._blur)

    # ── Expand / collapse ─────────────────────────────────────────────────────

    def toggle_expand(self) -> None:
        self._collapse() if self._expanded else self._expand()

    def _expand(self) -> None:
        if self._expanded or self._initializing:
            return
        self._expanded = True
        # Restore correct height before making visible
        if self._active_tab == 0 and self._last_content_h > 0:
            self._on_content_height(self._last_content_h)
        self._expansion.setVisible(True)
        self.setMinimumSize(0, 0)
        self.setMaximumSize(16777215, 16777215)
        s = QApplication.primaryScreen().availableGeometry()
        self.move(s.right() - ACTIVE_W - MARGIN_RIGHT,
                  s.bottom() - self._current_active_h - MARGIN_BOTTOM)
        self.setFixedSize(ACTIVE_W, self._current_active_h)
        QTimer.singleShot(10, self._blur)
        if self._active_tab == 0:
            QTimer.singleShot(50, self._input.setFocus)
        self._leave_timer.stop()

    def _collapse(self) -> None:
        if not self._expanded:
            return
        self._expanded = False
        self._expansion.setVisible(False)
        self.setMinimumSize(0, 0)
        self.setMaximumSize(16777215, 16777215)
        s = QApplication.primaryScreen().availableGeometry()
        self.move(s.right() - PILL_W - MARGIN_RIGHT,
                  s.bottom() - PILL_H - MARGIN_BOTTOM)
        self.setFixedSize(PILL_W, PILL_H)
        self._current_active_h = CHAT_MIN_H
        self._expansion.setFixedHeight(CHAT_MIN_H - PILL_H)
        self._msg_new.setFixedHeight(80)
        QTimer.singleShot(10, self._blur)
        self._leave_timer.stop()

    def _maybe_collapse(self) -> None:
        if self._mouse_inside:
            return
        if self._active_tab == 1:
            return   # never auto-collapse while settings is open
        if self._input.text().strip():
            return
        if self._nova_typing:
            return
        self._collapse()

    # ── Dynamic chat height ───────────────────────────────────────────────────

    # Fixed chrome that is always present in the chat window:
    #   pill row (36) + expansion margins (2+4=6) + sep (1) + spacing (3)
    #   + tab strip (24) + spacing (3) + chat panel margins (4+4=8)
    #   + msg_old (20, when visible, else 0) + inp_sep (1) + spacing (6)
    #   + input row (~24) + spacing (6)
    _CHAT_CHROME_H = 36 + 6 + 1 + 3 + 24 + 3 + 8 + 1 + 6 + 24 + 6   # ≈ 118

    def _on_content_height(self, content_h: int) -> None:
        """Grow/shrink window to fit response text, clamped to CHAT_MIN/MAX_H."""
        if content_h > 0:
            self._last_content_h = content_h
        if self._active_tab != 0:
            return
        old_visible = self._msg_old.isVisible()
        old_h = 18 if old_visible else 0
        old_spacing = 6 if old_visible else 0
        needed = self._CHAT_CHROME_H + old_h + old_spacing + max(content_h, 20)
        target = max(CHAT_MIN_H, min(needed, CHAT_MAX_H))
        msg_h = max(20, target - self._CHAT_CHROME_H - old_h - old_spacing)
        self._msg_new.setFixedHeight(msg_h)
        self._resize_to(target)

    # ── Slots ─────────────────────────────────────────────────────────────────

    def _on_status(self, text: str, mode: str) -> None:
        self._status.setText(text)
        speaking = mode == "speaking"
        self._dot.setVisible(not speaking)
        self._waveform.setVisible(speaking)
        if not speaking:
            self._dot.set_mode(mode)

    def _on_nova_spoke(self, text: str) -> None:
        self._messages.append(text)
        if len(self._messages) > 2:
            self._messages.pop(0)
        if len(self._messages) == 2:
            # Elide to single line so it never wraps or scrolls
            fm = self._msg_old.fontMetrics()
            elided = fm.elidedText(self._messages[0], Qt.TextElideMode.ElideRight,
                                   self._msg_old.width() or 600)
            self._msg_old.setText(elided)
            self._msg_old.setVisible(True)
        else:
            self._msg_old.setText("")
            self._msg_old.setVisible(False)
        self._nova_typing = True
        self._msg_new.animate(text)
        self._status.setText("")   # clear status immediately when response arrives
        self._leave_timer.stop()
        if self._expanded and self._active_tab == 0:
            QTimer.singleShot(60, self._input.setFocus)

    def _on_typewriter_done(self) -> None:
        self._nova_typing = False
        if not self._mouse_inside:
            self._leave_timer.start(NOVA_HOLD_MS)

    def _on_user_spoke(self, text: str) -> None:
        self._msg_old.setText("")
        self._msg_old.setVisible(False)
        self._msg_new.clear()
        self._msg_new.setFixedHeight(80)
        self._last_content_h = 0
        self._resize_to(CHAT_MIN_H)
        self._on_status("processing...", "processing")
        self._leave_timer.stop()

    def _on_typing_update(self, _text: str) -> None:
        self._leave_timer.stop()

    def _on_tts_toggled(self, enabled: bool) -> None:
        self.tts_enabled = enabled

    def _on_monitor_toggled(self, on: bool) -> None:
        self.monitor_on = on

    def _on_dnd_toggled(self, on: bool) -> None:
        self.dnd_on = on

    def _on_show_suggestion(self, topic: str, message: str) -> None:
        self._banner.show_suggestion(topic, message)

    def _on_mode_forced(self, mode: str) -> None:
        self.forced_mode = mode

    def _finish_init(self) -> None:
        self._initializing = False

    # ── Mouse ─────────────────────────────────────────────────────────────────

    def enterEvent(self, _) -> None:
        if self._initializing:
            return
        self._mouse_inside = True
        self._leave_timer.stop()
        if not self._expanded:
            self._expand()

    def leaveEvent(self, _) -> None:
        self._mouse_inside = False
        self._close_visible_off()
        if self._expanded and not self._input.text().strip() and not self._nova_typing:
            self._leave_timer.start(LEAVE_DELAY_MS)

    def mousePressEvent(self, e) -> None:
        if e.button() == Qt.MouseButton.LeftButton:
            self._press_pos = e.globalPosition().toPoint()
            self._drag_pos  = e.globalPosition().toPoint() - self.pos()
            self._did_drag  = False

    def mouseReleaseEvent(self, e) -> None:
        if e.button() == Qt.MouseButton.LeftButton:
            self._did_drag = False

    def mouseMoveEvent(self, e) -> None:
        if e.buttons() == Qt.MouseButton.LeftButton and self._drag_pos:
            if (e.globalPosition().toPoint() - self._press_pos).manhattanLength() > 5:
                self._did_drag = True
                self.move(e.globalPosition().toPoint() - self._drag_pos)
        in_zone = self._expanded and e.position().x() > self.width() - 40
        if in_zone != self._close_visible:
            self._close_visible = in_zone
            alpha = 180 if in_zone else 0
            self._close_btn.setStyleSheet(
                f"color: rgba(220,80,80,{alpha}); background: transparent; border: none;")

    def _close_visible_off(self) -> None:
        if self._close_visible:
            self._close_visible = False
            self._close_btn.setStyleSheet(
                "color: rgba(220,80,80,0); background: transparent; border: none;")

    # ── Paint ─────────────────────────────────────────────────────────────────

    def paintEvent(self, _) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        path = QPainterPath()
        path.addRoundedRect(0, 0, self.width(), self.height(), CORNER_R, CORNER_R)
        p.fillPath(path, BG_COLOR)
        p.setPen(QPen(BORDER_COLOR, 1)); p.drawPath(path)
        p.setPen(QPen(QColor(0, 220, 150, 35), 1))
        p.drawLine(CORNER_R, 0, self.width() - CORNER_R, 0)


# ── Public push API (thread-safe) ─────────────────────────────────────────────

def set_status(text: str, dot_mode: str = "idle") -> None:
    bus.status_changed.emit(text, dot_mode)

def nova_spoke(text: str) -> None:
    bus.nova_spoke.emit(text)

def user_spoke(text: str) -> None:
    bus.user_spoke.emit(text)

def expand() -> None:
    bus.expand_toggle.emit()

def hide_hud() -> None:
    bus.hide_hud.emit()

def show_suggestion(topic: str, message: str) -> None:
    bus.show_suggestion.emit(topic, message)


# ── Standalone demo ───────────────────────────────────────────────────────────

if __name__ == "__main__":
    app = QApplication(sys.argv)
    hud = NOVAHud()

    def _demo():
        time.sleep(1.0)
        user_spoke("open chrome and play lo-fi music")
        time.sleep(1.2)
        nova_spoke("Opening Chrome and searching for lo-fi music on YouTube.")
        time.sleep(3.5)
        user_spoke("what is 44 plus 98 divided by 50")
        time.sleep(1.0)
        nova_spoke("The result of (44 + 98) / 50 is 2.84, Sir.")

    threading.Thread(target=_demo, daemon=True).start()
    sys.exit(app.exec())
