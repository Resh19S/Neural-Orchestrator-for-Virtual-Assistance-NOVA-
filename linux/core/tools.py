"""
NOVA's building blocks.

A block does one general thing, takes typed arguments and RETURNS what it found, so
the agent (core/agent.py) can use the result in its next step. Abilities come from
combining blocks. Before adding one, check that no combination of these does it.

Each block: name, description for the brain, arguments, function, and a guard that
says whether this exact call is fine, needs a yes, or is forbidden.
"""

import fnmatch
import logging
import os
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Optional

from core import safety
from system_control import file_manager as fm

logger = logging.getLogger(__name__)

TEXT = {"type": "string"}
LINES = {"type": "array", "items": {"type": "string"}, "minItems": 1, "maxItems": 20}
DAYS = {"type": "integer", "minimum": 0, "maximum": 3650}
_SKIP_DIRS = {"node_modules", "__pycache__", "venv", ".venv", "site-packages", "$RECYCLE.BIN"}
_KINDS = {
    "pdf": (".pdf",), "document": (".pdf", ".doc", ".docx", ".odt", ".txt", ".md", ".rtf", ".pptx", ".ppt", ".odp"),
    "image": (".png", ".jpg", ".jpeg", ".webp", ".gif", ".svg", ".bmp"), "video": (".mp4", ".mkv", ".webm", ".mov", ".avi"),
    "audio": (".mp3", ".wav", ".flac", ".ogg", ".m4a", ".opus"), "spreadsheet": (".xlsx", ".xls", ".csv", ".ods"),
    "archive": (".zip", ".tar", ".gz", ".xz", ".7z", ".rar"),
    "code": (".py", ".js", ".ts", ".c", ".cpp", ".java", ".rs", ".go", ".html", ".css", ".ipynb", ".sh"),
}


@dataclass
class ToolResult:
    """What a block hands back: ok, and text the brain reads."""

    ok: bool
    data: str


@dataclass(frozen=True)
class Tool:
    """One building block."""

    name: str
    description: str
    args: dict                          # argument → JSON schema
    fn: Callable[..., ToolResult]
    required: tuple[str, ...] = ()
    guard: Callable[[dict], safety.Verdict] = lambda a: None
    changes: bool = False               # does something, as opposed to only looking
    outside_text: bool = False          # returns text written by others (web, files, screen)

    def schema(self) -> dict:
        return {"type": "object", "properties": self.args, "required": list(self.required),
                "additionalProperties": False}


@dataclass
class Toolbox:
    """The blocks one agent may use."""

    tools: dict[str, Tool] = field(default_factory=dict)

    def describe(self) -> str:
        """One line per block for the prompt."""
        return "\n".join(f"- {t.name}({', '.join(a if a in t.required else a + '?' for a in t.args)}): {t.description}"
                         for t in self.tools.values())

    def run(self, name: str, args: dict) -> ToolResult:
        """Run a block. Never raises."""
        tool = self.tools.get(name)
        if tool is None:
            return ToolResult(False, f"There is no tool called {name}.")
        missing = [a for a in tool.required if args.get(a) in (None, "", [])]
        if missing:
            return ToolResult(False, f"Missing: {', '.join(missing)}.")
        try:
            return tool.fn(**{k: v for k, v in args.items() if k in tool.args and v not in (None, "")})
        except PermissionError as e:
            return ToolResult(False, f"Not allowed: {e}")
        except Exception as e:
            logger.exception(f"❌ tool {name} failed")
            return ToolResult(False, f"{name} failed: {e}")


# ── Files ────────────────────────────────────────────────────────────────────

def _short(p: Path) -> str:
    try:
        return "~/" + str(p.relative_to(Path.home()))
    except ValueError:
        return str(p)


def _ago(ts: float) -> str:
    t, now = datetime.fromtimestamp(ts), datetime.now()
    days = (now.date() - t.date()).days
    when = "today" if days <= 0 else "yesterday" if days == 1 else f"{days} days ago"
    return f"{t:%Y-%m-%d %H:%M} ({when})"


