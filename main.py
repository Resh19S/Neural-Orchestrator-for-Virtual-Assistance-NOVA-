"""
NOVA - Voice-Activated Desktop Automation Assistant
Main orchestrator: runs the full voice pipeline in a terminal.

Pipeline:
  [listening] → wake word "nova" detected
  → NOVA ACTIVE banner
  → record speech → Whisper transcription (printed)
  → commander processes → action executed (printed)
  → TTS speaks only if a verbal response is needed
  → [back to listening]
"""

import sys
import os
import logging
import argparse
import ctypes
import ctypes.wintypes

# Add project root to path so all imports work
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from colorama import init as colorama_init, Fore, Back, Style

colorama_init(autoreset=True)

from config.settings import load_config, setup_logging, NOVAConfig
from system_control.apps import register_custom_apps
import core.app_memory as app_memory
from core.context_manager import ContextManager
from core.tts import TTSEngine
from core.llm_manager import LLMManager
from core.commander import Commander, CommandResult
from core.wake_word import WakeWordDetector
from core.speech_recognition import SpeechRecognizer
from hud.hud_bridge import get_bridge as _get_hud

logger = logging.getLogger(__name__)


def _hide_console() -> None:
    """Hide the Windows console window entirely (HUD is the only interface)."""
    try:
        hwnd = ctypes.windll.kernel32.GetConsoleWindow()
        if hwnd:
            ctypes.windll.user32.ShowWindow(hwnd, 0)  # SW_HIDE
    except Exception:
        pass


def _position_window() -> None:
    """
    Move and resize the console window to the right-center of the screen.
    Width: ~480px, Height: ~700px, anchored just above the taskbar on the right.
    """
    try:
        user32 = ctypes.windll.user32
        hwnd = user32.GetConsoleWindow()
        if not hwnd:
            return

        # Get full screen dimensions (accounts for DPI scaling)
        screen_w = user32.GetSystemMetrics(0)
        screen_h = user32.GetSystemMetrics(1)

        win_w = 500
        win_h = 720
        margin = 16          # gap from screen edge
        taskbar = 48         # approximate taskbar height

        x = screen_w - win_w - margin
        y = (screen_h - taskbar - win_h) // 2  # vertically centered above taskbar

        # SWP_NOZORDER = 0x0004 — don't change Z-order
        user32.SetWindowPos(hwnd, 0, x, y, win_w, win_h, 0x0004)

        # Also set console buffer columns to fit the narrower window
        kernel32 = ctypes.windll.kernel32
        COORD = ctypes.wintypes.COORD
        size = COORD(80, 3000)
        handle = kernel32.GetStdHandle(-10 - 1)  # STD_OUTPUT_HANDLE
        kernel32.SetConsoleScreenBufferSize(handle, size)
    except Exception:
        pass  # non-critical — window just won't be repositioned


# ── Layout constants ──────────────────────────────────────────────────────────

W = 50  # inner content width (between border chars)


# ── Terminal display helpers ──────────────────────────────────────────────────

def print_banner() -> None:
    print()
    lines = [
        r" ███╗   ██╗ ██████╗ ██╗   ██╗ █████╗ ",
        r" ████╗  ██║██╔═══██╗██║   ██║██╔══██╗",
        r" ██╔██╗ ██║██║   ██║██║   ██║███████║",
        r" ██║╚██╗██║██║   ██║╚██╗ ██╔╝██╔══██║",
        r" ██║ ╚████║╚██████╔╝ ╚████╔╝ ██║  ██║",
        r" ╚═╝  ╚═══╝ ╚═════╝   ╚═══╝  ╚═╝  ╚═╝",
    ]
    for line in lines:
        print(Fore.CYAN + Style.BRIGHT + line)
    print(Fore.WHITE + Style.DIM + "  Voice Automation System  //  v9.0")
    print()


def print_module_status(name: str, ok: bool, note: str = "") -> None:
    label = note if note else ("ready" if ok else "FAIL")
    color = Fore.GREEN if ok else Fore.RED
    dots_len = W - len(name) - len(label) - 2
    dots = Fore.WHITE + Style.DIM + ("." * max(dots_len, 3))
    print(f"  {Fore.WHITE + Style.DIM}{name} {dots} {color + Style.BRIGHT}{label}")


def print_online(mode: str) -> None:
    activation = "double-clap to activate" if mode == "clap" else "say 'nova' to activate"
    print()
    print(Fore.GREEN + Style.BRIGHT + "  NOVA online  " + Fore.WHITE + Style.DIM + f"//  {activation}")
    print()


