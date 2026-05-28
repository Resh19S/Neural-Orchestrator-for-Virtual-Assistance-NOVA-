"""
Memory Manager
Unified interface over all of NOVA's persistent stores.

Stores:
  - protocols       data/protocols.json         named action chains
  - locations       data/learned_locations.json folder name → path
  - apps            data/learned_apps.json       app name → exe path
  - profile         config/config.yaml           user_profile section

Operations (op):
  list    → summarise all entries in a store (or one entry if target given)
  delete  → remove one entry by name/key
  edit    → modify a field: protocol step add/remove/rename, profile pref add/remove
  show    → alias for list with a specific target

All public functions return a plain string suitable for TTS + terminal output.
"""

import json
import logging
import re
from pathlib import Path
from typing import Optional

import yaml

logger = logging.getLogger(__name__)

_DATA_DIR   = Path(__file__).parent.parent / "data"
_CONFIG_DIR = Path(__file__).parent.parent / "config"

_PROTOCOLS_FILE  = _DATA_DIR / "protocols.json"
_LOCATIONS_FILE  = _DATA_DIR / "learned_locations.json"
_APPS_FILE       = _DATA_DIR / "learned_apps.json"
_CONFIG_FILE     = _CONFIG_DIR / "config.yaml"


# ── helpers ───────────────────────────────────────────────────────────────────

def _load_json(path: Path) -> dict:
    if path.exists():
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except Exception as e:
            logger.error(f"MemoryManager: failed to load {path}: {e}")
    return {}


def _save_json(path: Path, data: dict) -> bool:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, indent=2), encoding="utf-8")
        return True
    except Exception as e:
        logger.error(f"MemoryManager: failed to save {path}: {e}")
        return False


def _load_config() -> dict:
    try:
        return yaml.safe_load(_CONFIG_FILE.read_text(encoding="utf-8")) or {}
    except Exception as e:
        logger.error(f"MemoryManager: failed to load config: {e}")
        return {}


def _save_config(data: dict) -> bool:
    try:
        _CONFIG_FILE.write_text(yaml.dump(data, default_flow_style=False, allow_unicode=True), encoding="utf-8")
        return True
    except Exception as e:
        logger.error(f"MemoryManager: failed to save config: {e}")
        return False


def _norm(s: str) -> str:
    return " ".join(s.lower().strip().split())


# ── protocols ─────────────────────────────────────────────────────────────────

def list_protocols(target: str = "") -> str:
    data = _load_json(_PROTOCOLS_FILE)
    if not data:
        return "You have no protocols saved yet."
    if target:
        key = _norm(target)
        steps = data.get(key)
        if steps is None:
            return f"No protocol called '{target}'."
        lines = [f"Protocol '{key}' has {len(steps)} step(s):"]
        for i, s in enumerate(steps, 1):
            params = s.get("parameters", {})
            param_str = ", ".join(f"{k}={v}" for k, v in params.items()) if params else ""
            lines.append(f"  {i}. {s['action']}" + (f" — {param_str}" if param_str else ""))
        return "\n".join(lines)
    names = sorted(data.keys())
    parts = []
    for name in names:
        steps = data[name]
        step_summary = ", ".join(s["action"] for s in steps)
        parts.append(f"'{name}' ({step_summary})")
    return "Your protocols: " + "; ".join(parts) + "."


def delete_protocol(name: str) -> str:
    data = _load_json(_PROTOCOLS_FILE)
    key = _norm(name)
    if key not in data:
        return f"No protocol called '{name}'."
    del data[key]
    _save_json(_PROTOCOLS_FILE, data)
    return f"Protocol '{key}' deleted."


def add_protocol_step(name: str, action: str, params: dict) -> str:
    data = _load_json(_PROTOCOLS_FILE)
    key = _norm(name)
    if key not in data:
        return f"No protocol called '{name}' to add a step to."
    step = {"action": action.upper(), "parameters": params}
    if step in data[key]:
        return f"That step already exists in protocol '{key}'."
    data[key].append(step)
    _save_json(_PROTOCOLS_FILE, data)
    param_str = ", ".join(f"{k}={v}" for k, v in params.items()) if params else ""
    return f"Added step {action}" + (f" ({param_str})" if param_str else "") + f" to protocol '{key}'."


