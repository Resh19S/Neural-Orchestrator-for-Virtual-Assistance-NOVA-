"""
Installed applications from freedesktop .desktop entries.

Linux has no "exe path" registry: every installed app (rpm, Flatpak, user
installs) ships a .desktop file. NOVA finds apps by their Name, GenericName,
Keywords and desktop id, and launches them with `gtk-launch <id>`.
"""

import configparser
import logging
import os
import re
import shutil
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class DesktopApp:
    """One launchable application."""

    id: str                 # e.g. "org.gnome.Nautilus" (file name without .desktop)
    name: str
    generic: str
    keywords: tuple[str, ...]
    exec_cmd: str
    flatpak: str            # Flatpak app id, or ""


def _data_dirs() -> list[Path]:
    home = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share"))
    dirs = [home] + [Path(d) for d in os.environ.get("XDG_DATA_DIRS", "/usr/local/share:/usr/share").split(":")]
    dirs += [home / "flatpak/exports/share", Path("/var/lib/flatpak/exports/share")]
    seen, out = set(), []
    for d in dirs:
        if d not in seen:
            seen.add(d)
            out.append(d / "applications")
    return out


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


_cache: Optional[dict[str, DesktopApp]] = None


def all_apps(refresh: bool = False) -> dict[str, DesktopApp]:
    """Desktop id -> DesktopApp for every visible app (first data dir wins)."""
    global _cache
    if _cache is not None and not refresh:
        return _cache
    apps: dict[str, DesktopApp] = {}
    for d in _data_dirs():
        if not d.is_dir():
            continue
        for f in d.glob("*.desktop"):
            app_id = f.stem
            if app_id in apps:
                continue
            cp = configparser.ConfigParser(interpolation=None, strict=False)
            try:
                cp.read(f, encoding="utf-8")
                e = cp["Desktop Entry"]
            except Exception:
                continue
            if e.get("Type") != "Application" or e.get("NoDisplay", "false").lower() == "true" \
                    or e.get("Hidden", "false").lower() == "true":
                continue
            kw = tuple(k.strip() for k in e.get("Keywords", "").split(";") if k.strip())
            exec_cmd = e.get("Exec", "")
            fp = e.get("X-Flatpak", "")
            apps[app_id] = DesktopApp(app_id, e.get("Name", app_id), e.get("GenericName", ""), kw, exec_cmd, fp)
    _cache = apps
    return apps


def find(name: str) -> Optional[DesktopApp]:
    """Best app for a spoken name: exact name, then id part, then keywords/contains."""
    q = _norm(name)
    if not q:
        return None
    apps = all_apps()
    scored: list[tuple[int, DesktopApp]] = []
    for app in apps.values():
        n, idn = _norm(app.name), _norm(app.id)
        last = _norm(app.id.split(".")[-1])
        if q == n or q == last:
            score = 100
        elif q.replace(" ", "") == n.replace(" ", ""):
            score = 95
        elif n.startswith(q + " ") or q in idn.split():
            score = 80
        elif q in n:
            score = 60
        elif any(q == _norm(k) for k in app.keywords) or q == _norm(app.generic):
            score = 50
        else:
            continue
        scored.append((score, app))
    if not scored:
        return None
    scored.sort(key=lambda t: (-t[0], len(t[1].name)))
    return scored[0][1]


def _in_own_unit(app_id: str, cmd: list[str]) -> list[str]:
    """
    Run cmd in its own systemd scope, named the way GNOME names app units. Without
    it the app would live inside NOVA's (or the terminal's) unit: missing from the
    app history, and killed together with NOVA.
    """
    if not shutil.which("systemd-run"):
        return cmd
    escaped = app_id.replace("-", "\\x2d")
    return ["systemd-run", "--user", "--scope", "--quiet", "--collect",
            f"--unit=app-nova-{escaped}-{time.time_ns() // 1_000_000}.scope",
            "--description=Application launched by nova", *cmd]


def launch(app: DesktopApp, args: Optional[list[str]] = None) -> bool:
    """Start an app detached from NOVA."""
    try:
        if args:
            if app.flatpak:
                cmd = ["flatpak", "run", app.flatpak, *args]
            else:
                exe = [a for a in app.exec_cmd.split() if not a.startswith("%")]
                cmd = [*exe, *args]
        else:
            cmd = ["gtk-launch", app.id]
        subprocess.Popen(_in_own_unit(app.id, cmd), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        logger.info(f"✅ launched {app.name} ({app.id})")
        return True
    except Exception as e:
        logger.error(f"❌ could not launch {app.id}: {e}")
        return False


def default_browser() -> Optional[DesktopApp]:
    """The user's default web browser, from xdg-settings."""
    try:
        did = subprocess.run(["xdg-settings", "get", "default-web-browser"], capture_output=True,
                             text=True, timeout=3).stdout.strip()
        return all_apps().get(did.removesuffix(".desktop"))
    except Exception:
        return None


if __name__ == "__main__":
    for q in ["files", "vs code", "code", "steam", "discord", "opera", "calculator", "terminal", "text editor", "settings", "firefox", "spotify"]:
        a = find(q)
        print(f"{q:12} -> {a.id if a else None}")
    print("browser:", default_browser())
