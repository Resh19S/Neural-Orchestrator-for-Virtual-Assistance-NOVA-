"""Habits, system health and the safety gate (no journal, sensors or real files touched)."""
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from core import app_history as ah, habits, health, protocol_manager, safety  # noqa: E402
from system_control import file_manager as fm  # noqa: E402

A, B, C = "app.Alpha", "app.Beta", "app.Gamma"
NOON = datetime(2026, 12, 25, 12, 0)


def day(back: int, *apps: str, hour: int = 12) -> list[ah.AppSession]:
    t = NOON.replace(hour=hour) - timedelta(days=back)
    return [ah.AppSession(a, t + timedelta(minutes=i), t + timedelta(hours=1)) for i, a in enumerate(apps)]


@pytest.fixture(autouse=True)
def own_files(tmp_path, monkeypatch):
    monkeypatch.setattr(habits, "_FILE", tmp_path / "habits.json")
    monkeypatch.setattr(protocol_manager, "_PROTOCOLS_FILE", tmp_path / "protocols.json")


# ── Habits ──────────────────────────────────────────────────────────────────

def test_noticed_after_four_days_not_three():
    three = [s for d in (1, 2, 3) for s in day(d, A, B, C)]
    assert habits.find_habits(three, NOON) == []
    h, = habits.find_habits(three + day(4, A, B, C), NOON)
    assert (h.apps, h.clock(), h.days) == ((A, B, C), "noon", 4)


def test_one_off_apps_and_scattered_times_are_not_habits():
    data = [s for d in (1, 2, 3, 4) for s in day(d, A, B)] + day(2, C)
    assert habits.find_habits(data, NOON)[0].apps == (A, B)
    assert habits.find_habits([s for d in (1, 2, 3, 4) for s in day(d, A, B, hour=d * 5)], NOON) == []


def test_agree_then_offered_next_day_at_that_hour_only():
    data = [s for d in (1, 2, 3, 4) for s in day(d, A, B, C)]
    offer = habits.suggestion(NOON, data)
    assert offer["kind"] == "create"
    habits.mark_offered(offer, NOON)
    assert habits.accept(offer) == "midday"
    assert habits.suggestion(NOON, data) is None                      # not twice in a day
    tomorrow = NOON + timedelta(days=1)
    assert habits.suggestion(tomorrow, data)["kind"] == "run"
    assert habits.suggestion(tomorrow + timedelta(hours=6), data) is None


def test_no_is_respected_and_ignored_offers_stop():
    data = [s for d in (1, 2, 3, 4) for s in day(d, A, B)]
    offer = habits.suggestion(NOON, data)
    habits.mark_offered(offer, NOON)
    habits.answered(offer, False)
    assert habits.suggestion(NOON + timedelta(days=1), data) is None
    habits.accept(offer)
    run = {**offer, "kind": "run"}
    for _ in range(habits.MAX_SKIPS):
        assert habits.suggestion(NOON + timedelta(days=1), data)
        habits.answered(run, False)
    assert habits.suggestion(NOON + timedelta(days=1), data) is None


def test_existing_protocol_is_never_overwritten():
    protocol_manager.save("work", [{"action": "LOCK", "parameters": {}}])
    offer = habits.suggestion(NOON, [s for d in (1, 2, 3, 4) for s in day(d, A, B)])
    assert habits.accept(offer, "work") == "midday"
    assert protocol_manager.get("work")[0]["action"] == "LOCK"


# ── Health ──────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("text,topic", [
    ("how's my battery", "battery"), ("how hot is my laptop", "temperature"), ("gpu temp", "temperature"),
    ("why is my laptop so slow", "slow"), ("how much storage do i have left", "disk"), ("system health", "all"),
    ("is my laptop ok?", "all"), ("how much ram is free", "memory"),
    ("how hot is mars", None), ("search for battery replacement cost", None), ("open system monitor", None),
    ("how is my project doing", None), ("remember my battery is weak", None),
])
def test_health_questions(text, topic):
    assert health.parse_query(text) == topic


def test_warnings():
    ok = health.Health(battery=80, cpu_c=60, gpu_c=76, gpu_limit_c=105, disks={"main drive": (30, 100)})
    assert health.warnings(ok) == []
    bad = health.Health(battery=9, cpu_c=97, gpu_c=99, gpu_limit_c=100, ram_free=40, disks={"main drive": (97, 3)})
    assert [k for k, _ in health.warnings(bad)] == ["gpu", "battery critical", "cpu", "disk main drive"]
    assert health.warnings(health.Health(battery=9, charging=True)) == []


def test_watcher_tells_once_per_half_hour():
    said = []
    w = health.Watcher(said.append, lambda: health.Health(battery=15))
    w.check(0), w.check(60), w.check(health.REPEAT_S + 1)
    assert len(said) == 2
    quiet = health.Watcher(said.append, lambda: health.Health(battery=15), greeted=True)
    assert quiet.check() == []


# ── Safety ──────────────────────────────────────────────────────────────────

@pytest.fixture
def home(tmp_path, monkeypatch):
    h = (tmp_path / "home").resolve()
    h.mkdir()
    monkeypatch.setattr(Path, "home", lambda: h)
    monkeypatch.setattr(fm, "_ALLOWED_ROOTS", [h])
    monkeypatch.setattr(fm, "_FORBIDDEN_PREFIXES", [Path("/etc")])
    monkeypatch.setattr(fm, "_LOCATION_ALIASES", {"downloads": h / "Downloads"})
    (h / "Downloads").mkdir()
    return h


def test_keys_login_files_and_system_paths_are_blocked(home):
    for p in (home / ".ssh/authorized_keys", home / ".bashrc", home / ".config/autostart/x.desktop", "/etc/passwd"):
        assert safety.check("WRITE_FILE", {"path": str(p), "content": "x"})[0] == "block"
    assert safety.check("MOVE_FILE", {"src": str(home / "Downloads"), "dst": str(home / "x")})[0] == "block"


def test_overwriting_asks_new_files_do_not(home):
    (home / "notes.txt").write_text("important")
    (home / "Downloads/notes.txt").write_text("other")
    assert safety.check("CREATE_FILE", {"path": str(home / "notes.txt")})[0] == "confirm"
    assert safety.check("CREATE_FILE", {"path": str(home / "new.txt")}) is None
    assert safety.check("MOVE_FILE", {"src": str(home / "notes.txt"), "dst": str(home / "Downloads")})[0] == "confirm"


def test_deleting_saved_things_asks():
    assert safety.check("MEMORY_OP", {"store": "protocols", "op": "delete", "target": "work"})[0] == "confirm"
    assert safety.check("WORKSPACE_OP", {"op": "list"}) is None
    assert safety.check("OPEN_APP", {"app": "opera"}) is None
