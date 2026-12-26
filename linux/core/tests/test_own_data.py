"""No part of NOVA may reach the real data folder during tests."""
import importlib
import re
from pathlib import Path

from core import paths

ROOT = Path(__file__).resolve().parents[2]


def test_every_module_uses_the_copy():
    assert paths.DATA != paths.REAL_DATA
    for f in (ROOT / "core").glob("*.py"):
        m = importlib.import_module(f"core.{f.stem}")
        for name, value in vars(m).items():
            if name != "REAL_DATA" and isinstance(value, (str, Path)) and "\n" not in str(value):
                assert not str(value).startswith(str(paths.REAL_DATA)), f"{f.name}: {name}"


def test_only_paths_py_names_the_folder():
    for f in [*(ROOT / "core").glob("*.py"), ROOT / "main.py", *(ROOT / "hud").glob("*.py"), *(ROOT / "system_control").glob("*.py")]:
        if f.name != "paths.py":
            assert not re.search(r'/ "data"', f.read_text(encoding="utf-8")), f.name


def test_deleting_a_protocol_stays_in_the_copy():
    from core import memory_manager, protocol_manager
    before = (paths.REAL_DATA / "protocols.json").read_bytes()
    protocol_manager.save("throwaway", [])
    assert "deleted" in memory_manager.handle(store="protocols", op="delete", target="throwaway")
    assert (paths.REAL_DATA / "protocols.json").read_bytes() == before