def print_active_banner() -> None:
    print()
    print(Fore.GREEN + Style.BRIGHT + "  [ NOVA ACTIVE ]")
    print()


def print_listening(mode: str = "clap") -> None:
    if mode == "clap":
        print(Fore.BLUE + Style.DIM + "  standby  //  waiting for double-clap...")
    else:
        print(Fore.BLUE + Style.DIM + "  standby  //  listening for 'nova'...")


def print_transcript(text: str) -> None:
    print(Fore.LIGHTCYAN_EX + Style.BRIGHT + f"  > \"{text}\"")
    print()


def print_action(result: CommandResult) -> None:
    if result.success:
        print(Fore.GREEN + f"  [ ok ]  " + Fore.WHITE + Style.NORMAL + result.message)
    else:
        print(Fore.RED + Style.BRIGHT + f"  [ err ]  " + result.message)


def print_done() -> None:
    print(Fore.GREEN + Style.DIM + "  done")


def print_nova_response(text: str) -> None:
    print()
    print(Fore.CYAN + Style.BRIGHT + f"  [NOVA]  " + Fore.WHITE + Style.NORMAL + text)


def print_error(msg: str) -> None:
    print(Fore.RED + Style.BRIGHT + f"  [err]  {msg}")


def print_info(msg: str) -> None:
    print(Fore.WHITE + Style.DIM + f"  {msg}")


def print_divider() -> None:
    print(Fore.WHITE + Style.DIM + "  " + "-" * (W + 2))


def print_session_listening() -> None:
    print(Fore.CYAN + Style.DIM + "  listening...")


def _make_greeting(commander, config) -> str:
    """Return the startup greeting string without speaking it."""
    import datetime
    hour = datetime.datetime.now().hour
    if hour < 5 or hour >= 21:
        time_tag = "up late"
    elif hour < 12:
        time_tag = "good morning"
    elif hour < 17:
        time_tag = "good afternoon"
    else:
        time_tag = "good evening"
    title = config.user_profile.title or "sir"
    suggestions = commander.tracker.get_startup_suggestion()
    if suggestions:
        from core.behavior_tracker import format_suggestion_prompt
        commander._pending_suggestions = suggestions
        apps_str = format_suggestion_prompt(suggestions)
        return f"Hey {title}. Want me to set up your usual workspace? That's {apps_str}."
    elif time_tag == "up late":
        return f"You're up late, {title}."
    else:
        return f"{time_tag.capitalize()}, {title}."


def _wake_greeting(tts, commander, config) -> None:
    """
    Speak a time-aware greeting on wake activation.
    If a startup suggestion exists, it's offered here; otherwise a brief greeting.
    """
    import datetime
    hour = datetime.datetime.now().hour

    if hour < 5:
        time_tag = "up late"
    elif hour < 12:
        time_tag = "good morning"
    elif hour < 17:
        time_tag = "good afternoon"
    elif hour < 21:
        time_tag = "good evening"
    else:
        time_tag = "up late"

    title = config.user_profile.title or "sir"

    # Check for startup suggestion first
    suggestions = commander.tracker.get_startup_suggestion()
    if suggestions:
        from core.behavior_tracker import format_suggestion_prompt
        commander._pending_suggestions = suggestions
        apps_str = format_suggestion_prompt(suggestions)
        greeting = f"Hey {title}. Want me to set up your usual workspace? That's {apps_str}."
    elif time_tag == "up late":
        greeting = f"You're up late, {title}."
    else:
        greeting = f"{time_tag.capitalize()}, {title}."

    print_nova_response(greeting)
    tts.speak(greeting)


def print_text_mode_header() -> None:
    print()
    print(Fore.CYAN + Style.BRIGHT + "  NOVA  " + Fore.WHITE + Style.DIM + "//  text mode  //  type commands  //  quit to exit")
    print()


# ── Confirmation callback (used by Commander for destructive actions) ─────────

def make_confirm_callback(recognizer: SpeechRecognizer, tts: TTSEngine):
    """
    Returns a confirmation function that speaks the prompt, listens for
    yes/no, and returns True only if the user says yes.
    """
    def confirm(prompt: str) -> bool:
        question = f"{prompt} Say yes to confirm."
        print_nova_response(question)
        tts.speak(question)

        print_info("Listening for yes or no...")
        response = recognizer.listen(max_duration=5)

        if not response:
            print_info("No response heard — cancelling.")
            return False

        response_lower = response.lower().strip()
        print_transcript(response)

        confirmed = any(
            word in response_lower
            for word in ["yes", "yeah", "yep", "confirm", "do it", "sure"]
        )
        if confirmed:
            print_info("Confirmed.")
        else:
            print_info("Cancelled.")
        return confirmed

    return confirm


