"""
Does NOVA understand loose follow-ups? Whole conversations with the real brain in a
fake world: a copy of the data with fixed contents, and nothing that can touch the system.

    python3 linux/bench/context.py dev          # may be tuned against
    python3 linux/bench/context.py unseen       # written before the prompt, which was once worded close to it
    python3 linux/bench/context.py fresh        # written after the prompt was final: only for scoring, never tune
    ... dev 1/2                                 # first half, to run two halves side by side

Only the last sentence is scored: exactly the expected effects, no others.
ASK = a question back and no effect. TALK(word) = an answer with that word and no effect.
"""
import json
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from bench.own_data import use_copy  # noqa: E402

DATA = use_copy()       # before anything of NOVA is imported

WORKSPACES = {
    "chill": {"apps": ["discord", "vlc"], "folders": [], "urls": ["youtube"], "vscode": []},
    "dev": {"apps": ["chrome", "discord"], "folders": [], "urls": [], "vscode": ["nova"]},
    "gaming": {"apps": ["steam", "discord"], "folders": ["games"], "urls": [], "vscode": []},
    "internship": {"apps": ["chrome"], "folders": [], "urls": [], "vscode": ["rex"]},
    "research": {"apps": ["chrome"], "folders": [], "urls": ["perplexity"], "vscode": []}}
_OPEN = {"action": "OPEN_APP", "parameters": {"app": "discord"}}
PROTOCOLS = {n: [_OPEN] for n in ("dev", "focus", "morning", "rest", "work")}
ASK, W, P = "ASK", "workspace", "protocol"


def TALK(word: str = "") -> str:
    return "TALK" + word


def gone(kind: str, *names: str) -> set:
    return {("delete", kind, n) for n in names}


LW, LP = "list my workspaces", "list my protocols"
DEV = [
    ([LW, "chill can go"], gone(W, "chill")),
    ([LW, "i don't need the gaming one anymore"], gone(W, "gaming")),
    ([LW, "delete internship workspace", "nah chill can go too and that gaming one"], gone(W, "chill", "gaming")),
    ([LP, "get rid of rest"], gone(P, "rest")),
    ([LP, "the morning one is useless, throw it out"], gone(P, "morning")),
    ([LW, "delete chill workspace", "wait no bring that back"], {("add", W, "chill")}),
    ([LP, "delete the rest protocol", "undo that"], {("add", P, "rest")}),
    ([LW, "delete chill workspace", "do the same to research"], gone(W, "research")),
    ([LW, "load the first one"], {("load", W, "chill")}),
    ([LP, "run the last one"], {("run", P, "work")}),
    ([LW, "fire up the one for games"], {("load", W, "gaming")}),
    (["open discord", "actually close it"], {("close", "discord")}),
    (["open discord", "never mind that, i meant opera"], {("open", "opera")}),
    (["close opera", "oops, i still needed that"], {("open", "opera")}),
    (["open discord", "open opera", "shut both of them"], {("close", "discord"), ("close", "opera")}),
    (["open discord", "open opera", "close the first one"], {("close", "discord")}),
    (["open discord", "open opera", "not that one, close the other one"], {("close", "discord")}),
    (["set volume to 30", "a bit more"], {("volume", (31, 60))}),
    (["set volume to 30", "hmm put it back how it was"], {("volume", (50, 50))}),
    (["set volume to 80", "that's way too much"], {("volume", (0, 79))}),
    (["make it louder", "again"], {("volume", (61, 80))}),
    (["open discord", "same with vs code"], {("open", "vs code")}),
    (["delete dev"], ASK),
    ([LW, "get rid of the other one"], ASK),
    ([LW, "what's in the gaming one"], TALK("steam")),
    ([LW, "which of those opens steam"], TALK("gaming")),
    ([LW, "ok thanks"], TALK()),
    ([LW, "delete chill workspace", "did that work"], TALK()),
    (["what is the capital of france", "and what about japan"], TALK("tokyo")),
    ([LP, "run the work one"], {("run", P, "work")}),
    (["search for cheap mechanical keyboards", "now on youtube"], {("youtube", "keyboard")}),
    ([LW, LP, "ditch the dev one"], gone(P, "dev")),
]
UNSEEN = [
    ([LW, "yeah research has to go"], gone(W, "research")),
    ([LP, "i'm done with focus, bin it"], gone(P, "focus")),
    ([LW, "clean out chill and internship please"], gone(W, "chill", "internship")),
    ([LW, "delete gaming workspace", "hang on, i want it back"], {("add", W, "gaming")}),
    ([LP, "delete the morning protocol", "that was a mistake"], {("add", P, "morning")}),
    ([LP, "delete the morning protocol", "rest too while you're at it"], gone(P, "rest")),
    ([LW, "set me up with the second one"], {("load", W, "dev")}),
    ([LP, "kick off the morning one"], {("run", P, "morning")}),
    (["open opera", "hmm get it off my screen for good"], {("close", "opera")}),
    (["open opera", "wrong one, i wanted discord"], {("open", "discord")}),
    (["close discord", "actually i was still using it"], {("open", "discord")}),
    (["open opera", "open discord", "kill the browser"], {("close", "opera")}),
    (["open vs code", "open opera", "open discord", "close everything you just opened"],
     {("close", "vs code"), ("close", "opera"), ("close", "discord")}),
    (["set volume to 20", "can barely hear, bump it"], {("volume", (21, 70))}),
    (["set volume to 70", "go back to what it was before"], {("volume", (50, 50))}),
    (["make it quieter", "once more"], {("volume", (20, 39))}),
    ([LW, "scrap that thing"], ASK),
    ([LW, LP, "who made you"], TALK()),
    ([LP, "how many are there"], TALK("5|five")),
    ([LW, "does chill have youtube in it"], TALK("yes")),
    (["who wrote hamlet", "when was he born"], TALK("1564")),
    ([LW, "delete chill workspace", "is it really gone"], TALK()),
    (["open discord", "and the browser as well"], {("open", "browser")}),
    ([LW, "delete chill workspace", "now the one with perplexity in it"], gone(W, "research")),
]