def remove_protocol_step(name: str, step_number: int) -> str:
    """Remove step by 1-based index."""
    data = _load_json(_PROTOCOLS_FILE)
    key = _norm(name)
    if key not in data:
        return f"No protocol called '{name}'."
    steps = data[key]
    idx = step_number - 1
    if idx < 0 or idx >= len(steps):
        return f"Protocol '{key}' only has {len(steps)} step(s). Step {step_number} doesn't exist."
    removed = steps.pop(idx)
    _save_json(_PROTOCOLS_FILE, data)
    return f"Removed step {step_number} ({removed['action']}) from protocol '{key}'."


def rename_protocol(old_name: str, new_name: str) -> str:
    data = _load_json(_PROTOCOLS_FILE)
    old_key = _norm(old_name)
    new_key = _norm(new_name)
    if old_key not in data:
        return f"No protocol called '{old_name}'."
    if new_key in data:
        return f"A protocol called '{new_name}' already exists."
    data[new_key] = data.pop(old_key)
    _save_json(_PROTOCOLS_FILE, data)
    return f"Renamed protocol '{old_key}' to '{new_key}'."


# ── locations ─────────────────────────────────────────────────────────────────

def list_locations(target: str = "") -> str:
    data = _load_json(_LOCATIONS_FILE)
    if not data:
        return "I haven't learned any folder locations yet."
    if target:
        key = _norm(target)
        path = data.get(key)
        if path is None:
            return f"I don't have a saved location for '{target}'."
        return f"'{key}' is at {path}."
    entries = sorted(data.items())
    parts = [f"'{k}' → {v}" for k, v in entries]
    return "Learned locations: " + "; ".join(parts) + "."


def delete_location(name: str) -> str:
    data = _load_json(_LOCATIONS_FILE)
    key = _norm(name)
    if key not in data:
        return f"I don't have a saved location for '{name}'."
    del data[key]
    _save_json(_LOCATIONS_FILE, data)
    return f"Forgotten location '{key}'."


def update_location(name: str, new_path: str) -> str:
    """
    Update a learned location. Resolves spoken destinations like 'desktop',
    'C drive', etc. If the folder name can be appended to a known alias,
    the full path is computed automatically.
    e.g. name='internship', new_path='desktop' → C:/Users/user/Desktop/internship
    """
    from pathlib import Path as _Path

    _ALIASES = {
        "desktop":   _Path.home() / "Desktop",
        "documents": _Path.home() / "Documents",
        "downloads": _Path.home() / "Downloads",
        "pictures":  _Path.home() / "Pictures",
        "music":     _Path.home() / "Music",
        "videos":    _Path.home() / "Videos",
        "home":      _Path.home(),
    }

    key = _norm(name)
    dest = new_path.strip()
    dest_lower = dest.lower().rstrip("/\\")

    # If destination is a known alias, append the folder name to get the full path
    if dest_lower in _ALIASES:
        resolved = str(_ALIASES[dest_lower] / name)
    # If it already looks like an absolute path, use as-is
    elif re.match(r'^[a-zA-Z]:[/\\]', dest):
        resolved = dest
    # Drive-letter shorthand: "C drive", "D drive"
    elif re.match(r'^[a-zA-Z]\s+drive$', dest, re.IGNORECASE):
        drive = dest[0].upper()
        resolved = f"{drive}:/{name}"
    else:
        # Unknown destination — store the raw value, user may have typed a full path
        resolved = dest

    data = _load_json(_LOCATIONS_FILE)
    old_path = data.get(key, "not previously saved")
    data[key] = resolved
    _save_json(_LOCATIONS_FILE, data)
    return f"Noted. Updated '{key}' location to {resolved}."


# ── apps ──────────────────────────────────────────────────────────────────────

def list_apps(target: str = "") -> str:
    data = _load_json(_APPS_FILE)
    if not data:
        return "I haven't learned any custom app paths yet."
    if target:
        key = _norm(target)
        path = data.get(key)
        if path is None:
            return f"I don't have a saved path for '{target}'."
        return f"'{key}' is at {path}."
    entries = sorted(data.items())
    parts = [f"'{k}' → {v}" for k, v in entries]
    return "Learned apps: " + "; ".join(parts) + "."


