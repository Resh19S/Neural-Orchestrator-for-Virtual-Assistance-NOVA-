"""
Context Graph
Tracks NOVA's real-time understanding of what the user is currently doing.
Sits on top of session_memory — auto-saves significant context changes there.

Three tracked dimensions:
  active_focus   — current project/task (inferred from commands + window titles)
  active_mode    — work / rest / research / gaming / etc (from protocols + commands)
  pending_threads — unresolved things NOVA noticed (open research, unfinished tasks)

Updated automatically:
  - OPEN_FOLDER / OPEN_IN_VSCODE  → infer project focus
  - EXECUTE_PROTOCOL              → infer mode
  - RESEARCH                      → create pending thread
  - activity_monitor window title → confirm/update focus
  - explicit "I'll be working on X" statements → extracted by intent extractor

Storage: data/context_graph.json (lightweight, always loaded)
Injected into LLM system prompt alongside session memory.
"""

import json
import logging
import threading
from datetime import datetime
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

_DATA_PATH = Path(__file__).parent.parent / "data" / "context_graph.json"
_WRITE_LOCK = threading.Lock()

_EMPTY_STATE = {
    "active_focus": {
        "project": "",        # e.g. "NOVA", "internship", "rex"
        "path": "",           # e.g. "C:/projects/NOVA"
        "updated_at": "",
    },
    "active_mode": {
        "mode": "",           # e.g. "work", "rest", "research", "gaming"
        "updated_at": "",
    },
    "pending_threads": [],    # list of {id, description, created_at, resolved}
}

# Folder/project names that suggest a known project (used for focus inference)
_PROJECT_HINTS = re.compile(
    r"\b(nova|internship|rex|rex-ai|rexai|portfolio|uni|university|"
    r"project|src|backend|frontend|api|server|client)\b",
    re.IGNORECASE,
) if False else None  # lazy-init below


def _hint_re():
    global _PROJECT_HINTS
    if _PROJECT_HINTS is None:
        import re as _re
        _PROJECT_HINTS = _re.compile(
            r"\b(nova|internship|rex|rex.?ai|portfolio|uni|university|"
            r"project|backend|frontend|api|server|client)\b",
            _re.IGNORECASE,
        )
    return _PROJECT_HINTS


# ── I/O ───────────────────────────────────────────────────────────────────────

def _load() -> dict:
    if not _DATA_PATH.exists():
        return json.loads(json.dumps(_EMPTY_STATE))  # deep copy
    try:
        with open(_DATA_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
            # Backfill missing keys from empty state
            for k, v in _EMPTY_STATE.items():
                if k not in data:
                    data[k] = json.loads(json.dumps(v))
            return data
    except Exception as e:
        logger.warning(f"context_graph: load error — {e}")
        return json.loads(json.dumps(_EMPTY_STATE))


def _save_async(state: dict) -> None:
    def _write():
        with _WRITE_LOCK:
            try:
                _DATA_PATH.parent.mkdir(parents=True, exist_ok=True)
                with open(_DATA_PATH, "w", encoding="utf-8") as f:
                    json.dump(state, f, indent=2, ensure_ascii=False)
            except Exception as e:
                logger.warning(f"context_graph: save error — {e}")
    threading.Thread(target=_write, daemon=True, name="ctx-graph-save").start()


# ── Public API ────────────────────────────────────────────────────────────────

def update_focus(project: str, path: str = "") -> None:
    """Update active project focus. Called from commander on folder/vscode opens."""
    project = project.strip()
    if not project:
        return
    state = _load()
    old = state["active_focus"]["project"]
    if old.lower() == project.lower():
        return  # no change
    state["active_focus"] = {
        "project": project,
        "path": path,
        "updated_at": datetime.now().isoformat(),
    }
    _save_async(state)
    logger.debug(f"context_graph: focus → '{project}' ({path})")

    # Mirror to session memory so LLM knows about it across sessions
    from core.session_memory import remember
    threading.Thread(
        target=remember,
        args=(f"Currently working on: {project}" + (f" at {path}" if path else ""),
              "context"),
        daemon=True,
    ).start()


def update_mode(mode: str) -> None:
    """Update active mode. Called from commander on protocol execution."""
    mode = mode.strip().lower()
    if not mode:
        return
    state = _load()
    if state["active_mode"]["mode"] == mode:
        return
    state["active_mode"] = {
        "mode": mode,
        "updated_at": datetime.now().isoformat(),
    }
    _save_async(state)
    logger.debug(f"context_graph: mode → '{mode}'")


def add_pending_thread(description: str) -> str:
    """Add an unresolved thread (e.g. research started, task mentioned). Returns id."""
    import uuid
    state = _load()
    thread_id = uuid.uuid4().hex[:8]
    state["pending_threads"].append({
        "id": thread_id,
        "description": description,
        "created_at": datetime.now().isoformat(),
        "resolved": False,
    })
    # Keep only last 10 unresolved threads
    state["pending_threads"] = [
        t for t in state["pending_threads"] if not t.get("resolved")
    ][-10:]
    _save_async(state)
    logger.debug(f"context_graph: pending thread added — '{description[:60]}'")
    return thread_id


def resolve_thread(thread_id: str) -> None:
    """Mark a pending thread as resolved."""
    state = _load()
    for t in state["pending_threads"]:
        if t["id"] == thread_id:
            t["resolved"] = True
            break
    _save_async(state)


def get_context_block() -> str:
    """
    Return a compact string summarising current context.
    Injected into LLM system prompt alongside session_memory.get_context_block().
    """
    state = _load()
    lines = []

    focus = state.get("active_focus", {})
    if focus.get("project"):
        path_part = f" ({focus['path']})" if focus.get("path") else ""
        lines.append(f"Active project: {focus['project']}{path_part}")

    mode = state.get("active_mode", {})
    if mode.get("mode"):
        lines.append(f"Current mode: {mode['mode']}")

    threads = [t for t in state.get("pending_threads", []) if not t.get("resolved")]
    if threads:
        descs = "; ".join(t["description"][:60] for t in threads[-3:])
        lines.append(f"Pending: {descs}")

    if not lines:
        return ""
    return "Current context:\n" + "\n".join(f"- {l}" for l in lines)


def infer_focus_from_path(path: str) -> Optional[str]:
    """
    Given a file/folder path, infer the project name.
    e.g. "C:/projects/NOVA" → "NOVA"
         "C:/projects/internship/auth" → "internship"
    """
    if not path:
        return None
    from pathlib import Path as _Path
    try:
        parts = _Path(path).parts
        # Walk from deepest upward, return first recognisable project name
        for part in reversed(parts):
            if _hint_re().search(part):
                return part
        # Fallback: return the immediate folder name if it's not a drive letter
        name = _Path(path).name
        if name and len(name) > 1 and not name.endswith(":"):
            return name
    except Exception:
        pass
    return None


def get_current_focus() -> dict:
    """Return the current active focus dict."""
    return _load().get("active_focus", {})


def get_current_mode() -> str:
    """Return the current active mode string."""
    return _load().get("active_mode", {}).get("mode", "")
