"""
File Manager
Create, delete, move, open, and list files and folders.

Security: All paths are validated against a forbidden-paths list before
any operation. Symlinks are resolved to prevent traversal attacks.
"""

import os
import shutil
import logging
from pathlib import Path
from typing import List, Optional

logger = logging.getLogger(__name__)

# Resolved forbidden path prefixes — set at module load
_FORBIDDEN_PREFIXES: List[Path] = [
    Path("C:/Windows").resolve(),
    Path("C:/Program Files").resolve(),
    Path("C:/Program Files (x86)").resolve(),
]

# Map common spoken location names to actual paths
_LOCATION_ALIASES = {
    "desktop":   Path.home() / "Desktop",
    "documents": Path.home() / "Documents",
    "downloads": Path.home() / "Downloads",
    "pictures":  Path.home() / "Pictures",
    "music":     Path.home() / "Music",
    "videos":    Path.home() / "Videos",
    "home":      Path.home(),
}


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
    if drive_match:
        drive_letter = drive_match.group(1).upper()
        # Strip the drive phrase and any filler words to get the folder name
        folder_part = re.sub(
            r'\b(?:in|on)\s+(?:the\s+)?[a-z]\s+drive\b', '', lower,
            flags=re.IGNORECASE
        ).strip().rstrip(".,!?;:")
        # Also strip trailing "folder" word if present
        folder_part = re.sub(r'\s+folder$', '', folder_part, flags=re.IGNORECASE).strip()
        if folder_part:
            return f"{drive_letter}:/{folder_part}"
        return f"{drive_letter}:/"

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

    # Resolve location aliases first
    path_str = _resolve_location_alias(path_str)

    p = Path(path_str).expanduser()
    if not p.is_absolute():
        p = Path.home() / p

    # Resolve to catch symlink traversal — use strict=False so non-existent paths work
    try:
        p = p.resolve()
    except Exception:
        p = Path(os.path.abspath(str(p)))

    for forbidden in _FORBIDDEN_PREFIXES:
        if str(p).startswith(str(forbidden)):
            raise PermissionError(f"Operation not allowed in protected directory: {forbidden}")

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
    Delete a file or directory.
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

        if path.is_file():
            path.unlink()
            logger.info(f"Deleted file: {path}")
        elif path.is_dir():
            shutil.rmtree(path)
            logger.info(f"Deleted folder: {path}")
        else:
            logger.warning(f"Unknown file type at: {path}")
            return False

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
            logger.error(f"File not found: {path}")
            return False

        os.startfile(str(path))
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

    Without a parent hint, searches home (depth 3) then C:\\ (depth 2).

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
            if candidate not in _LOCATION_ALIASES and not re.match(r'^[a-z]:?/?$', candidate):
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

    # Stage 1: Direct drive root check — catches C:\game, D:\game instantly (<1ms)
    import string
    for drive in string.ascii_uppercase:
        candidate = Path(f"{drive}:/{name_lower}")
        if candidate.exists() and candidate.is_dir():
            return candidate

    # Stage 2: Known project/user roots — fast, targeted (depth 3 max)
    _project_roots = [
        Path.home() / "projects",
        Path("C:/projects"),
        Path.home() / "Documents",
        Path.home() / "Desktop",
        Path.home() / "Downloads",
        Path.home() / "dev",
        Path.home() / "code",
        Path.home() / "repos",
        Path.home() / "workspace",
        Path("C:/games"),
        Path("C:/game"),
        Path("D:/projects"),
        Path("D:/games"),
    ]
    for root in _project_roots:
        if root.exists():
            result = _find_in(name_lower, root, max_depth=3)
            if result:
                return result

    # Stage 3: Broader home + C:\ scan with strict depth limits
    search_roots = [
        (Path.home(), 3),
        (Path("C:/"), 2),
    ]
    for root, max_depth in search_roots:
        try:
            for folder in _walk_dirs(root, max_depth):
                if folder.name.lower() == name_lower:
                    return folder
        except Exception:
            continue

    return None


def _find_in(name_lower: str, root: Path, max_depth: int = 5) -> Optional[Path]:
    """Recursively search root for a directory named name_lower (case-insensitive)."""
    if max_depth <= 0:
        return None
    try:
        for entry in root.iterdir():
            if not entry.is_dir():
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
            if entry.is_dir() and not entry.name.startswith("."):
                yield entry
                if max_depth > 1:
                    yield from _walk_dirs(entry, max_depth - 1)
    except PermissionError:
        pass
    except Exception:
        pass


def open_folder(path_str: str) -> bool:
    """
    Open a directory in Windows Explorer.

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

        subprocess.Popen(["explorer.exe", str(path)])
        logger.info(f"Opened folder in Explorer: {path}")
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
            return "~/" + str(resolved.relative_to(home)).replace("\\", "/")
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