def delete_app(name: str) -> str:
    data = _load_json(_APPS_FILE)
    key = _norm(name)
    if key not in data:
        return f"I don't have a saved path for app '{name}'."
    del data[key]
    _save_json(_APPS_FILE, data)
    # Also remove from live registry
    try:
        from system_control.apps import _CUSTOM_REGISTRY
        _CUSTOM_REGISTRY.pop(key, None)
    except Exception:
        pass
    return f"Forgotten app '{key}'."


def update_app(name: str, new_path: str) -> str:
    data = _load_json(_APPS_FILE)
    key = _norm(name)
    data[key] = new_path
    _save_json(_APPS_FILE, data)
    try:
        from system_control.apps import register_custom_apps
        register_custom_apps(data)
    except Exception:
        pass
    return f"Updated app '{key}' to {new_path}."


# ── profile ───────────────────────────────────────────────────────────────────

def show_profile() -> str:
    cfg = _load_config()
    p = cfg.get("user_profile", {})
    if not p:
        return "No user profile set."
    lines = [f"Name: {p.get('name', '—')}",
             f"Title: {p.get('title', '—')}",
             f"Role: {p.get('role', '—')}"]
    prefs = p.get("preferences", [])
    if prefs:
        lines.append("Preferences:")
        for i, pref in enumerate(prefs, 1):
            lines.append(f"  {i}. {pref}")
    return "\n".join(lines)


def set_profile_field(field: str, value: str) -> str:
    """Set name, title, or role in user_profile."""
    field = field.lower().strip()
    allowed = {"name", "title", "role"}
    if field not in allowed:
        return f"I can only update: {', '.join(sorted(allowed))}."
    cfg = _load_config()
    cfg.setdefault("user_profile", {})[field] = value
    if _save_config(cfg):
        return f"Updated your {field} to '{value}'."
    return "Couldn't save the config file."


def add_preference(pref: str) -> str:
    cfg = _load_config()
    cfg.setdefault("user_profile", {}).setdefault("preferences", [])
    prefs: list = cfg["user_profile"]["preferences"]
    prefs.append(pref)
    if _save_config(cfg):
        return f"Added preference: '{pref}'."
    return "Couldn't save the config file."


def remove_preference(identifier: str) -> str:
    """Remove by 1-based index number or substring match."""
    cfg = _load_config()
    prefs: list = cfg.get("user_profile", {}).get("preferences", [])
    if not prefs:
        return "You have no preferences saved."
    # Try numeric index first
    if identifier.strip().isdigit():
        idx = int(identifier.strip()) - 1
        if idx < 0 or idx >= len(prefs):
            return f"No preference at position {identifier}."
        removed = prefs.pop(idx)
        _save_config(cfg)
        return f"Removed preference: '{removed}'."
    # Try substring match
    lower = identifier.lower()
    matches = [(i, p) for i, p in enumerate(prefs) if lower in p.lower()]
    if not matches:
        return f"No preference matching '{identifier}'."
    if len(matches) > 1:
        listed = "\n".join(f"  {i+1}. {p}" for i, p in matches)
        return f"Multiple matches — which one did you mean?\n{listed}"
    idx, removed = matches[0]
    prefs.pop(idx)
    _save_config(cfg)
    return f"Removed preference: '{removed}'."


def apply_personality_change(field_or_pref: str, value: str,
                             llm=None) -> str:
    """
    Apply a casual personality/tone change:
      - If field_or_pref is a known profile field (name/title/role), set it directly.
      - Otherwise treat it as a new preference string to append.
    Then hot-reload the LLM system context if an LLMManager is provided.

    Args:
        field_or_pref: "title", "name", "role", or a free-form pref string like "be concise"
        value:         New value (used when field_or_pref is a known field)
        llm:           LLMManager instance to reload, or None
    """
    known_fields = {"name", "title", "role"}
    field = field_or_pref.lower().strip()

    if field in known_fields:
        result = set_profile_field(field, value)
    else:
        # Treat as a new preference — combine field_or_pref + value into one sentence
        pref_text = f"{field_or_pref} {value}".strip() if value else field_or_pref
        result = add_preference(pref_text)

    # Hot-reload LLM context so change takes effect immediately
    if llm is not None:
        try:
            from config.settings import load_config
            cfg = load_config()
            llm.reload_profile(cfg.user_profile)
        except Exception as e:
            logger.warning(f"LLM reload after personality change failed: {e}")

    return result


