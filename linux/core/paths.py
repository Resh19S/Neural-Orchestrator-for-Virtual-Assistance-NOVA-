"""
Where NOVA keeps what it learned: protocols, workspaces, habits, memories, logs.

The one place that names the folder. Tests and benchmarks set NOVA_DATA to a copy
before importing anything, so they cannot reach the user's real data.
"""

import os
from pathlib import Path

REAL_DATA = Path(__file__).resolve().parent.parent / "data"
DATA = Path(os.environ["NOVA_DATA"]).resolve() if os.environ.get("NOVA_DATA") else REAL_DATA