# ── Module initialization ────────────────────────────────────────────────────

def init_modules(config: NOVAConfig, hud=None):
    """
    Initialize all NOVA modules in the correct order.
    COM/audio ordering: TTS before audio streams.

    Returns:
        Tuple of (context, tts, llm, commander, wake_detector, recognizer, hud)

    Raises:
        SystemExit on critical failures.
    """
    print(Fore.WHITE + Style.DIM + "  Initializing subsystems...\n")

    # 1. Context manager (pure data, no hardware)
    context = ContextManager(config.context.max_history)
    print_module_status("Context manager", ok=True)

    # 2. TTS engine (initializes Windows COM — must be before audio streams)
    try:
        tts = TTSEngine(config.tts)
        print_module_status("Text-to-speech", ok=True)
    except Exception as e:
        print_error(f"TTS init failed: {e}")
        tts = _SilentTTS()
        print_module_status("Text-to-speech", ok=False, note="SILENT")

    # 3. LLM manager (network only)
    try:
        llm = LLMManager(config.llm, user_profile=config.user_profile)
        print_module_status("Gemini LLM", ok=True)
    except EnvironmentError as e:
        print_error(str(e))
        sys.exit(1)
    except Exception as e:
        print_error(f"LLM init failed: {e}")
        sys.exit(1)

    # 4. Wake detector (clap or keyword mode)
    try:
        wake_detector = WakeWordDetector(
            mode=config.wake_word.mode,
            wake_word=config.wake_word.keyword,
            model_path=config.wake_word.model_path,
            clap_threshold=config.wake_word.clap_threshold,
            min_clap_gap=config.wake_word.min_clap_gap,
            max_clap_gap=config.wake_word.max_clap_gap,
        )
        print_module_status("Wake detector", ok=True)
    except FileNotFoundError as e:
        print_error(str(e))
        sys.exit(1)

    # 5. Speech recognizer (loads Whisper model)
    try:
        recognizer = SpeechRecognizer(
            model_size=config.speech.model_size,
            language=config.speech.language,
            device=config.speech.device,
            silence_threshold=config.speech.silence_threshold,
            silence_duration=config.speech.silence_duration,
            initial_prompt=config.speech.initial_prompt,
        )
        print_module_status("Speech recognizer", ok=True)
    except Exception as e:
        print_error(f"Speech recognizer init failed: {e}")
        sys.exit(1)

    # 6. Commander (depends on LLM + context)
    confirm_cb = make_confirm_callback(recognizer, tts)
    commander = Commander(llm, context, confirm_callback=confirm_cb)
    print_module_status("Commander", ok=True)

    # 7. HUD — signal the main thread to show the window now that NOVA is ready
    if hud is None:
        hud = _get_hud()
    hud.show_window()
    hud_ok = getattr(hud, '_ready', False)
    print_module_status("HUD overlay", ok=hud_ok, note="ready" if hud_ok else "disabled")
    commander._hud = hud   # wire hud after it's ready so forced_mode routing works

    return context, tts, llm, commander, wake_detector, recognizer, hud


class _SilentTTS:
    """Stub TTS that prints instead of speaking, used when pyttsx3 fails."""

    def speak(self, text: str) -> None:
        print(Fore.MAGENTA + Style.BRIGHT + f"  NOVA  " + Fore.WHITE + f"[silent]  {text}")

    def cleanup(self) -> None:
        pass


# ── Per-command processing helper ────────────────────────────────────────────