def _place(where: str) -> Optional[Path]:
    """A place in words or a path → an existing folder."""
    from core import location_memory
    where = re.sub(r"^(?:my|the)\s+|\s+(?:folder|directory)$", "", where.strip(), flags=re.I)
    known = location_memory.lookup(where)
    for raw in filter(None, (known, where)):
        try:
            p = fm._validate_path(raw)
            if p.is_dir():
                return p
        except (PermissionError, ValueError):
            continue
    return None if "/" in where else fm.find_folder(where)


def _last_change(folder: Path, budget: int = 400) -> float:
    """Newest change inside a folder. Its own date misses edits in subfolders."""
    newest = folder.stat().st_mtime
    for root, dirs, files in os.walk(folder):
        if len(Path(root).relative_to(folder).parts) >= 3:
            dirs[:] = []
        dirs[:] = [d for d in dirs if d not in _SKIP_DIRS and not d.startswith(".")]
        for f in files:
            budget -= 1
            if budget < 0:
                return newest
            try:
                newest = max(newest, os.stat(os.path.join(root, f)).st_mtime)
            except OSError:
                continue
    return newest


def _matches(name: str, wanted: str) -> bool:
    """Every wanted word (or the wildcard) appears in the name."""
    if any(c in wanted for c in "*?"):
        return fnmatch.fnmatch(name.lower(), wanted.lower())
    norm = lambda s: re.sub(r"[^a-z0-9.]+", " ", s.lower())  # noqa: E731
    return all(w in norm(name) for w in norm(wanted).split())


def find_files(name: str = "", kind: str = "any", where: str = "", changed_within_days: Optional[int] = None,
               unchanged_for_days: Optional[int] = None, sort: str = "newest", limit: int = 15) -> ToolResult:
    """Look for files or folders."""
    if where:
        base = _place(where)
        if base is None:
            return ToolResult(False, f"There is no folder called {where}.")
        roots = [base]
    else:
        roots = [Path.home()]
    depth = 5 if name or kind not in ("any", "folder") or not where else 1
    now, rows = datetime.now(), []
    for base in roots:
        for root, dirs, files in os.walk(base):
            here = Path(root)
            if len(here.relative_to(base).parts) >= depth - 1:
                inner, dirs[:] = list(dirs), []
            else:
                dirs[:] = [d for d in dirs if d not in _SKIP_DIRS and not d.startswith(".")]
                inner = list(dirs)
            names = [(d, True) for d in inner if not d.startswith(".")] if kind in ("any", "folder") else []
            if kind != "folder":
                names += [(f, False) for f in files if not f.startswith(".")
                          and (kind in ("any", "file") or f.lower().endswith(_KINDS.get(kind, ())))]
            for n, is_dir in names:
                if name and not _matches(n, name):
                    continue
                p = here / n
                try:
                    st = p.stat()
                    changed = _last_change(p) if is_dir else st.st_mtime
                except OSError:
                    continue
                age = (now.date() - datetime.fromtimestamp(changed).date()).days
                if changed_within_days is not None and age > changed_within_days:
                    continue
                if unchanged_for_days is not None and age < unchanged_for_days:
                    continue
                rows.append((p, is_dir, st.st_size, changed))
            if len(rows) > 3000:
                break
    key = {"newest": lambda r: -r[3], "oldest": lambda r: r[3], "largest": lambda r: -r[2],
           "name": lambda r: r[0].name.lower()}.get(sort, lambda r: -r[3])
    rows.sort(key=key)
    if not rows:
        return ToolResult(True, "Nothing found.")
    shown = rows[:max(1, min(limit, 40))]
    out = [f"{_short(p)}{'/' if d else ''} | {'folder' if d else f'{size / 1e6:.1f} MB'} | changed {_ago(ts)}"
           for p, d, size, ts in shown]
    return ToolResult(True, f"{len(rows)} found" + (f", first {len(shown)} ({sort})" if len(rows) > len(shown) else "") + ":\n" + "\n".join(out))


