import os
from pathlib import Path

from nova_linux.risk import assess
from nova_linux.types import Action, Risk


def test_default_deny_unknown_action(tmp_path):
    assert assess(Action("run_shell", {"cmd": "ls"}), tmp_path).risk is Risk.BLOCK


def test_safe_and_guarded(tmp_path):
    assert assess(Action("volume_set", {"level": 5}), tmp_path).risk is Risk.SAFE
    d = assess(Action("close_app", {"app": "gedit"}), tmp_path)
    assert d.risk is Risk.SAFE and d.guard


def test_paths_outside_home_blocked(tmp_path):
    for p in ("/etc/passwd", "/usr/bin", "../outside", "/"):
        assert assess(Action("delete", {"path": p}), tmp_path / "home").risk is Risk.BLOCK


def test_dotdot_escape_and_symlink_escape(tmp_path):
    home = tmp_path / "home"; home.mkdir()
    outside = tmp_path / "secret"; outside.mkdir()
    (home / "link").symlink_to(outside)
    assert assess(Action("delete", {"path": "docs/../../secret"}), home).risk is Risk.BLOCK
    assert assess(Action("delete", {"path": "link"}), home).risk is Risk.BLOCK


def test_protected_dirs_and_home_itself(tmp_path):
    home = tmp_path
    assert assess(Action("delete", {"path": "~"}), home).risk is Risk.BLOCK
    assert assess(Action("delete", {"path": str(home)}), home).risk is Risk.BLOCK
    assert assess(Action("write_file", {"path": ".ssh/authorized_keys"}), home).risk is Risk.BLOCK


def test_delete_confirms_create_is_safe_overwrite_confirms(tmp_path):
    (tmp_path / "a.txt").write_text("x")
    assert assess(Action("delete", {"path": "a.txt"}), tmp_path).risk is Risk.CONFIRM
    assert assess(Action("create_folder", {"path": "new"}), tmp_path).risk is Risk.SAFE
    assert assess(Action("move_file", {"src": "b", "dst": "a.txt"}), tmp_path).risk is Risk.CONFIRM
    assert assess(Action("file_action_without_path"), tmp_path).risk is Risk.BLOCK
    assert assess(Action("delete", {}), tmp_path).risk is Risk.BLOCK