def _handle_command(
    transcript: str,
    commander: "Commander",
    context: "ContextManager",
    tts,
    echo_transcript: bool = True,
    silent: bool = False,
    hud=None,
) -> "CommandResult":
    """
    Process one transcript: print, dispatch, optional TTS, log to context.

    Args:
        echo_transcript: If False, skip printing the transcript (text mode).
        silent: If True, suppress TTS entirely (text mode).
        hud: HUDBridge instance for overlay updates (optional).
    """
    if echo_transcript:
        print_transcript(transcript)

    if hud:
        hud.user_spoke(transcript)

    result = commander.process(transcript)

    if result.needs_speech and result.speech_text:
        print_nova_response(result.speech_text)
        if hud:
            hud.nova_spoke(result.speech_text)
        tts_on = hud.tts_enabled if hud else True
        if not silent and tts_on:
            if hud:
                hud.set_status("speaking...", "speaking")
            tts.speak(result.speech_text[:300])
            if hud:
                hud.set_status("listening...", "idle")
    else:
        print_action(result)
        if hud:
            hud.set_status("done", "idle")

    print_done()
    if result.needs_speech and result.speech_text:
        context.add_command(transcript, "ANSWER", result.speech_text)
    else:
        context.add_command(
            transcript,
            "success" if result.success else "failed",
            result.message,
        )
    return result


# ── Main loop ─────────────────────────────────────────────────────────────────

def make_text_confirm_callback():
    """Confirmation callback for text mode — uses typed input instead of speech."""
    def confirm(prompt: str) -> bool:
        print_nova_response(f"{prompt} Type yes to confirm.")
        try:
            answer = input(Fore.CYAN + Style.BRIGHT + "  > " + Fore.WHITE + Style.RESET_ALL).strip().lower()
        except EOFError:
            return False
        confirmed = any(w in answer for w in ["yes", "yeah", "yep", "confirm", "do it", "sure"])
        print_info("Confirmed." if confirmed else "Cancelled.")
        return confirmed
    return confirm


def make_hud_confirm_callback(hud, tts):
    """Confirmation callback for HUD mode — pushes question to HUD, reads from queue."""
    def confirm(prompt: str) -> bool:
        question = f"{prompt} Say yes or no."
        hud.nova_spoke(question)
        tts.speak(question)
        # Wait up to 15s for the user to respond via the HUD input bar
        import time
        deadline = time.time() + 15
        while time.time() < deadline:
            answer = hud.get_command(timeout=1.0)
            if answer is not None:
                answer = answer.strip().lower()
                return any(w in answer for w in ["yes", "yeah", "yep", "confirm", "sure"])
        return False
    return confirm


def _run_hud_mode(commander, context, tts, hud) -> None:
    """
    HUD input mode: the user types in the floating pill's input bar.
    No terminal input required. Runs entirely from the command queue
    populated by the Qt Enter-key signal.
    """
    commander.confirm_callback = make_hud_confirm_callback(hud, tts)
    hud.set_status("listening...", "idle")
    hud.expand()

    while True:
        # Block until the user submits something in the HUD (1s poll)
        cmd = hud.get_command(timeout=1.0)
        if cmd is None:
            continue  # timeout — keep waiting

        cmd = cmd.strip()
        if not cmd:
            continue
        if cmd.lower() in ("quit", "exit"):
            break

        result = _handle_command(
            cmd, commander, context, tts,
            echo_transcript=False, silent=False, hud=hud,
        )
        if result.end_session:
            break


