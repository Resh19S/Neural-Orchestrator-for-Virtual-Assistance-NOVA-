"""NOVA loads, and every action the brain may return is described to it and handled."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))


def test_nova_builds_and_new_actions_are_wired():
    import main
    from core import llm_manager
    assert main.build(confirm=lambda p: False)
    source = (ROOT / "core/commander.py").read_text(encoding="utf-8")
    for action in ("APP_HISTORY", "SYSTEM_HEALTH"):
        assert action in llm_manager.VALID_ACTIONS and action in llm_manager.INTENT_SYSTEM
        assert f'action == "{action}"' in source