def list_preferences() -> str:
    cfg = _load_config()
    prefs = cfg.get("user_profile", {}).get("preferences", [])
    if not prefs:
        return "You have no preferences set."
    lines = ["Your preferences:"]
    for i, p in enumerate(prefs, 1):
        lines.append(f"  {i}. {p}")
    return "\n".join(lines)


# ── dispatcher ────────────────────────────────────────────────────────────────

def handle(store: str, op: str, target: str = "", value: str = "",
           extra: dict | None = None) -> str:
    """
    Central dispatch for all memory operations.

    Args:
        store:  "protocols" | "locations" | "apps" | "profile"
        op:     "list" | "show" | "delete" | "forget" | "add" | "remove" |
                "edit" | "rename" | "set" | "update"
        target: The name/key being operated on (e.g. protocol name, pref number)
        value:  New value for edit/set/update/add ops
        extra:  Extra structured data (e.g. {"step_number": 2} for step removal)

    Returns:
        Human-readable result string (for TTS + terminal).
    """
    store = _norm(store)
    op    = _norm(op)
    extra = extra or {}

    # ── protocols ──────────────────────────────────────────────────────────────
    if store in ("protocol", "protocols"):
        if op in ("list", "show", "what", "describe"):
            return list_protocols(target)
        if op in ("delete", "remove", "forget"):
            return delete_protocol(target)
        if op in ("rename",):
            return rename_protocol(target, value)
        if op in ("add step", "add a step", "add"):
            # value expected: "ACTION key=val key=val"
            action, params = _parse_step_value(value)
            return add_protocol_step(target, action, params)
        if op in ("remove step", "delete step"):
            num_str = extra.get("step_number", value).strip()
            if num_str.isdigit():
                return remove_protocol_step(target, int(num_str))
            return "Tell me which step number to remove."
        return f"I don't know how to '{op}' a protocol."

    # ── locations ──────────────────────────────────────────────────────────────
    if store in ("location", "locations", "folder", "folders", "path", "paths"):
        if op in ("list", "show", "what", "all"):
            return list_locations(target)
        if op in ("delete", "remove", "forget"):
            return delete_location(target)
        if op in ("update", "set", "edit", "change", "move", "moved"):
            return update_location(target, value)
        return f"I don't know how to '{op}' a location."

    # ── apps ───────────────────────────────────────────────────────────────────
    if store in ("app", "apps", "application", "applications"):
        if op in ("list", "show", "what", "all"):
            return list_apps(target)
        if op in ("delete", "remove", "forget"):
            return delete_app(target)
        if op in ("update", "set", "edit", "change"):
            return update_app(target, value)
        return f"I don't know how to '{op}' an app."

    # ── profile ────────────────────────────────────────────────────────────────
    if store in ("profile", "me", "user", "preferences", "preference", "prefs"):
        if op in ("list", "show", "what", "all", "describe", "tell me"):
            if "pref" in store:
                return list_preferences()
            return show_profile()
        if op in ("add", "add preference", "add pref"):
            return add_preference(value or target)
        if op in ("remove", "delete", "forget"):
            return remove_preference(target or value)
        if op in ("set", "update", "change", "edit"):
            return set_profile_field(target, value)
        return f"I don't know how to '{op}' the profile."

    return f"I don't recognise memory store '{store}'."


def _parse_step_value(value: str) -> tuple[str, dict]:
    """
    Parse a step description like "OPEN_APP app=spotify" or "open spotify".
    Returns (ACTION_NAME, {param_dict}).
    """
    parts = value.strip().split()
    if not parts:
        return ("UNKNOWN", {})
    action = parts[0].upper()
    params = {}
    for p in parts[1:]:
        if "=" in p:
            k, _, v = p.partition("=")
            params[k.strip()] = v.strip()
        else:
            # positional — best-effort guess at common param names
            if action == "OPEN_APP":
                params["app"] = p
            elif action in ("OPEN_FOLDER", "OPEN_IN_VSCODE", "OPEN_FILE"):
                params["path"] = p
            elif action in ("SEARCH_GOOGLE", "OPEN_YOUTUBE"):
                params["query"] = params.get("query", "") + " " + p
    for k in params:
        params[k] = params[k].strip()
    return action, params
