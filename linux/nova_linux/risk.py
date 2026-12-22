"""Risk engine: plain code, deliberately not an LLM prompt.

Web pages and accessibility text flow into the agent loop and can carry
injected instructions, so what is allowed to run is decided here.
Default deny: an action name not listed below is blocked.
"""

import os
from pathlib import Path
from typing import Optional

from nova_linux.browser.goal_risk import assess_goal
from nova_linux.types import Action, Decision, Risk

SAFE_ACTIONS = frozenset({
    "open_app", "open_folder", "web_search", "volume_set", "volume_change",
    "volume_mute", "media", "lock_screen", "read_screen", "end_session",
    "browser_step", "ui_click", "ui_focus", "ui_read",
})
PATH_ACTIONS = frozenset({"create_folder", "create_file", "write_file", "move_file", "delete"})
GUARDED_ACTIONS = frozenset({"close_app", "ui_close_window"})

# Never let a file action touch these, even inside $HOME.
PROTECTED_HOME_DIRS = (".ssh", ".gnupg", ".local/share/keyrings", ".config/nova")


def resolve_path(raw: str, home: Path) -> Path:
    """Resolve '~', relative paths (against home) and symlinks to a real absolute path."""
    p = Path(os.path.expanduser(raw)) if raw.startswith("~") else Path(raw)
    if not p.is_absolute():
        p = home / p
    return Path(os.path.realpath(p))


def _within(path: Path, root: Path) -> bool:
    return path == root or root in path.parents


def _paths_of(action: Action) -> list[str]:
    keys = ("path", "src", "dst")
    return [str(action.params[k]) for k in keys if action.params.get(k)]


def assess(action: Action, home: Optional[Path] = None) -> Decision:
    """Classify an action as SAFE, CONFIRM or BLOCK."""
    home = Path(os.path.realpath(home or Path.home()))
    name = action.name

    if name in SAFE_ACTIONS:
        return Decision(Risk.SAFE)
    if name == "browser_task":
        flag = action.params.get("risky")
        reason = flag if isinstance(flag, str) else ("the planner marked this goal as risky" if flag else "")
        return assess_goal(str(action.params.get("goal", "")), reason)
    if name in GUARDED_ACTIONS:
        return Decision(Risk.SAFE, "close-guard checks for unsaved work", guard=True)
    if name not in PATH_ACTIONS:
        return Decision(Risk.BLOCK, f"unknown action '{name}'")

    raw_paths = _paths_of(action)
    if not raw_paths:
        return Decision(Risk.BLOCK, "file action without a path")

    resolved = [resolve_path(r, home) for r in raw_paths]
    for rp in resolved:
        if not _within(rp, home):
            return Decision(Risk.BLOCK, f"{rp} is outside the home directory")
        if rp == home:
            return Decision(Risk.BLOCK, "refusing to act on the home directory itself")
        for protected in PROTECTED_HOME_DIRS:
            if _within(rp, home / protected):
                return Decision(Risk.BLOCK, f"{rp} is protected")

    if name == "delete":
        return Decision(Risk.CONFIRM, f"delete {resolved[0]}")
    if name in ("move_file", "write_file") and resolved[-1].exists():
        return Decision(Risk.CONFIRM, f"{resolved[-1]} already exists and would be overwritten")
    return Decision(Risk.SAFE)
