"""Undo journal.

Two mechanisms, chosen per action:
  * btrfs read-only snapshot of the subvolume holding the target paths, then a
    per-path reflink restore (cheap, and does not roll back unrelated changes);
  * a recorded inverse command (e.g. move back) for actions a snapshot cannot
    cover or does not need.

Commands are built here and run through an injected runner, so this module is
testable without btrfs or root. Privileged commands get `priv_prefix`
(default `sudo -n`, which needs a sudoers rule for `btrfs subvolume snapshot`).
"""

import json
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from nova_linux.risk import resolve_path
from nova_linux.types import Action

Runner = Callable[[list[str]], int]


@dataclass
class UndoEntry:
    id: str
    action: str
    kind: str                       # 'snapshot' | 'inverse'
    data: dict


class UndoJournal:
    def __init__(self, runner: Runner, home: Optional[Path] = None,
                 state_file: Optional[Path] = None, priv_prefix: Optional[list[str]] = None):
        self.run = runner
        self.home = Path(os.path.realpath(home or Path.home()))
        self.state_file = state_file or self.home / ".local/state/nova/undo.jsonl"
        self.snap_root = self.home / ".nova-snapshots"
        self.priv = ["sudo", "-n"] if priv_prefix is None else priv_prefix

    # -- recording ----------------------------------------------------------
    def prepare(self, action: Action) -> Optional[UndoEntry]:
        """Call BEFORE a non-SAFE action. Returns the entry that was journaled, if any."""
        p = action.params
        eid = f"{int(time.time() * 1000)}"
        if action.name in ("delete", "write_file") or (action.name == "move_file" and _exists(p.get("dst"), self.home)):
            paths = [str(resolve_path(str(p[k]), self.home)) for k in ("path", "src", "dst") if p.get(k)]
            snap = self.snap_root / eid
            rc = self.run(self.priv + ["btrfs", "subvolume", "snapshot", "-r", str(self.home), str(snap)])
            if rc != 0:
                raise RuntimeError("snapshot failed; refusing to run a risky step without undo")
            entry = UndoEntry(eid, action.name, "snapshot", {"snapshot": str(snap), "paths": paths})
        elif action.name == "move_file":
            entry = UndoEntry(eid, action.name, "inverse", {
                "cmd": ["mv", "--no-clobber", str(resolve_path(str(p["dst"]), self.home)),
                        str(resolve_path(str(p["src"]), self.home))]})
        elif action.name in ("create_folder", "create_file"):
            entry = UndoEntry(eid, action.name, "inverse", {
                "cmd": ["gio", "trash", str(resolve_path(str(p["path"]), self.home))]})
        else:
            return None
        self._append(entry)
        return entry

    # -- undoing --------------------------------------------------------------
    def undo_last(self) -> Optional[UndoEntry]:
        entries = self._load()
        if not entries:
            return None
        entry = entries[-1]
        if entry.kind == "inverse":
            ok = self.run(entry.data["cmd"]) == 0
        else:
            ok = all(self._restore(entry.data["snapshot"], p) for p in entry.data["paths"])
        if not ok:
            raise RuntimeError(f"undo of {entry.action} failed; entry kept")
        self._save(entries[:-1])
        return entry

    def _restore(self, snapshot: str, path: str) -> bool:
        rel = Path(path).relative_to(self.home)
        src = Path(snapshot) / rel
        dst = Path(path)
        if src.is_dir():  # copy contents into dst so an existing dst is not nested
            return self.run(["mkdir", "-p", str(dst)]) == 0 and \
                self.run(["cp", "-a", "--reflink=auto", f"{src}/.", str(dst)]) == 0
        return self.run(["mkdir", "-p", str(dst.parent)]) == 0 and \
            self.run(["cp", "-a", "--reflink=auto", str(src), str(dst)]) == 0

    # -- storage ------------------------------------------------------------
    def _append(self, e: UndoEntry) -> None:
        self.state_file.parent.mkdir(parents=True, exist_ok=True)
        with open(self.state_file, "a") as f:
            f.write(json.dumps(e.__dict__) + "\n")

    def _load(self) -> list[UndoEntry]:
        if not self.state_file.exists():
            return []
        return [UndoEntry(**json.loads(line)) for line in self.state_file.read_text().splitlines() if line.strip()]

    def _save(self, entries: list[UndoEntry]) -> None:
        self.state_file.write_text("".join(json.dumps(e.__dict__) + "\n" for e in entries))


def _exists(raw: Optional[str], home: Path) -> bool:
    return bool(raw) and resolve_path(str(raw), home).exists()
