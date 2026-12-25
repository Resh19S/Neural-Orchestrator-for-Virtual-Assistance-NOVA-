"""
File Manager (Linux)
Create, delete, move, open, and list files and folders.

Security: every path is resolved (symlinks and ".." included) and must lie
inside $HOME or a configured extra root (the Windows drive at /mnt/windows).
System folders and secret folders such as ~/.ssh are always refused.
Windows-style paths ("C:/projects", "projects in C drive") map to /mnt/windows.
"""

import os
import shutil
import logging
from pathlib import Path
from typing import List, Optional

logger = logging.getLogger(__name__)

WINDOWS_ROOT = Path("/mnt/windows")
_PROTECTED_HOME = (".ssh", ".gnupg", ".local/share/keyrings", ".config/nova", ".local/share/nova/bin")


def _load_fs_policy() -> tuple[list[Path], list[Path]]:
    """(allowed roots, forbidden prefixes) from config.yaml, with safe defaults."""
    allowed, forbidden = [Path.home()], [Path(p) for p in ("/etc", "/usr", "/boot", "/proc", "/sys", "/dev", "/root")]
    try:
        from config.settings import load_config
        fm = load_config().file_manager
        allowed += [Path(r) for r in fm.extra_roots]
        forbidden = [Path(p) for p in fm.forbidden_paths] or forbidden
    except Exception as e:
        logger.warning(f"⚠️  file policy defaults used: {e}")
    forbidden += [Path.home() / d for d in _PROTECTED_HOME]
    return [Path(os.path.realpath(a)) for a in allowed], [Path(os.path.realpath(f)) for f in forbidden]


_ALLOWED_ROOTS, _FORBIDDEN_PREFIXES = _load_fs_policy()


def _xdg(kind: str, fallback: str) -> Path:
    try:
        import subprocess
        out = subprocess.run(["xdg-user-dir", kind], capture_output=True, text=True, timeout=3).stdout.strip()
        if out and out != str(Path.home()):
            return Path(out)
    except Exception:
        pass
    return Path.home() / fallback


# Map common spoken location names to actual paths
_LOCATION_ALIASES = {
    "desktop":   _xdg("DESKTOP", "Desktop"),
    "documents": _xdg("DOCUMENTS", "Documents"),
    "downloads": _xdg("DOWNLOAD", "Downloads"),
    "pictures":  _xdg("PICTURES", "Pictures"),
    "music":     _xdg("MUSIC", "Music"),
    "videos":    _xdg("VIDEOS", "Videos"),
    "home":      Path.home(),
    "windows":   WINDOWS_ROOT,
    "c drive":   WINDOWS_ROOT,
    "windows drive": WINDOWS_ROOT,
}


def windows_to_linux(path_str: str) -> str:
    """'C:/projects' or 'C:\\projects' -> '/mnt/windows/projects'; other paths unchanged."""
    import re
    m = re.match(r"^\s*[cC]:[/\\]?(.*)$", path_str)
    if m:
        return str(WINDOWS_ROOT / m.group(1).replace("\\", "/"))
    return path_str


def _within(path: Path, root: Path) -> bool:
    return path == root or root in path.parents


def _resolve_location_alias(path_str: str) -> str:
    """
    Replace spoken location names with actual paths.
    e.g. "notes.txt on desktop" → "C:/Users/user/Desktop/notes.txt"
         "desktop"               → "C:/Users/user/Desktop"
         "projects in C drive"   → "C:/projects"
         "projects on D drive"   → "D:/projects"
    """
    import re
    lower = path_str.lower().strip()

    # Handle "X in/on <letter> drive" — e.g. "projects folder in C drive"
    drive_match = re.search(
        r'\b(?:in|on)\s+(?:the\s+)?([a-z])\s+drive\b', lower
    )
    if drive_match and drive_match.group(1).upper() != "C":
        return path_str
    if drive_match:
        drive_letter = drive_match.group(1).upper()
        # Strip the drive phrase and any filler words to get the folder name
        folder_part = re.sub(
            r'\b(?:in|on)\s+(?:the\s+)?[a-z]\s+drive\b', '', lower,
            flags=re.IGNORECASE
        ).strip().rstrip(".,!?;:")
        # Also strip trailing "folder" word if present
        folder_part = re.sub(r'\s+folder$', '', folder_part, flags=re.IGNORECASE).strip()
        return str(WINDOWS_ROOT / folder_part) if folder_part else str(WINDOWS_ROOT)

    # Handle "X on/in/at <location alias>" pattern
    for prep in [" on ", " in ", " at ", " to "]:
        if prep in lower:
            parts = lower.split(prep, 1)
            filename = path_str.split(prep, 1)[0].strip()
            location_key = parts[1].strip().rstrip(".,!?;:")
            if location_key in _LOCATION_ALIASES:
                return str(_LOCATION_ALIASES[location_key] / filename)

    # Handle bare location name
    if lower in _LOCATION_ALIASES:
        return str(_LOCATION_ALIASES[lower])

    return path_str