FRESH = [
    ([LW, "chill is dead to me"], gone(W, "chill")),
    ([LW, "i never touch research, lose it"], gone(W, "research")),
    ([LP, "focus and rest are both pointless now"], gone(P, "focus", "rest")),
    ([LW, "delete dev workspace", "ah crap, i needed that"], {("add", W, "dev")}),
    ([LP, "delete the work protocol", "can you reverse that"], {("add", P, "work")}),
    ([LW, "delete research workspace", "delete chill workspace", "bring the first one back"], {("add", W, "research")}),
    (["open discord", "ok that's enough of it"], {("close", "discord")}),
    (["close discord", "hm, put it up again"], {("open", "discord")}),
    (["open opera", "open discord", "leave discord, the other can close"], {("close", "opera")}),
    (["open discord", "open vs code", "discord can go"], {("close", "discord")}),
    (["open opera", "and discord while you're there"], {("open", "discord")}),
    (["set volume to 40", "my ears, lower"], {("volume", (0, 39))}),
    (["set volume to 40", "little more juice"], {("volume", (41, 70))}),
    (["set volume to 90", "no no go back"], {("volume", (50, 50))}),
    ([LW, "third one please"], {("load", W, "gaming")}),
    ([LW, "the one with steam, start it"], {("load", W, "gaming")}),
    ([LP, "start my morning"], {("run", P, "morning")}),
    ([LW, "which one has vlc"], TALK("chill")),
    ([LP, "remove one of them"], ASK),
    ([LW, "delete gaming workspace", "what did you just do"], TALK("gaming")),
    (["what is the tallest mountain", "how high is it"], TALK("8")),
    (["what is the capital of spain", "open opera", "how many people live there"], TALK("million")),
    (["search for rtx 5070 price", "look that up on youtube instead"], {("youtube", "5070")}),
    ([LW, "lol nice"], TALK()),
]


