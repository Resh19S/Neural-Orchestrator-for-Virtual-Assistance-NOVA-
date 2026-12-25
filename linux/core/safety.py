"""
Safety guard: one gate every action passes before it runs (Commander._dispatch).

Plain rules, not an LLM: web pages and file text reach the brain, so what may run
must not depend on what the brain was told. Voice commands, protocols, plans and
habits all go through here.

    check(action, params) → None                  run it
                            ("block", reason)     never run it
                            ("confirm", question) run it only after a yes

DELETE, SHUTDOWN and RESTART ask in their own handlers.
"""

import logging
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

# Keys, passwords, and files that run code at login. Relative to home.
PROTECTED = (".ssh", ".gnupg", ".pki", ".local/share/keyrings", ".config/nova", ".config/autostart",
             ".config/systemd", ".local/share/applications", ".local/bin", ".bashrc", ".bash_profile",
             ".bash_logout", ".profile", ".zshrc", ".zprofile", ".netrc", ".git-credentials", ".gitconfig")
_FILE_ACTIONS = {"CREATE_FILE": ("path",), "WRITE_FILE": ("path",), "CREATE_FOLDER": ("path",),
                 "MOVE_FILE": ("src", "dst"), "DELETE": ("path",)}

Verdict = Optional[tuple[str, str]]


def _check_paths(action: str, params: dict) -> Verdict:
    from system_control import file_manager as fm
    resolved: list[Path] = []
    for key in _FILE_ACTIONS[action]:
        raw = str(params.get(key) or "").strip()
        if not raw:
            return None     # the handler asks for the missing name
        try:
            resolved.append(fm._validate_path(raw))
        except PermissionError:
            return "block", f"{raw} is in a protected location, Sir. I won't touch it."
        except ValueError:
            return None
    home = Path.home().resolve()
    for p in resolved:
        for name in PROTECTED:
            guarded = home / name
            if p == guarded or guarded in p.parents:
                return "block", f"{p.name} holds keys or login settings, Sir. I won't touch it."
    if action in ("CREATE_FILE", "WRITE_FILE") and resolved[0].is_file() and resolved[0].stat().st_size:
        return "confirm", f"{resolved[0].name} already exists. Replace what's in it?"
    if action == "MOVE_FILE":
        src, dst = resolved
        if src == home or src in fm._ALLOWED_ROOTS or src in fm._LOCATION_ALIASES.values():
            return "block", f"{src.name} is a main folder, Sir. I won't move it."
        target = dst / src.name if dst.is_dir() else dst
        if target.exists() and target != src:
            return "confirm", f"{target.name} already exists there. Replace it?"
    return None


def check(action: str, params: dict) -> Verdict:
    """Verdict for one action. Unknown problems never let a file action through."""
    if action in _FILE_ACTIONS:
        try:
            return _check_paths(action, params)
        except Exception as e:
            logger.error(f"❌ safety check failed for {action}: {e}")
            return "block", "I couldn't check that this is safe, Sir, so I left it alone."
    op = str(params.get("op") or "").lower()
    name = params.get("name") or params.get("target") or ""
    if action == "WORKSPACE_OP" and op in ("delete", "remove"):
        return "confirm", f"Delete the {name} workspace?"
    if action == "MEMORY_OP" and params.get("store") == "protocols" and op in ("delete", "forget", "remove"):
        return "confirm", f"Delete the {name} protocol?"
    if action == "SEARCH_HISTORY_QUERY" and params.get("keyword") == "__clear__":
        return "confirm", "Clear your whole search history?"
    return None