def read_file(path: str) -> ToolResult:
    """Text of a file."""
    p = fm._validate_path(path)
    if not p.is_file():
        return ToolResult(False, f"There is no file at {path}. Use find_files to get its exact path.")
    if p.suffix.lower() == ".pdf":
        r = subprocess.run(["pdftotext", "-l", "6", str(p), "-"], capture_output=True, text=True, timeout=30)
        text = r.stdout
    elif p.suffix.lower() in (".docx", ".odt", ".pptx"):
        import zipfile
        with zipfile.ZipFile(p) as z:
            inner = [n for n in z.namelist() if re.search(r"word/document\.xml|^content\.xml|slides/slide\d+\.xml", n)]
            text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", " ".join(z.read(n).decode("utf-8", "ignore") for n in inner)))
    else:
        raw = p.read_bytes()[:20000]
        if b"\0" in raw:
            return ToolResult(False, f"{p.name} is not a text file.")
        text = raw.decode("utf-8", "replace")
    text = text.strip()
    return ToolResult(True, (text[:5000] + ("\n[cut here]" if len(text) > 5000 else "")) or "The file is empty.")


def write_file(path: str, content: str, append: bool = False) -> ToolResult:
    """Write or extend a text file."""
    p = fm._validate_path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    if append and p.is_file():
        old = p.read_text(encoding="utf-8")
        content = old + ("" if old.endswith("\n") or not old else "\n") + content
    p.write_text(content.rstrip("\n") + "\n", encoding="utf-8")
    return ToolResult(True, f"Saved {_short(p)}.")


def make_folder(path: str) -> ToolResult:
    ok = fm.create_folder(path)
    return ToolResult(ok, f"Folder ready: {_short(fm._validate_path(path))}" if ok else "Could not create it.")


def _target(to: str) -> Path:
    """Destination: a known place, else the literal path."""
    return (_place(to) if "/" not in to else None) or fm._validate_path(to)


def move_files(paths: list[str], to: str, copy: bool = False) -> ToolResult:
    """Move, copy or rename."""
    dst, done, bad = _target(to), [], []
    if len(paths) > 1:
        dst.mkdir(parents=True, exist_ok=True)
    for raw in paths:
        src = fm._validate_path(raw)
        if not src.exists():
            bad.append(f"{raw} does not exist")
            continue
        final = dst / src.name if dst.is_dir() else dst
        final.parent.mkdir(parents=True, exist_ok=True)
        if not copy:
            shutil.move(str(src), str(final))
        elif src.is_dir():
            shutil.copytree(src, final)
        else:
            shutil.copy2(src, final)
        done.append(_short(final))
    said = f"{'Copied' if copy else 'Moved'} to: {', '.join(done)}." if done else ""
    return ToolResult(bool(done) and not bad, " ".join(filter(None, [said, "; ".join(bad)])))


def delete(paths: list[str]) -> ToolResult:
    """Move things to the Trash."""
    ok = [p for p in paths if fm.delete_file_or_folder(p)]
    bad = [p for p in paths if p not in ok]
    return ToolResult(not bad, " ".join(filter(None, [f"In the Trash: {', '.join(ok)}." if ok else "",
                                                       f"Could not delete: {', '.join(bad)}." if bad else ""])))


def _guard_paths(action: str) -> Callable[[dict], safety.Verdict]:
    """Safety rules of core/safety.py applied to every path of a call."""
    def guard(a: dict) -> safety.Verdict:
        if action == "MOVE_FILE":
            try:
                to = str(_target(str(a.get("to") or "")))
            except (PermissionError, ValueError):
                to = str(a.get("to") or "")
            calls = [{"src": p, "dst": to} for p in a.get("paths") or []]
        elif action == "DELETE":
            calls = [{"path": p} for p in a.get("paths") or []]
        else:
            if a.get("append"):
                calls = []
                v = safety.check(action, {"path": a.get("path", "")})
                return v if v and v[0] == "block" else None
            calls = [{"path": a.get("path", "")}]
        verdicts = [v for v in (safety.check(action, c) for c in calls) if v]
        block = next((v for v in verdicts if v[0] == "block"), None)
        if block or action != "DELETE":
            return block or (("confirm", " ".join(v[1] for v in verdicts)) if verdicts else None)
        names = [Path(p).name for p in a.get("paths") or []]
        return "confirm", f"Move {len(names)} item{'s' * (len(names) != 1)} to the Trash: {', '.join(names)}?"
    return guard


