"""
Application Launcher / Closer
Opens and closes whitelisted Windows applications.
Security: Only apps in APP_REGISTRY can be launched.
"""

import os
import subprocess
import logging
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

_USERNAME = os.environ.get("USERNAME", "")


def _u(path: str) -> str:
    """Expand {username} placeholder in path templates."""
    return path.replace("{username}", _USERNAME)


# Whitelisted applications: normalized name → executable path template
APP_REGISTRY: dict[str, str] = {
    "chrome":        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    "google chrome": r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    "notepad":       "notepad.exe",
    "calculator":    "calc.exe",
    "calc":          "calc.exe",
    "explorer":      "explorer.exe",
    "file explorer": "explorer.exe",
    "file manager":  "explorer.exe",
    "files":         "explorer.exe",
    "vscode":        r"C:\Users\{username}\AppData\Local\Programs\Microsoft VS Code\Code.exe",
    "vs code":       r"C:\Users\{username}\AppData\Local\Programs\Microsoft VS Code\Code.exe",
    "visual studio code": r"C:\Users\{username}\AppData\Local\Programs\Microsoft VS Code\Code.exe",
    "spotify":       r"C:\Users\{username}\AppData\Roaming\Spotify\Spotify.exe",
    "word":          r"C:\Program Files\Microsoft Office\root\Office16\WINWORD.EXE",
    "excel":         r"C:\Program Files\Microsoft Office\root\Office16\EXCEL.EXE",
    "powerpoint":    r"C:\Program Files\Microsoft Office\root\Office16\POWERPNT.EXE",
    "paint":         "mspaint.exe",
    "cmd":           "cmd.exe",
    "command prompt":"cmd.exe",
    "powershell":    "powershell.exe",
    "task manager":  "taskmgr.exe",
    "settings":      "ms-settings:",
    "discord":       r"C:\Users\{username}\AppData\Local\Discord\app-*\Discord.exe",
    "steam":         r"C:\Program Files (x86)\Steam\Steam.exe",
    "vlc":           r"C:\Program Files\VideoLAN\VLC\vlc.exe",
    "snipping tool": "SnippingTool.exe",
    "whatsapp":      "shell:AppsFolder\\5319275A.WhatsAppDesktop_cv1g1gvanyjgm!App",
    "whats app":     "shell:AppsFolder\\5319275A.WhatsAppDesktop_cv1g1gvanyjgm!App",
    "claude":        "shell:AppsFolder\\Claude_pzs8sxrjxfjjc!Claude",
    "claude app":    "shell:AppsFolder\\Claude_pzs8sxrjxfjjc!Claude",
    "chatgpt":       "shell:AppsFolder\\OpenAI.ChatGPT-Desktop_2p2nqsd0c76g0!ChatGPT",
    "chatgpt app":   "shell:AppsFolder\\OpenAI.ChatGPT-Desktop_2p2nqsd0c76g0!ChatGPT",
    "opera":         r"C:\Users\{username}\AppData\Local\Programs\Opera\opera.exe",
    "opera gx":      r"C:\Users\{username}\AppData\Local\Programs\Opera GX\opera.exe",
}

# Maps app name to process executable for taskkill
PROCESS_MAP: dict[str, str] = {
    "chrome":         "chrome.exe",
    "google chrome":  "chrome.exe",
    "notepad":        "notepad.exe",
    "calculator":     "CalculatorApp.exe",
    "calc":           "CalculatorApp.exe",
    "vscode":         "Code.exe",
    "vs code":        "Code.exe",
    "visual studio code": "Code.exe",
    "spotify":        "Spotify.exe",
    "word":           "WINWORD.EXE",
    "excel":          "EXCEL.EXE",
    "powerpoint":     "POWERPNT.EXE",
    "paint":          "mspaint.exe",
    "discord":        "Discord.exe",
    "steam":          "Steam.exe",
    "vlc":            "vlc.exe",
    "explorer":       "explorer.exe",
    "file explorer":  "explorer.exe",
    "file manager":   "explorer.exe",
    "files":          "explorer.exe",
    "cmd":            "cmd.exe",
    "command prompt": "cmd.exe",
    "powershell":     "powershell.exe",
    "task manager":   "Taskmgr.exe",
    "snipping tool":  "SnippingTool.exe",
    "whatsapp":       "WhatsApp.exe",
    "whats app":      "WhatsApp.exe",
    "claude":         "claude.exe",
    "claude app":     "claude.exe",
    "chatgpt":        "ChatGPT.exe",
    "chatgpt app":    "ChatGPT.exe",
    "opera":          "opera.exe",
    "opera gx":       "opera.exe",
}


