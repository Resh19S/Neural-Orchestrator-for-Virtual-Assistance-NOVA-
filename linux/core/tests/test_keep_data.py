"""Tests must never lose the user's saved data."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from bench.keep_data import keep_data  # noqa: E402


def test_data_comes_back_even_with_an_open_log_and_a_crash(tmp_path):
    data = tmp_path / "data"
    (data / "logs").mkdir(parents=True)
    (data / "protocols.json").write_text("mine")
    (data / "habits.json").write_text("mine too")
    with open(data / "logs/nova.log", "w") as log, pytest.raises(RuntimeError):
        with keep_data(data):
            log.write("open during the test")
            (data / "protocols.json").write_text("changed")
            (data / "habits.json").unlink()
            (data / "new.json").write_text("junk")
            raise RuntimeError
    assert (data / "protocols.json").read_text() == "mine"
    assert (data / "habits.json").read_text() == "mine too"
    assert not (data / "new.json").exists()