# ── Apps, computer, web ──────────────────────────────────────────────────────

def _open_one(target: str) -> tuple[bool, str]:
    from core import quick_urls, spell
    from system_control import apps, browser
    t = target.strip()
    url = t if re.match(r"https?://", t) else quick_urls.get_url(t.lower()) or \
        (t if re.fullmatch(r"(?:[\w-]+\.)+(?:com|org|net|in|io|dev|ai|gov|edu|co)(?:/\S*)?", t) else "")
    if url:
        return browser.open_url(url), t
    if "/" not in t:
        app = apps.resolve(t) or apps.resolve(spell.fix_name(("app",), t))
        if app:
            return apps.launch_id(app.id), app.name
    try:
        p = fm._validate_path(t)
    except (PermissionError, ValueError):
        return False, t
    if not p.exists():
        p = _place(t) or (fm.find_file(t) if "/" not in t else None)
    if p is None or not p.exists():
        return False, t
    return (fm.open_folder(str(p)) if p.is_dir() else fm.open_file(str(p))), _short(p)


def open_things(targets: list[str]) -> ToolResult:
    """Open any number of apps, files, folders or links."""
    results = [_open_one(t) for t in targets]
    good, bad = [n for ok, n in results if ok], [n for ok, n in results if not ok]
    return ToolResult(not bad, " ".join(filter(None, [f"Opened {', '.join(good)}." if good else "",
                                                       f"Not found: {', '.join(bad)}." if bad else ""])))


def close_apps(apps: list[str]) -> ToolResult:
    from system_control import apps as app_control
    good = [a for a in apps if app_control.close_app(a)]
    bad = [a for a in apps if a not in good]
    return ToolResult(not bad, " ".join(filter(None, [f"Closed {', '.join(good)}." if good else "",
                                                       f"Not closed (not running, or unsaved work): {', '.join(bad)}." if bad else ""])))


def app_history(when: str = "right now") -> ToolResult:
    """Apps open now or in the past."""
    from core import app_history as ah
    phrase = ah.find_when(when) or when.lower()
    if phrase != "right now" and ah.window(phrase) is None and not phrase.startswith(("before", "last session", "last time")):
        return ToolResult(False, "Use a time like: right now, today, yesterday, last night, 2 hours ago, before the restart, monday.")
    rows = ah.select(phrase)
    if not rows:
        return ToolResult(True, f"No apps were open {phrase}.")
    return ToolResult(True, "\n".join(
        f"{ah.label(s.app_id)} | open for {ah.say_duration(t)} | from {s.start:%a %H:%M} to "
        f"{'now (still open)' if s.end is None else f'{s.end:%a %H:%M}'}" for s, t in rows[:12]))


def system_health() -> ToolResult:
    from core import health
    h = health.read()
    parts = [health.report(t, h) for t in ("battery", "temperature", "memory", "disk")]
    warn = [w for _, w in health.warnings(h)]
    return ToolResult(True, "\n".join(parts + ([f"WARNINGS: {' '.join(warn)}"] if warn else ["No warnings."])))


def set_volume(level: Optional[int] = None, change: Optional[int] = None) -> ToolResult:
    from system_control import windows_control as wc
    now = wc.get_volume()
    if level is None and change is None:
        return ToolResult(True, f"Volume is {now}%.")
    new = max(0, min(100, level if level is not None else (now if now is not None else 50) + change))
    return ToolResult(wc.set_volume(new), f"Volume {now}% → {new}%.")


def clipboard(text: str = "") -> ToolResult:
    from system_control import clipboard as cb
    if text:
        return ToolResult(cb.write_clipboard(text), "Copied to the clipboard.")
    return ToolResult(True, cb.read_clipboard()[:3000] or "The clipboard is empty.")


def web_search(query: str) -> ToolResult:
    from system_control import web_reader
    rows = web_reader.web_search(query, limit=6)
    if not rows:
        return ToolResult(False, "The search returned nothing.")
    return ToolResult(True, "\n".join(f"{r.title} | {r.url} | {r.snippet[:300]}" for r in rows))