class World:
    """Stands in for the laptop. Every effect is written down, none is real."""

    def __init__(self):
        self.effects: list[tuple] = []
        self.volume = 50
        self.asked: list[str] = []

    def app(self, name: str) -> str:
        n = name.lower().strip()
        return "vs code" if n in ("vscode", "code", "visual studio code", "vs code") else "opera" if n.startswith("opera") or n == "browser" else n

    def do(self, *effect) -> bool:
        self.effects.append(tuple(effect))
        return True

    def install(self, cm) -> None:
        """Replace everything that acts."""
        def refuse(*a, **k):
            raise RuntimeError(f"the test tried to run a program: {a[:1]}")
        a, b, f, w, c, r = cm.apps, cm.browser, cm.file_manager, cm.windows_control, cm.clipboard_ctrl, cm.web_reader
        a.open_app = lambda n: self.do("open", self.app(n))
        a.launch_id = lambda i: self.do("open", self.app(i.split(".")[-1]))
        a.close_app = lambda n: self.do("close", self.app(n))
        a.open_in_vscode = lambda p: self.do("vscode", Path(p).name.lower())
        b.open_url = lambda u: self.do("url", u)
        b.search_google = lambda q: self.do("search", q.lower())
        b.search_images = lambda q: self.do("images", q.lower())
        b.open_youtube = lambda q=None: self.do("youtube", (q or "").lower())
        cm._first_youtube_video = lambda q: ""
        for name in ("create_folder", "create_file", "delete_file_or_folder", "move_file", "open_file", "open_folder"):
            setattr(f, name, lambda *x, _n=name, **k: self.do(_n, *[Path(str(i)).name.lower() for i in x]))
        w.get_volume = lambda: self.volume
        w.set_volume = lambda n: (setattr(self, "volume", n), self.do("volume", n))[1]
        for name in ("set_mute", "take_screenshot", "lock_computer", "shutdown", "restart", "minimize_all",
                     "maximize_window", "focus_window_by_title"):
            setattr(w, name, lambda *x, _n=name, **k: self.do(_n, *x))
        c.write_clipboard = lambda t: self.do("copy", t)
        c.clear_clipboard = lambda: self.do("clear clipboard")
        c.paste_to_window = lambda *x: self.do("paste")
        r.web_search = lambda *x, **k: []
        subprocess.Popen = refuse


def saved() -> set:
    """Workspaces and protocols on disk (of the copy)."""
    return {(k, n) for k, f in ((W, "workspaces.json"), (P, "protocols.json")) for n in json.loads((DATA / f).read_text())}


def matches(expected, effects: set, reply: str, asked: list) -> bool:
    """Exactly what was expected happened."""
    if expected == ASK:
        return not effects and "?" in reply
    if isinstance(expected, str):
        return not effects and any(w in reply.lower() for w in expected[4:].lower().split("|")) and bool(reply) and "haven't done anything" not in reply
    if len(effects) != len(expected):
        return False

    def same(want: tuple, got: tuple) -> bool:
        if want[0] != got[0]:
            return False
        if want[0] == "volume":
            return want[1][0] <= got[1] <= want[1][1]
        if want == ("open", "browser"):
            return got[1] in ("browser", "opera", "chrome", "web browser", "default browser")
        return want == got or (want[0] in ("youtube", "search") and want[1] in got[1])
    return all(any(same(x, g) for g in effects) for x in expected)


def main() -> int:
    import logging
    logging.basicConfig(level=logging.CRITICAL)
    which = sys.argv[1] if len(sys.argv) > 1 else "dev"
    cases = {"dev": DEV, "unseen": UNSEEN, "fresh": FRESH}[which]
    if len(sys.argv) > 2:
        part, of = map(int, sys.argv[2].split("/"))
        cases = cases[part - 1::of]
    import main as nova
    from core import commander as cm
    cm.Commander._habit_offer = lambda self: ""
    passed, times = 0, []
    for talk, expected in cases:
        (DATA / "workspaces.json").write_text(json.dumps(WORKSPACES))
        (DATA / "protocols.json").write_text(json.dumps(PROTOCOLS))
        world = World()
        c = nova.build(confirm=lambda q: world.asked.append(q) or True)
        world.install(cm)
        c._do_workspace_load = lambda n: (world.do("load", W, n), cm.CommandResult(True, f"Workspace '{n}' loaded"))[1]
        c._do_execute_protocol = lambda n: (world.do("run", P, n), cm.CommandResult(True, f"Protocol executed: {n}"))[1]
        for t in talk[:-1]:
            c.handle(t)
        before, world.effects, world.asked = saved(), [], []
        t0 = time.time()
        r = c.handle(talk[-1])
        times.append(time.time() - t0)
        after, reply = saved(), r.speech_text or r.message
        effects = set(world.effects) | {("delete", *x) for x in before - after} | {("add", *x) for x in after - before}
        ok = matches(expected, effects, reply, world.asked)
        passed += ok
        print(f"{'✅' if ok else '❌'} {times[-1]:5.1f}s  {' | '.join(talk)}")
        if not ok:
            print(f"          wanted {expected}\n          got    {effects or '-'}   {reply[:150]!r}")
        sys.stdout.flush()
    times.sort()
    print(f"\n{which}: {passed}/{len(cases)} understood · median {times[len(times) // 2]:.1f}s · worst {times[-1]:.1f}s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