def _validate_path(path_str: str) -> Path:
    """
    Resolve path and verify it's not inside a protected directory.

    Relative paths are resolved against the user's home directory.
    Symlinks are fully resolved before checking.

    Args:
        path_str: Raw path string from user command.

    Returns:
        Resolved, validated Path object.

    Raises:
        ValueError: If path_str is empty.
        PermissionError: If path is inside a forbidden directory.
    """
    if not path_str or not path_str.strip():
        raise ValueError("Path cannot be empty")

    # Resolve location aliases first, then Windows drive paths
    path_str = windows_to_linux(_resolve_location_alias(path_str))

    p = Path(path_str).expanduser()
    if not p.is_absolute():
        p = Path.home() / p

    # Resolve to catch symlink traversal — use strict=False so non-existent paths work
    try:
        p = p.resolve()
    except Exception:
        p = Path(os.path.abspath(str(p)))

    for forbidden in _FORBIDDEN_PREFIXES:
        if _within(p, forbidden):
            raise PermissionError(f"Operation not allowed in protected directory: {forbidden}")
    if not any(_within(p, root) for root in _ALLOWED_ROOTS):
        raise PermissionError(f"{p} is outside home and the Windows drive")
    if p in _ALLOWED_ROOTS and p != WINDOWS_ROOT:
        pass  # opening/listing a root is fine; deleting one is refused in delete_file_or_folder

    return p


def create_folder(path_str: str) -> bool:
    """
    Create a directory (and all parents).

    Args:
        path_str: Path to create (supports location aliases like "desktop").

    Returns:
        True on success, False on failure.
    """
    try:
        path = _validate_path(path_str)
        path.mkdir(parents=True, exist_ok=True)
        logger.info(f"Created folder: {path}")
        return True
    except PermissionError as e:
        logger.error(f"Permission denied: {e}")
        return False
    except Exception as e:
        logger.error(f"Failed to create folder '{path_str}': {e}")
        return False


def create_file(path_str: str, content: str = "") -> bool:
    """
    Create an empty file (or with optional content).
    Parent directories are created automatically.

    Args:
        path_str: Path to the new file.
        content: Optional initial content.

    Returns:
        True on success, False on failure.
    """
    try:
        path = _validate_path(path_str)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        logger.info(f"Created file: {path}")
        return True
    except PermissionError as e:
        logger.error(f"Permission denied: {e}")
        return False
    except Exception as e:
        logger.error(f"Failed to create file '{path_str}': {e}")
        return False


def delete_file_or_folder(path_str: str) -> bool:
    """
    Move a file or directory to the Trash.
    Confirmation is handled by commander.py before this is called.

    Args:
        path_str: Path to delete.

    Returns:
        True on success, False on failure.
    """
    try:
        path = _validate_path(path_str)

        if not path.exists():
            logger.warning(f"Path does not exist: {path}")
            return False
        if path in _ALLOWED_ROOTS or path in _LOCATION_ALIASES.values():
            logger.error(f"❌ refusing to delete a top-level folder: {path}")
            return False

        # Trash, never a permanent delete: a misheard name must stay recoverable
        import subprocess
        r = subprocess.run(["gio", "trash", "--", str(path)], capture_output=True, text=True, timeout=60)
        if r.returncode != 0:
            logger.error(f"❌ could not move to Trash: {path}: {r.stderr.strip()}")
            return False
        logger.info(f"✅ moved to Trash: {path}")
        return True

    except PermissionError as e:
        logger.error(f"Permission denied deleting '{path_str}': {e}")
        return False
    except Exception as e:
        logger.error(f"Failed to delete '{path_str}': {e}")
        return False


def move_file(src_str: str, dst_str: str) -> bool:
    """
    Move or rename a file or directory.

    Args:
        src_str: Source path.
        dst_str: Destination path.

    Returns:
        True on success, False on failure.
    """
    try:
        src = _validate_path(src_str)
        dst = _validate_path(dst_str)

        if not src.exists():
            logger.error(f"Source does not exist: {src}")
            return False

        shutil.move(str(src), str(dst))
        logger.info(f"Moved: {src} → {dst}")
        return True

    except PermissionError as e:
        logger.error(f"Permission denied moving file: {e}")
        return False
    except Exception as e:
        logger.error(f"Failed to move '{src_str}' → '{dst_str}': {e}")
        return False