def read_page(url: str) -> ToolResult:
    from system_control import web_reader
    text = web_reader.fetch_text(url, max_chars=5000)
    return ToolResult(bool(text), text or "The page could not be read.")


def default_toolbox(read_screen: Optional[Callable[[str], str]] = None,
                    command: Optional[Callable[[str], tuple[bool, str]]] = None) -> Toolbox:
    """
    All blocks. `read_screen(question)` and `command(sentence)` come from the
    commander: the second reaches NOVA's existing one-step commands.
    """
    T = [
        Tool("open", "open any number of apps, files, folders, websites or saved links. targets = names, paths or URLs",
             {"targets": LINES}, open_things, ("targets",), changes=True),
        Tool("close_apps", "close any number of apps by name", {"apps": LINES}, close_apps, ("apps",), changes=True),
        Tool("app_history", "which apps were open at a time, how long, and from when to when. when = 'right now', 'today', "
             "'yesterday', 'last night', '3 hours ago', 'before the restart', 'monday'", {"when": TEXT}, app_history, ("when",)),
        Tool("find_files", "find or list files and folders with size and last change. name = words in the name (leave out to "
             "list a whole place), where = folder like downloads or projects, changed_within_days 0 = today only, "
             "unchanged_for_days = not touched for that long", {
                 "name": TEXT, "kind": {"enum": ["any", "file", "folder", *_KINDS]}, "where": TEXT,
                 "changed_within_days": DAYS, "unchanged_for_days": DAYS,
                 "sort": {"enum": ["newest", "oldest", "largest", "name"]},
                 "limit": {"type": "integer", "minimum": 1, "maximum": 40}}, find_files),
        Tool("read_file", "read the text of a file (text, code, pdf, docx)", {"path": TEXT}, read_file, ("path",), outside_text=True),
        Tool("write_file", "save text to a file. append true adds to the end", {"path": TEXT, "content": TEXT, "append": {"type": "boolean"}},
             write_file, ("path", "content"), _guard_paths("WRITE_FILE"), changes=True),
        Tool("make_folder", "create a folder", {"path": TEXT}, make_folder, ("path",), _guard_paths("CREATE_FOLDER"), changes=True),
        Tool("move_files", "move files or folders into the folder `to`, or rename one by giving its new path. copy true keeps the original",
             {"paths": LINES, "to": TEXT, "copy": {"type": "boolean"}}, move_files, ("paths", "to"), _guard_paths("MOVE_FILE"), changes=True),
        Tool("delete", "move files or folders to the Trash", {"paths": LINES}, delete, ("paths",), _guard_paths("DELETE"), changes=True),
        Tool("web_search", "search the web for current facts, prices, news; returns titles, links and snippets",
             {"query": TEXT}, web_search, ("query",), outside_text=True),
        Tool("read_page", "read the text of a web page", {"url": TEXT}, read_page, ("url",), outside_text=True),
        Tool("system_health", "battery, temperatures, free memory, free disk space, warnings", {}, system_health),
        Tool("set_volume", "set the volume (level 0-100) or shift it (change -100..100)", {
            "level": {"type": "integer", "minimum": 0, "maximum": 100}, "change": {"type": "integer", "minimum": -100, "maximum": 100}},
             set_volume, changes=True),
        Tool("clipboard", "read the clipboard, or copy `text` to it", {"text": TEXT}, clipboard, outside_text=True),
    ]
    if read_screen:
        T.append(Tool("read_screen", "look at the screen and answer a question about it", {"question": TEXT},
                      lambda question: ToolResult(True, read_screen(question)), ("question",), outside_text=True))
    if command:
        T.append(Tool("command", "any other NOVA command as a short sentence: 'take a screenshot', 'lock the computer', "
                      "'run the work protocol', 'play lofi on youtube', 'load my dev workspace', 'remember that ...'",
                      {"sentence": TEXT}, lambda sentence: ToolResult(*command(sentence)), ("sentence",), changes=True))
    return Toolbox({t.name: t for t in T})
