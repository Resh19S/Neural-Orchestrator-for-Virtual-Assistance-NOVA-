"""
Leave NOVA's data/ folder as it was after a test.

The user's protocols, habits and memories live there, so the folder is never emptied:
files are copied back over it one by one, and only files the test added are removed.
If copying back fails, the copy is kept and its place is printed.
"""

import shutil
import tempfile
from contextlib import contextmanager
from pathlib import Path


@contextmanager
def keep_data(data: Path):
    """with keep_data(folder): anything may change inside; afterwards it is as before."""
    backup = Path(tempfile.mkdtemp(prefix="nova-data-")) / "data"
    shutil.copytree(data, backup)
    try:
        yield
    finally:
        try:
            shutil.copytree(backup, data, dirs_exist_ok=True)
        except (OSError, shutil.Error):
            print(f"❌ Could not put NOVA's data back. The copy is safe in {backup}")
            raise
        for p in data.rglob("*"):
            if p.is_file() and not (backup / p.relative_to(data)).exists():
                try:
                    p.unlink()
                except OSError:
                    pass        # a log file still open; harmless
        shutil.rmtree(backup.parent, ignore_errors=True)
