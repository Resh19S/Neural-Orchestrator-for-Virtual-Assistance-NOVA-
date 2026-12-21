import pytest

from nova_linux.router.patterns import match, parse_number
from nova_linux.router.router import Router
from nova_linux.types import Action


@pytest.mark.parametrize("text,name,params", [
    ("open firefox", "open_app", {"app": "firefox"}),
    ("Nova, could you please launch the calculator?", "open_app", {"app": "calculator"}),
    ("close spotify", "close_app", {"app": "spotify"}),
    ("set volume to fifty", "volume_set", {"level": 50}),
    ("volume 35", "volume_set", {"level": 35}),
    ("set the volume to forty five percent", "volume_set", {"level": 45}),
    ("turn the volume up", "volume_change", {"delta": 10}),
    ("turn down the volume", "volume_change", {"delta": -10}),
    ("mute", "volume_mute", {"muted": True}),
    ("unmute the sound", "volume_mute", {"muted": False}),
    ("pause the music", "media", {"command": "play_pause"}),
    ("next song", "media", {"command": "next"}),
    ("stop the music", "media", {"command": "stop"}),
    ("open the downloads folder", "open_folder", {"name": "downloads"}),
    ("open my games folder", "open_folder", {"name": "games"}),
    ("create a folder called notes on desktop", "create_folder", {"name": "notes", "parent": "desktop"}),
    ("search for python tutorials", "web_search", {"query": "python tutorials"}),
    ("lock the screen", "lock_screen", {}),
    ("thanks", "end_session", {}),
])
def test_pattern_matches(text, name, params):
    a = match(text)
    assert a is not None, text
    assert (a.name, a.params) == (name, params)


@pytest.mark.parametrize("text", [
    "volume up", "what is the capital of france", "close the window", "volume banana",
    "set volume to 500", "", "turn it up",
])
def test_falls_through(text):
    a = match(text)
    # 'volume up' is a valid volume_change; everything else must fall through.
    if text == "volume up":
        assert a.name == "volume_change"
    else:
        assert a is None


def test_parse_number():
    assert parse_number("a hundred") == 100
    assert parse_number("twenty-one") == 21
    assert parse_number("eleven") == 11
    assert parse_number("forty ten") is None


def test_router_tier_order_and_failure_isolation():
    def boom(_): raise RuntimeError("model down")
    sem = lambda t: Action("open_app", {"app": "x"})
    r = Router([("pattern", match), ("broken", boom), ("semantic", sem)])
    assert r.route("mute").source == "pattern"
    assert r.route("something odd").source == "semantic"
    assert Router().route("something odd") is None