def _nova_worker(args, hud) -> None:
    """
    All NOVA logic runs here — in a background thread so that the main
    thread can own the Qt event loop (QApplication requirement).
    """
    _position_window()
    print_banner()

    try:
        config = load_config()
    except FileNotFoundError as e:
        print_error(str(e))
        return
    except ValueError as e:
        print_error(f"Config error: {e}")
        return

    setup_logging(config.logging)

    merged = {**app_memory.all_learned(), **config.custom_apps}
    if merged:
        register_custom_apps(merged)

    context, tts, llm, commander, wake_detector, recognizer, _hud = init_modules(config, hud=hud)

    # Start proactive activity monitor (off by default — HUD eye-toggle enables it)
    from core.activity_monitor import ActivityMonitor
    from hud import nova_hud as _hud_mod, nova_hud as _hud_prefs_mod
    activity_monitor = ActivityMonitor(llm)
    # Read initial state directly from hud_prefs.json — authoritative source.
    # Avoids race condition where NOVAHud instance may not be fully init'd yet.
    try:
        _prefs = _hud_prefs_mod._load_hud_prefs()
        activity_monitor.enabled = _prefs.get("monitor_on", False)
        activity_monitor.dnd     = _prefs.get("dnd", False)
    except Exception:
        activity_monitor.enabled = False
        activity_monitor.dnd     = False

    def _on_monitor_toggled(on: bool) -> None:
        activity_monitor.enabled = on
    def _on_dnd_toggled(on: bool) -> None:
        activity_monitor.dnd = on
    def _on_suggestion(topic: str, message: str) -> None:
        _hud_mod.show_suggestion(topic, message)

    def _on_backend_changed(backend: str) -> None:
        llm.set_backend(backend)
    _hud_mod.bus.backend_changed.connect(_on_backend_changed)
    _hud_mod.bus.monitor_toggled.connect(_on_monitor_toggled)
    _hud_mod.bus.dnd_toggled.connect(_on_dnd_toggled)
    activity_monitor.wire_callback(_on_suggestion)
    activity_monitor.start()

    if args.text:
        _hide_console()
        # Push the startup greeting to the HUD
        greeting = _make_greeting(commander, config)
        if greeting:
            hud.nova_spoke(greeting)
            if hud.tts_enabled:
                tts.speak(greeting)
        try:
            _run_hud_mode(commander, context, tts, hud)
        except KeyboardInterrupt:
            pass
        finally:
            _cleanup(wake_detector, recognizer, tts, commander, activity_monitor)
        # Stop the Qt event loop so the process actually exits
        try:
            from PyQt6.QtWidgets import QApplication
            app = QApplication.instance()
            if app:
                app.quit()
        except Exception:
            pass
        return

    _hide_console()
    print_online(config.wake_word.mode)
    hud.set_status("listening...", "idle")
    if hud.tts_enabled:
        _wake_greeting(tts, commander, config)
    else:
        greeting = _make_greeting(commander, config)
        if greeting:
            hud.nova_spoke(greeting)

    try:
        while True:
            print_listening(config.wake_word.mode)

            hud.set_status("listening...", "idle")
            detected = wake_detector.start_listening()
            if not detected:
                continue

            print_active_banner()

            if config.speech.conversation_mode == "continuous":
                while True:
                    transcript = recognizer.listen(
                        max_duration=int(config.speech.continuous_timeout)
                    )

                    if not transcript or not transcript.strip():
                        print(Fore.YELLOW + Style.DIM + "  ·  silence  ·  returning to standby")
                        print_divider()
                        break

                    result = _handle_command(transcript, commander, context, tts, hud=hud)
                    print_divider()

                    if result.end_session:
                        print(Fore.YELLOW + Style.DIM + "  ·  session ended  ·  returning to standby")
                        break

                    hud.set_status("listening...", "idle")
                    print_session_listening()

            else:
                transcript = recognizer.listen()

                if not transcript or not transcript.strip():
                    print(Fore.YELLOW + Style.DIM + "  ·  nothing heard  ·  try again")
                    print_divider()
                    continue

                _handle_command(transcript, commander, context, tts, hud=hud)
                print_divider()

    except KeyboardInterrupt:
        print()
        print(Fore.YELLOW + Style.BRIGHT + "  ·  shutting down NOVA...")
    except Exception as e:
        logger.exception(f"Unexpected error in main loop: {e}")
        print_error(f"Unexpected error: {e}")
    finally:
        _cleanup(wake_detector, recognizer, tts, commander, activity_monitor)
        print()
        print(Fore.CYAN + Style.BRIGHT + "  NOVA offline.")
        print()
        try:
            from PyQt6.QtWidgets import QApplication
            app = QApplication.instance()
            if app:
                app.quit()
        except Exception:
            pass


def main() -> None:
    parser = argparse.ArgumentParser(description="NOVA Voice Assistant")
    parser.add_argument(
        "--text", action="store_true",
        help="Text input mode: skip wake word and speech recognition, type commands directly"
    )
    args = parser.parse_args()

    # ── Try to start Qt HUD on the main thread ────────────────────────────────
    hud = _get_hud()
    qt_available = hud.try_init_app()   # creates QApplication if possible

    if qt_available:
        # Run NOVA in a background thread; Qt event loop owns main thread
        import threading
        worker = threading.Thread(
            target=_nova_worker, args=(args, hud), daemon=True, name="nova-worker"
        )
        worker.start()
        hud.exec_app()          # blocks until Qt app quits
    else:
        # No Qt — run NOVA directly on main thread (full fallback)
        _nova_worker(args, hud)


def _cleanup(wake_detector, recognizer, tts, commander=None, activity_monitor=None) -> None:
    """Gracefully release all hardware resources."""
    if commander is not None:
        try:
            commander.tracker.save_session()
        except Exception:
            pass
    if activity_monitor is not None:
        try:
            activity_monitor.stop()
        except Exception:
            pass
    for module in (wake_detector, recognizer, tts):
        try:
            module.cleanup()
        except Exception:
            pass


if __name__ == "__main__":
    main()
