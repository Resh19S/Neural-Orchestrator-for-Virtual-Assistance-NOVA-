"""
NOVA (Linux) — text-mode entry point.

Runs the full brain (local Qwen via llama-server, commander, memory) with a
keyboard REPL in place of the voice pipeline. Start the brain first:
    linux/bin/nova-brain &
then:
    python3 linux/main.py            # interactive
    python3 linux/main.py "open files"   # one-shot
"""
import logging
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
os.chdir(ROOT)
sys.path.insert(0, str(ROOT))

from config.settings import load_config  # noqa: E402
from core.paths import DATA  # noqa: E402
from terminal_ui import TerminalUI  # noqa: E402

logger = logging.getLogger("nova")
ui = TerminalUI()
hud = None      # the full-screen display, while it runs


def _setup_logging(level: str = "INFO") -> None:
    """Log to data/logs/nova.log and warnings+ to the console."""
    log_dir = DATA / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    fh = logging.FileHandler(log_dir / "nova.log", encoding="utf-8")
    fh.setLevel(getattr(logging, level.upper(), logging.INFO))
    fh.setFormatter(logging.Formatter("%(asctime)s %(name)s %(levelname)s %(message)s"))
    ch = logging.StreamHandler(ui)
    ch.setLevel(logging.WARNING)
    ch.setFormatter(logging.Formatter("%(levelname)s %(name)s: %(message)s"))
    root = logging.getLogger()
    root.setLevel(logging.DEBUG)
    root.addHandler(fh)
    root.addHandler(ch)


def _confirm(prompt: str) -> bool:
    """Ask the user yes/no on the keyboard (stands in for voice confirmation)."""
    return hud.confirm(prompt) if hud else ui.confirm(prompt)


def _heads_up(text: str) -> None:
    """Health warning: desktop notification, so it is seen even when NOVA is not in front."""
    import subprocess
    if hud:
        hud.alert(text)
    try:
        subprocess.Popen(["notify-send", "--app-name=NOVA", "--urgency=critical", "NOVA: heads up", text],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError as e:
        logger.warning(f"notification failed: {e}: {text}")


def build(confirm=_confirm):
    """Wire config, LLM, context and commander. Returns the Commander."""
    cfg = load_config(str(ROOT / "config" / "config.yaml"))
    from core.llm_manager import LLMManager
    from core.context_manager import ContextManager
    from core.commander import Commander
    from system_control.apps import register_custom_apps
    from core import app_memory

    register_custom_apps({**app_memory.all_learned(), **(cfg.custom_apps or {})})

    llm = LLMManager(cfg.llm, user_profile=cfg.user_profile)
    ctx = ContextManager(cfg.context.max_history)
    commander = Commander(llm, ctx, confirm_callback=confirm)
    return commander


def _run_hud(commander) -> None:
    """The full-screen display (hud/). NOVA_HUD=0 gives the plain prompt instead."""
    global hud
    from core.health import Watcher
    from hud.app import Hud

    def handle(text: str) -> tuple[str, bool]:
        r = commander.handle(text)
        return r.speech_text or r.message, r.success

    hud = Hud(handle, commander.startup_message, commander.llm.local)
    console = next(h for h in logging.getLogger().handlers if getattr(h, "stream", None) is ui)
    console.setStream(hud)
    Watcher(_heads_up, greeted=True).start()
    try:
        hud.run()
    finally:
        hud = None
        console.setStream(ui)


def main() -> None:
    """Run the REPL (or a single command from argv)."""
    _setup_logging()
    commander = build()
    if len(sys.argv) > 1:
        r = commander.handle(" ".join(sys.argv[1:]))
        print(f"🤖 {r.speech_text or r.message}")
        return
    from hud.app import fits
    if ui.motion and fits():
        _run_hud(commander)
        return
    ready = commander.llm.local.is_available()
    ui.intro("brain ready" if ready else "brain not running: only simple commands work. Start linux/bin/nova-brain", ok=ready)
    ui.reply(ui.think(commander.startup_message))
    from core.health import Watcher
    Watcher(_heads_up, greeted=True).start()
    while True:
        try:
            text = ui.prompt().strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if not text:
            continue
        if text.lower() in ("quit", "exit"):
            break
        try:
            r = ui.think(lambda: commander.handle(text))
            ui.reply(r.speech_text or r.message, ok=r.success)
        except KeyboardInterrupt:
            ui.reply("Stopped waiting. Anything already started may still finish.", ok=False)
        except Exception as e:
            logger.exception("command failed")
            ui.reply(f"Error: {e}", ok=False)
    ui.goodbye()


if __name__ == "__main__":
    main()
