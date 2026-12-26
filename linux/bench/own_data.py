"""Give a benchmark its own copy of NOVA's data, so the user's is never touched."""

import atexit
import os
import shutil
import tempfile
from pathlib import Path


def use_copy() -> Path:
    """Copy data/ to a temporary folder and point NOVA at it. Call before importing NOVA."""
    real = Path(__file__).resolve().parent.parent / "data"
    home = Path(tempfile.mkdtemp(prefix="nova-data-"))
    shutil.copytree(real, home / "data", ignore=shutil.ignore_patterns("logs", ".fuse_hidden*"))
    os.environ["NOVA_DATA"] = str(home / "data")
    atexit.register(shutil.rmtree, home, ignore_errors=True)
    return home / "data"
