"""Convert NOVA's Windows data files for Linux NOVA.

Usage (from linux/):  python3 tools/migrate_windows_data.py [WINDOWS_DATA_DIR]

- learned_locations: C:\\... becomes /mnt/windows/...; standard user folders
  (downloads, documents, ...) point to the Linux ones, and the Windows copies
  are kept as "windows <name>". Entries whose folder does not exist are dropped.
- learned_apps: Windows .exe paths are dropped; Linux finds apps from their
  .desktop entries, so most need no entry.
- workspaces: empty leftovers are dropped.
- Everything else is copied as is.
Prints every change. Never touches the Windows files.
"""

import json
import os
import shutil
import sys
from pathlib import Path

WIN_ROOT = Path("/mnt/windows")
HOME = Path.home()
USER_DIRS = {"desktop": "DESKTOP", "documents": "DOCUMENTS", "downloads": "DOWNLOAD",
             "downlaods": "DOWNLOAD", "pictures": "PICTURES", "music": "MUSIC", "videos": "VIDEOS"}
COPY_AS_IS = ["protocols.json", "quick_urls.json", "session_memory.json", "context_graph.json",
              "search_history.json", "usage_history.json", "hud_prefs.json"]


def xdg_dir(kind: str) -> Path:
    """Linux user folder for an XDG kind such as DOWNLOAD."""
    try:
        import subprocess
        out = subprocess.run(["xdg-user-dir", kind], capture_output=True, text=True, timeout=3).stdout.strip()
        if out:
            return Path(out)
    except Exception:
        pass
    return HOME / kind.capitalize()


def win_to_linux(path: str) -> Path:
    """C:\\a\\b -> /mnt/windows/a/b; other values unchanged."""
    if len(path) > 2 and path[1] == ":" and path[0].upper() == "C":
        return WIN_ROOT / path[3:].replace("\\", "/")
    return Path(path)


def migrate_locations(src: dict) -> dict:
    out = {}
    for name, raw in src.items():
        if name == "it":
            print(f"  drop location '{name}' (saved by an old pronoun bug)")
            continue
        if name in USER_DIRS:
            out[name] = str(xdg_dir(USER_DIRS[name]))
            win = win_to_linux(raw)
            if win.is_dir():
                out.setdefault(f"windows {name.replace('downlaods', 'downloads')}", str(win))
            continue
        p = win_to_linux(raw)
        if p.is_dir():
            out[name] = str(p)
        else:
            print(f"  drop location '{name}': {p} not found")
    return out


def main(src_dir: Path, dst_dir: Path) -> None:
    dst_dir.mkdir(parents=True, exist_ok=True)
    load = lambda f: json.loads((src_dir / f).read_text(encoding="utf-8"))
    save = lambda f, d: (dst_dir / f).write_text(json.dumps(d, indent=2, ensure_ascii=False), encoding="utf-8")

    print("learned_locations.json")
    save("learned_locations.json", migrate_locations(load("learned_locations.json")))

    print("learned_apps.json")
    apps = load("learned_apps.json")
    for name, path in apps.items():
        print(f"  drop app '{name}' ({path}): Linux resolves apps from .desktop entries")
    save("learned_apps.json", {})

    print("workspaces.json")
    ws = {n: w for n, w in load("workspaces.json").items() if any(w.get(k) for k in ("apps", "folders", "urls", "vscode"))}
    for n in set(load("workspaces.json")) - set(ws):
        print(f"  drop empty workspace '{n}'")
    save("workspaces.json", ws)

    for f in COPY_AS_IS:
        if (src_dir / f).exists():
            shutil.copy2(src_dir / f, dst_dir / f)
            print(f"{f} copied")


if __name__ == "__main__":
    src = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("/mnt/windows/projects/NOVA/data")
    main(src, Path(__file__).resolve().parent.parent / "data")