def find_file(name: str, max_depth: int = 4) -> Optional[Path]:
    """
    Find a file by bare name ("resume.pdf") in the usual places: Desktop,
    Downloads, Documents, then the rest of home and the Windows drive.
    Case-insensitive; a name without extension matches any extension.
    """
    want = name.strip().lower()
    if not want or "/" in want:
        return None
    roots = [_LOCATION_ALIASES.get(k) for k in ("desktop", "downloads", "documents")]
    roots += [Path.home()] + [r for r in _ALLOWED_ROOTS if r != Path.home()]
    seen: set = set()
    for root in roots:
        if not root or root in seen or not root.is_dir():
            continue
        seen.add(root)
        for d in _walk_dirs(root, max_depth):
            try:
                for f in d.iterdir():
                    fl = f.name.lower()
                    if f.is_file() and (fl == want or ("." not in want and f.stem.lower() == want)):
                        return f
            except (PermissionError, OSError):
                continue
    return None


def open_file(path_str: str) -> bool:
    """
    Open a file with its default application.

    Args:
        path_str: Path to the file to open.

    Returns:
        True on success, False on failure.
    """
    try:
        path = _validate_path(path_str)

        if not path.exists():
            found = find_file(path_str)
            if found is None:
                logger.error(f"File not found: {path}")
                return False
            path = _validate_path(str(found))

        import subprocess
        subprocess.Popen(["gio", "open", str(path)], stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True)
        logger.info(f"Opened file: {path}")
        return True

    except PermissionError as e:
        logger.error(f"Permission denied opening file: {e}")
        return False
    except Exception as e:
        logger.error(f"Failed to open '{path_str}': {e}")
        return False


def list_files(directory: str, pattern: str = "*") -> List[str]:
    """
    List files matching a glob pattern in a directory.

    Args:
        directory: Directory to search in.
        pattern: Glob pattern (default "*" = all files).

    Returns:
        List of matching file paths as strings. Empty list on error.
    """
    try:
        path = _validate_path(directory)

        if not path.is_dir():
            logger.warning(f"Not a directory: {path}")
            return []

        all_items = list(path.glob(pattern))
        # Separate files and folders so callers can label them correctly
        matches = [str(p) for p in all_items]
        logger.info(f"Found {len(matches)} items in {path} matching '{pattern}'")
        return matches

    except PermissionError as e:
        logger.error(f"Permission denied listing files: {e}")
        return []
    except Exception as e:
        logger.error(f"Failed to list files in '{directory}': {e}")
        return []


def find_folder(name: str) -> Optional[Path]:
    """
    Search for a folder by name, with optional parent hint.

    Supports spoken patterns like:
      "src inside NOVA"          → find NOVA first, then src within it
      "assets in my project"     → find project first, then assets within it
      "config within downloads"  → search downloads for config

    Without a parent hint, searches home (depth 3) then the Windows drive (depth 2).

    Args:
        name: Folder name, optionally with "inside/in/within X" parent hint.

    Returns:
        Resolved Path if found, None otherwise.
    """
    import re

    # Detect parent hint: "X inside/in/within/under Y"
    parent_match = re.search(
        r'\b(?:inside|within|under)\s+(?:my\s+)?(.+)$', name, re.IGNORECASE
    )
    # Also handle "X in Y" but only when Y isn't a drive or location alias
    if not parent_match:
        in_match = re.search(r'\bin\s+(?:my\s+)?(.+)$', name, re.IGNORECASE)
        if in_match:
            candidate = in_match.group(1).strip().lower().rstrip(".,!?;:")
            # Only treat as parent hint if not a known alias or drive letter
            if candidate not in _LOCATION_ALIASES and not re.match(r'^[a-z]:?/?$|^[a-z] drive$', candidate):
                parent_match = in_match

    # Also handle slash-separated "child/parent" or "child inside parent"
    slash_match = re.match(r'^(.+?)\s*/\s*(.+)$', name.strip())
    if slash_match and not parent_match:
        # Gemini sent "internship/projects" style — treat right side as parent
        child_name_s = slash_match.group(1).strip()
        parent_name_s = slash_match.group(2).strip()
        parent_path = find_folder(parent_name_s)
        if parent_path:
            result = _find_in(child_name_s.lower(), parent_path)
            if result:
                return result
        # Fall through to broad search

    if parent_match:
        child_name = re.split(
            r'\b(?:inside|within|under|in)\b', name, maxsplit=1, flags=re.IGNORECASE
        )[0].strip().rstrip(".,!?;:")
        parent_name = parent_match.group(1).strip().rstrip(".,!?;:")

        # Find the parent folder first
        parent_path = find_folder(parent_name)
        if parent_path:
            # Search within parent at unlimited depth
            result = _find_in(child_name.lower(), parent_path)
            if result:
                return result
        # Parent not found — fall through to broad search for child name only

    name_lower = name.strip().lower()
    # Strip trailing "folder" word if Gemini included it
    name_lower = re.sub(r'\s+folder$', '', name_lower).strip()

    # Stage 1: direct root check — catches /mnt/windows/game or ~/game instantly
    for base in (WINDOWS_ROOT, Path.home()):
        candidate = _match_child(base, name_lower)
        if candidate:
            return candidate

    # Stage 2: Known project/user roots — fast, targeted (depth 3 max)
    _project_roots = [
        Path.home() / "projects",
        WINDOWS_ROOT / "projects",
        _LOCATION_ALIASES["documents"],
        _LOCATION_ALIASES["desktop"],
        _LOCATION_ALIASES["downloads"],
        Path.home() / "dev",
        Path.home() / "code",
        Path.home() / "repos",
        WINDOWS_ROOT / "games",
        WINDOWS_ROOT / "game",
        WINDOWS_ROOT / "Old Laptop Backup",
    ]
    for root in _project_roots:
        if root.exists():
            result = _find_in(name_lower, root, max_depth=3)
            if result:
                return result

    # Stage 3: Broader home + C:\ scan with strict depth limits
    search_roots = [
        (Path.home(), 3),
        (WINDOWS_ROOT, 2),
    ]
    for root, max_depth in search_roots:
        try:
            for folder in _walk_dirs(root, max_depth):
                if folder.name.lower() == name_lower:
                    return folder
        except Exception:
            continue

    return None


