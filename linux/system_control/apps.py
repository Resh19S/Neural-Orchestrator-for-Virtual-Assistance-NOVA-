"""
Application launcher / closer for Linux (GNOME).

Apps are found from installed .desktop entries (see desktop_entries), so any
installed app can be opened by name. Spoken aliases map common Windows-era
names ("chrome", "explorer", "notepad") to their Linux equivalents.
Closing asks the app to quit (SIGTERM, never SIGKILL) and refuses when a
window title shows unsaved work.
"""

import logging
import os
import signal
import subprocess
from pathlib import Path
from typing import Optional

import psutil

from system_control import desktop_entries as de

logger = logging.getLogger(__name__)

# Spoken name -> desktop id, or "@browser" for the user's default browser.
APP_REGISTRY: dict[str, str] = {
    "browser": "@browser", "web browser": "@browser", "internet": "@browser",
    "chrome": "@browser", "google chrome": "@browser", "edge": "@browser",
    "opera": "com.opera.opera-gx", "opera gx": "com.opera.opera-gx",
    "firefox": "org.mozilla.firefox",
    "vscode": "com.microsoft.VSCode", "vs code": "com.microsoft.VSCode", "code": "com.microsoft.VSCode",
    "visual studio code": "com.microsoft.VSCode",
    "explorer": "org.gnome.Nautilus", "file explorer": "org.gnome.Nautilus", "file manager": "org.gnome.Nautilus",
    "roblox": "org.vinegarhq.Sober",
    "files": "org.gnome.Nautilus", "nautilus": "org.gnome.Nautilus",
    "notepad": "org.gnome.TextEditor", "text editor": "org.gnome.TextEditor", "gedit": "org.gnome.TextEditor",
    "calculator": "org.gnome.Calculator", "calc": "org.gnome.Calculator",
    "terminal": "org.gnome.Ptyxis", "cmd": "org.gnome.Ptyxis", "command prompt": "org.gnome.Ptyxis",
    "powershell": "org.gnome.Ptyxis", "console": "org.gnome.Ptyxis",
    "settings": "org.gnome.Settings", "control panel": "org.gnome.Settings",
    "task manager": "org.gnome.SystemMonitor", "system monitor": "org.gnome.SystemMonitor",
    "steam": "com.valvesoftware.Steam", "discord": "com.discordapp.Discord",
}

# Extra apps registered at startup (config custom_apps + learned_apps): name -> command or desktop id
_CUSTOM_REGISTRY: dict[str, str] = {}


def register_custom_apps(custom: dict[str, str]) -> None:
    """Load custom/learned apps into the runtime registry."""
    _CUSTOM_REGISTRY.clear()
    _CUSTOM_REGISTRY.update({k.lower(): v for k, v in custom.items()})
    logger.info(f"Registered {len(_CUSTOM_REGISTRY)} custom app(s)")


def _normalize(name: str) -> str:
    return " ".join(name.lower().split())


def resolve(name: str) -> Optional[de.DesktopApp]:
    """Spoken app name -> installed DesktopApp, or None."""
    key = _normalize(name)
    target = _CUSTOM_REGISTRY.get(key) or APP_REGISTRY.get(key)
    if target == "@browser":
        return de.default_browser()
    if target and not target.startswith(("/", "url:", "cmd:")):
        app = de.all_apps().get(target.removeprefix("desktop:"))
        if app:
            return app
    return de.find(key)


def open_app(name: str) -> bool:
    """Launch an installed application by spoken name. False if not installed."""
    key = _normalize(name)
    custom = _CUSTOM_REGISTRY.get(key, "")
    if custom.startswith("url:"):
        from system_control import browser
        return browser.open_url(custom[4:])
    if custom.startswith(("/", "cmd:")):
        cmd = custom.removeprefix("cmd:")
        try:
            subprocess.Popen(cmd.split() if custom.startswith("cmd:") else [cmd],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
            return True
        except Exception as e:
            logger.error(f"❌ custom app '{name}' failed: {e}")
            return False
    app = resolve(name)
    if not app:
        logger.warning(f"⚠️  App not installed: '{name}'")
        return False
    return de.launch(app)


def launch_id(app_id: str) -> bool:
    """Launch an app by its desktop id (exact, no name matching)."""
    app = de.all_apps().get(app_id)
    return de.launch(app) if app else False


def find_app_exe(name: str) -> Optional[str]:
    """Return 'desktop:<id>' for an installed app matching name (aliases included), or None."""
    app = resolve(name)
    return f"desktop:{app.id}" if app else None


def _processes_for(app: de.DesktopApp) -> list[psutil.Process]:
    """Running processes that belong to an app."""
    exe_words = [w for w in app.exec_cmd.split() if not w.startswith(("%", "@@", "-")) and "=" not in w]
    exe_name = Path(exe_words[0]).name if exe_words else ""
    wanted = {exe_name.lower(), app.id.split(".")[-1].lower()} - {"", "flatpak", "env"}
    procs = []
    for p in psutil.process_iter(["name", "cmdline", "pid"]):
        try:
            if p.pid == os.getpid():
                continue
            if (p.info["name"] or "").lower() in wanted:
                procs.append(p)
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    return procs


def unsaved_windows(name: str) -> list[str]:
    """Window titles of this app that show unsaved work (needs the GNOME extension)."""
    from nova_linux.closeguard import _TITLE_MARKS
    from system_control import cul
    r = cul.try_call("list_windows")
    wins = (r or {}).get("data") or {}
    wins = wins.get("windows", wins) if isinstance(wins, dict) else wins
    key = _normalize(name)
    out = []
    for w in wins if isinstance(wins, list) else []:
        ident = " ".join(str(w.get(k, "")) for k in ("app_id", "wm_class", "title")).lower()
        if key.split()[0] in ident and _TITLE_MARKS.search(str(w.get("title", ""))):
            out.append(str(w.get("title")))
    return out


def close_app(name: str) -> bool:
    """Ask an app to quit (SIGTERM). Refuses if a window shows unsaved work."""
    app = resolve(name)
    if not app:
        logger.warning(f"⚠️  No installed app matches '{name}'")
        return False
    if unsaved_windows(name):
        logger.warning(f"⚠️  {app.name} has unsaved work — not closing")
        return False
    if app.flatpak:
        r = subprocess.run(["flatpak", "kill", app.flatpak], capture_output=True, text=True)
        if r.returncode == 0:
            logger.info(f"✅ closed {app.name}")
        return r.returncode == 0
    procs = _processes_for(app)
    for p in procs:
        try:
            p.send_signal(signal.SIGTERM)
        except psutil.Error:
            pass
    if procs:
        logger.info(f"✅ asked {app.name} to quit ({len(procs)} process(es))")
    return bool(procs)


def open_in_vscode(path: str) -> bool:
    """Open a folder or file in VS Code."""
    if not path or not path.strip():
        return False
    try:
        subprocess.Popen(["code", path.strip()], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True)
        logger.info(f"✅ opened in VS Code: {path}")
        return True
    except FileNotFoundError:
        app = de.all_apps().get("com.microsoft.VSCode")
        return de.launch(app, [path.strip()]) if app else False


def list_whitelisted_apps() -> list[str]:
    """Spoken aliases plus installed app names."""
    return sorted(set(APP_REGISTRY) | {a.name.lower() for a in de.all_apps().values()})


if __name__ == "__main__":
    for q in ["chrome", "vs code", "files", "steam", "notepad", "spotify"]:
        a = resolve(q)
        print(f"{q:10} -> {a.id if a else None}")