# Extra apps registered at startup from config.yaml custom_apps section
_CUSTOM_REGISTRY: dict[str, str] = {}


def register_custom_apps(custom: dict[str, str]) -> None:
    """Load custom_apps from config into the runtime registry."""
    _CUSTOM_REGISTRY.clear()
    _CUSTOM_REGISTRY.update({k.lower(): v for k, v in custom.items()})
    logger.info(f"Registered {len(_CUSTOM_REGISTRY)} custom app(s): {list(_CUSTOM_REGISTRY.keys())}")


def _normalize(name: str) -> str:
    """Lowercase and collapse whitespace."""
    return " ".join(name.lower().split())


def open_app(name: str) -> bool:
    """
    Launch a whitelisted application.

    Tries the registry path first. If the file doesn't exist at the hardcoded
    path (e.g. different install location), falls back to Windows 'start' so
    apps on PATH still open.

    Args:
        name: App name (e.g. "chrome", "vs code").

    Returns:
        True on successful launch, False if not whitelisted or all attempts fail.
    """
    key = _normalize(name)
    if key not in APP_REGISTRY and key not in _CUSTOM_REGISTRY:
        logger.warning(f"App not whitelisted: '{name}'")
        return False

    exe_template = APP_REGISTRY.get(key) or _CUSTOM_REGISTRY[key]
    exe_path = _u(exe_template)

    # Special case: ms-settings: and shell: URIs (Store apps, settings)
    if exe_path.startswith("ms-") or exe_path.startswith("shell:"):
        try:
            subprocess.Popen(["start", "", exe_path], shell=True)
            logger.info(f"Opened URI: {exe_path}")
            return True
        except Exception as e:
            logger.error(f"Failed to open URI {exe_path}: {e}")
            return False

    # Try direct path if it's an absolute path and exists
    if Path(exe_path).is_absolute() and Path(exe_path).exists():
        try:
            subprocess.Popen([exe_path])
            logger.info(f"Opened app: {exe_path}")
            return True
        except Exception as e:
            logger.error(f"Direct launch failed for {exe_path}: {e}")

    # Fallback 1: use the bare executable name (for system apps on PATH)
    bare_name = Path(exe_path).name if Path(exe_path).is_absolute() else exe_path
    try:
        subprocess.Popen([bare_name])
        logger.info(f"Opened app via PATH: {bare_name}")
        return True
    except FileNotFoundError:
        pass
    except Exception as e:
        logger.error(f"PATH launch failed for {bare_name}: {e}")

    # Fallback 2: Windows 'start' command (handles associations, PATH, app IDs)
    try:
        subprocess.Popen(["start", "", bare_name], shell=True)
        logger.info(f"Opened app via start: {bare_name}")
        return True
    except Exception as e:
        logger.error(f"All launch attempts failed for '{name}': {e}")
        return False