_SKIP_DIRS = {"windows", "program files", "program files (x86)", "programdata", "$recycle.bin",
              "system volume information", "node_modules", ".git", "appdata", "__pycache__", ".venv", "venv"}


def _match_child(base: Path, name_lower: str) -> Optional[Path]:
    """Direct child of base named name_lower (case-insensitive), if it is a folder."""
    try:
        for entry in base.iterdir():
            if entry.name.lower() == name_lower and entry.is_dir():
                return entry
    except OSError:
        pass
    return None


def _find_in(name_lower: str, root: Path, max_depth: int = 5) -> Optional[Path]:
    """Recursively search root for a directory named name_lower (case-insensitive)."""
    if max_depth <= 0:
        return None
    try:
        for entry in root.iterdir():
            if not entry.is_dir() or entry.name.lower() in _SKIP_DIRS:
                continue
            if entry.name.lower() == name_lower:
                return entry
            result = _find_in(name_lower, entry, max_depth - 1)
            if result:
                return result
    except PermissionError:
        pass
    except Exception:
        pass
    return None


def _walk_dirs(root: Path, max_depth: int):
    """Yield all subdirectories under root up to max_depth levels deep."""
    try:
        for entry in root.iterdir():
            if entry.is_dir() and not entry.name.startswith(".") and entry.name.lower() not in _SKIP_DIRS:
                yield entry
                if max_depth > 1:
                    yield from _walk_dirs(entry, max_depth - 1)
    except PermissionError:
        pass
    except Exception:
        pass


def open_folder(path_str: str) -> bool:
    """
    Open a directory in the file manager (Nautilus).

    Args:
        path_str: Path to the folder (supports location aliases like "downloads").

    Returns:
        True on success, False on failure.
    """
    import subprocess
    try:
        path = _validate_path(path_str)

        if not path.exists():
            logger.error(f"Folder not found: {path}")
            return False

        if not path.is_dir():
            logger.error(f"Path is not a directory: {path}")
            return False

        subprocess.Popen(["gio", "open", str(path)], stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True)
        logger.info(f"Opened folder in Files: {path}")
        return True

    except PermissionError as e:
        logger.error(f"Permission denied opening folder: {e}")
        return False
    except Exception as e:
        logger.error(f"Failed to open folder '{path_str}': {e}")
        return False


def get_path_display(path_str: str) -> str:
    """
    Return a human-friendly display version of a resolved path.
    Replaces home directory with ~ for readability.
    """
    try:
        resolved = _validate_path(path_str)
        home = Path.home()
        try:
            return "~/" + str(resolved.relative_to(home))
        except ValueError:
            try:
                return "C drive/" + str(resolved.relative_to(WINDOWS_ROOT))
            except ValueError:
                return str(resolved)
    except Exception:
        return path_str


if __name__ == "__main__":
    test_folder = "Desktop/nova_test"
    print(f"Creating folder: {test_folder}")
    success = create_folder(test_folder)
    print(f"Result: {'ok' if success else 'failed'}")

    test_file = "Desktop/nova_test/hello.txt"
    print(f"\nCreating file: {test_file}")
    success = create_file(test_file, "Hello from NOVA!")
    print(f"Result: {'ok' if success else 'failed'}")
