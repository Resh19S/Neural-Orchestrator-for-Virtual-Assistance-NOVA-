import json
import pytest

from nova_linux.undo.journal import UndoJournal
from nova_linux.types import Action


class Rec:
    def __init__(self, rc=0): self.calls, self.rc = [], rc
    def __call__(self, cmd): self.calls.append(cmd); return self.rc


def test_delete_takes_readonly_snapshot_then_reflink_restores(tmp_path):
    (tmp_path / "docs").mkdir(); (tmp_path / "docs/a.txt").write_text("x")
    r = Rec(); j = UndoJournal(r, home=tmp_path, priv_prefix=["sudo", "-n"])
    e = j.prepare(Action("delete", {"path": "docs/a.txt"}))
    assert e.kind == "snapshot"
    assert r.calls[0][:6] == ["sudo", "-n", "btrfs", "subvolume", "snapshot", "-r"]
    assert r.calls[0][6] == str(tmp_path)
    r.calls.clear()
    assert j.undo_last().id == e.id
    assert r.calls[-1][:3] == ["cp", "-a", "--reflink=auto"]
    assert j.undo_last() is None  # entry consumed


def test_snapshot_failure_refuses_risky_step(tmp_path):
    (tmp_path / "a").write_text("x")
    j = UndoJournal(Rec(rc=1), home=tmp_path)
    with pytest.raises(RuntimeError):
        j.prepare(Action("delete", {"path": "a"}))
    assert not (tmp_path / ".local/state/nova/undo.jsonl").exists()


def test_move_and_create_use_inverse_commands(tmp_path):
    r = Rec(); j = UndoJournal(r, home=tmp_path)
    j.prepare(Action("move_file", {"src": "a", "dst": "b"}))
    j.undo_last()
    assert r.calls[-1][:2] == ["mv", "--no-clobber"] and r.calls[-1][2].endswith("/b")
    j.prepare(Action("create_folder", {"path": "new"}))
    j.undo_last()
    assert r.calls[-1][:2] == ["gio", "trash"]


def test_failed_undo_keeps_entry(tmp_path):
    ok = Rec(); j = UndoJournal(ok, home=tmp_path)
    j.prepare(Action("create_folder", {"path": "n"}))
    j.run = Rec(rc=1)
    with pytest.raises(RuntimeError):
        j.undo_last()
    j.run = ok
    assert j.undo_last() is not None
