"""All tests run on a copy of NOVA's data. The run fails if the real folder changed anyway."""

import hashlib
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from bench.own_data import use_copy  # noqa: E402

REAL = Path(__file__).resolve().parent / "data"
use_copy()      # before any test imports NOVA


def _state() -> dict:
    return {p.name: hashlib.sha1(p.read_bytes()).hexdigest() for p in REAL.glob("*.json")}


def pytest_sessionstart(session):
    session.config.real_data = _state()


def pytest_sessionfinish(session, exitstatus):
    changed = {k for k, v in session.config.real_data.items() ^ _state().items()}
    if changed and not os.popen("pgrep -f linux/main.py").read().strip():   # NOVA itself may be running
        print(f"\n❌ tests changed the user's real data: {', '.join(sorted(changed))}")
        session.exitstatus = 1