def find_app_exe(name: str) -> Optional[str]:
    """
    Search common Windows install locations for an exe matching the app name.
    Returns the best matching exe path or None.

    Search order (fastest/most likely first):
      1. Start Menu shortcuts (.lnk) — covers most installed apps
      2. Common install dirs — Program Files, AppData/Local, AppData/Roaming
      3. Desktop shortcuts
    """
    import glob as _glob
    name_lower = name.lower().replace(" ", "")
    username = os.environ.get("USERNAME", "")

    # Search locations ordered by likelihood
    search_roots = [
        # Start Menu — best source, covers virtually all installed apps
        rf"C:\ProgramData\Microsoft\Windows\Start Menu\Programs",
        rf"C:\Users\{username}\AppData\Roaming\Microsoft\Windows\Start Menu\Programs",
        # Common install roots
        rf"C:\Users\{username}\AppData\Local\Programs",
        rf"C:\Users\{username}\AppData\Local",
        rf"C:\Users\{username}\AppData\Roaming",
        r"C:\Program Files",
        r"C:\Program Files (x86)",
        # Desktop
        rf"C:\Users\{username}\Desktop",
    ]

    candidates: list[tuple[int, str]] = []  # (depth_score, path)

    for root in search_roots:
        if not Path(root).exists():
            continue
        try:
            # Search for exe files containing the app name
            for p in Path(root).rglob("*.exe"):
                stem = p.stem.lower().replace(" ", "").replace("-", "").replace("_", "")
                if name_lower in stem or stem in name_lower:
                    # Score: prefer shallower paths (less likely to be an updater/helper)
                    depth = len(p.parts)
                    candidates.append((depth, str(p)))
            # Also search .lnk shortcuts in Start Menu
            if "Start Menu" in root:
                for p in Path(root).rglob("*.lnk"):
                    stem = p.stem.lower().replace(" ", "").replace("-", "").replace("_", "")
                    if name_lower in stem or stem in name_lower:
                        # Resolve .lnk target
                        try:
                            import win32com.client
                            shell = win32com.client.Dispatch("WScript.Shell")
                            shortcut = shell.CreateShortCut(str(p))
                            target = shortcut.Targetpath
                            if target and target.endswith(".exe") and Path(target).exists():
                                depth = len(Path(target).parts)
                                candidates.append((depth, target))
                        except Exception:
                            pass
        except (PermissionError, OSError):
            continue

    if not candidates:
        # Last resort: search Windows Store apps via Get-StartApps
        try:
            import subprocess as _sub
            result = _sub.run(
                ["powershell", "-Command",
                 f"Get-StartApps | Where-Object {{$_.Name -like '*{name}*'}} | Select-Object -First 1 | ConvertTo-Json"],
                capture_output=True, text=True, timeout=5,
            )
            if result.stdout.strip():
                import json as _json
                data = _json.loads(result.stdout.strip())
                app_id = data.get("AppID", "")
                if app_id and "AutoGenerated" not in app_id:
                    # Return as a shell: URI — caller must handle this format
                    return f"shell:AppsFolder\\{app_id}"
        except Exception:
            pass
        return None

    # Sort by depth (shallowest = most likely main exe, not a helper)
    candidates.sort(key=lambda x: x[0])

    # Filter out common helper/updater exe names
    _SKIP_PATTERNS = ("update", "crash", "helper", "install", "setup",
                      "uninstall", "squirrel", "elevate", "notify")
    for _, path in candidates:
        stem = Path(path).stem.lower()
        if not any(s in stem for s in _SKIP_PATTERNS):
            if Path(path).exists():
                return path

    # If all were filtered, return shallowest anyway
    return candidates[0][1] if candidates else None


def close_app(name: str) -> bool:
    """
    Kill a running application process by name.

    Args:
        name: App name (e.g. "chrome", "spotify").

    Returns:
        True if process was terminated, False otherwise.
    """
    key = _normalize(name)
    process_name = PROCESS_MAP.get(key)

    if not process_name:
        logger.warning(f"No process mapping for: '{name}'")
        return False

    try:
        result = subprocess.run(
            ["taskkill", "/F", "/IM", process_name],
            capture_output=True,
            text=True,
        )
        if result.returncode == 0:
            logger.info(f"Closed process: {process_name}")
            return True
        else:
            logger.warning(f"taskkill failed for {process_name}: {result.stderr.strip()}")
            return False
    except Exception as e:
        logger.error(f"Error closing {name}: {e}")
        return False


def open_in_vscode(path: str) -> bool:
    """
    Open a folder or file in VS Code using the `code` CLI.

    Tries `code <path>` first (requires VS Code on PATH), then falls back to
    the hardcoded Code.exe path with the --folder-uri flag.

    Args:
        path: Absolute path to a folder or file.

    Returns:
        True on successful launch, False on failure.
    """
    if not path or not path.strip():
        logger.warning("open_in_vscode called with empty path")
        return False

    path = path.strip()

    # Try `code` CLI first — works if VS Code is on PATH (most installs)
    try:
        subprocess.Popen(["code", path])
        logger.info(f"Opened in VS Code via CLI: {path}")
        return True
    except FileNotFoundError:
        pass
    except Exception as e:
        logger.error(f"VS Code CLI failed for '{path}': {e}")

    # Fallback: launch Code.exe directly with the path as argument
    exe = _u(APP_REGISTRY.get("vscode", ""))
    if exe and Path(exe).exists():
        try:
            subprocess.Popen([exe, path])
            logger.info(f"Opened in VS Code via exe: {path}")
            return True
        except Exception as e:
            logger.error(f"VS Code exe launch failed: {e}")

    logger.error(f"Could not open VS Code for path: {path}")
    return False


def list_whitelisted_apps() -> list[str]:
    """Return sorted list of all whitelisted app names."""
    return sorted(APP_REGISTRY.keys())


if __name__ == "__main__":
    print("Whitelisted apps:", list_whitelisted_apps())
    print("\nTesting: open notepad...")
    success = open_app("notepad")
    print(f"Result: {'ok' if success else 'failed'}")
