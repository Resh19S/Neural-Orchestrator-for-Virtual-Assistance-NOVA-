"""
Routing capability test: does NOVA pick the right action for each command?

Runs every command through the real Commander + local Qwen, but replaces
Commander._perform with a recorder, so nothing is executed. It works on a copy
of NOVA's data/ folder, so memories are untouched.

    python3 linux/bench/capabilities.py [-v]
"""
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from bench.own_data import use_copy  # noqa: E402

use_copy()      # before anything of NOVA is imported


def _focus() -> str:
    """The project NOVA last saw the user working on: "the folder I was working in"."""
    from core import context_graph
    return str((context_graph.get_current_focus() or {}).get("project", "")).lower()


# (command, accepted actions, optional param check: (key, substring))
# command may be a list: turns said one after another to the same NOVA; the
# last turn is checked. Action "REPLY" means NOVA answered without acting;
# its check substring is looked for in what NOVA said.
CASES = [
    # apps
    ("open chrome", {"OPEN_APP", "OPEN_URL_SHORTCUT"}, ("app", "chrome")),
    ("launch discord", {"OPEN_APP", "OPEN_URL_SHORTCUT"}, ("app", "discord")),
    ("open the calculator", {"OPEN_APP", "OPEN_URL_SHORTCUT"}, ("app", "calc")),
    ("close steam", {"CLOSE_APP"}, ("app", "steam")),
    ("fire up spotify for me", {"OPEN_APP", "OPEN_URL_SHORTCUT"}, ("app", "spotify")),
    # web
    ("search for best budget gpu 2026", {"SEARCH_GOOGLE", "ANSWER"}, ("query", "gpu")),
    ("google how to install fedora drivers", {"SEARCH_GOOGLE"}, ("query", "fedora")),
    ("play lofi beats on youtube", {"OPEN_YOUTUBE"}, ("query", "lofi")),
    ("open github.com", {"OPEN_URL", "OPEN_URL_SHORTCUT"}, None),
    ("show me pictures of red pandas", {"SEARCH_IMAGES"}, ("query", "panda")),
    ("search amazon for mechanical keyboards", {"OPEN_URL_SEARCH", "SEARCH_GOOGLE"}, ("query", "keyboard")),
    ("what's the latest tech news", {"READ_NEWS"}, None),
    ("give me a news briefing on crypto", {"READ_NEWS"}, ("topic", "crypto")),
    ("research the history of the transistor", {"RESEARCH"}, ("topic", "transistor")),
    # files
    ("create a folder called reports on the desktop", {"CREATE_FOLDER"}, ("path", "reports")),
    ("make a new file named todo.txt in documents", {"CREATE_FILE", "WRITE_FILE"}, ("path", "todo")),
    ("write 'buy milk' to a file called shopping.txt", {"WRITE_FILE"}, ("content", "milk")),
    ("delete the folder old_stuff in downloads", {"DELETE"}, ("path", "old_stuff")),
    ("move notes.txt from desktop to documents", {"MOVE_FILE"}, None),
    ("open my downloads folder", {"OPEN_FOLDER"}, ("path", "download")),
    ("open the nova folder", {"OPEN_FOLDER", "FIND_FOLDER"}, ("path", "nova")),
    ("find the internship folder", {"FIND_FOLDER", "OPEN_FOLDER"}, ("path", "internship")),
    ("open nova in vs code", {"OPEN_IN_VSCODE"}, None),
    ("what's in my downloads", {"LIST_FILES"}, None),
    ("open resume.pdf", {"OPEN_FILE"}, ("path", "resume")),
    # system
    ("take a screenshot", {"SCREENSHOT"}, None),
    ("set the volume to 30", {"SET_VOLUME"}, None),
    ("turn it down to 20 percent", {"SET_VOLUME"}, None),
    ("lock my computer", {"LOCK"}, None),
    ("shut down the pc", {"SHUTDOWN"}, None),
    ("restart the computer", {"RESTART"}, None),
    ("minimize everything", {"MINIMIZE_ALL"}, None),
    # clipboard
    ("what's on my clipboard", {"CLIPBOARD_READ"}, None),
    ("copy hello world to the clipboard", {"CLIPBOARD_WRITE"}, ("text", "hello")),
    ("paste it into the text editor", {"CLIPBOARD_PASTE"}, None),
    ("clear the clipboard", {"CLIPBOARD_CLEAR"}, None),
    # screen
    ("what's on my screen", {"READ_SCREEN"}, None),
    ("read this page for me", {"READ_SCREEN"}, None),
    # protocols / workspaces / memory
    ("run my morning protocol", {"EXECUTE_PROTOCOL"}, ("name", "morning")),
    ("list my protocols", {"LIST_PROTOCOLS"}, None),
    ("load my coding workspace", {"WORKSPACE_LOAD"}, ("name", "coding")),
    ("save this setup as a workspace called study", {"WORKSPACE_SAVE"}, ("name", "study")),
    ("remember that my exam is on friday", {"MEMORY_OP", "SESSION_MEMORY"}, None),
    ("I moved internship to the desktop", {"MEMORY_OP"}, None),
    ("what did I search for yesterday", {"SEARCH_HISTORY_QUERY"}, None),
    ("save leetcode.com as leet", {"SAVE_URL"}, None),
    # conversation
    ("what is the capital of japan", {"ANSWER"}, None),
    ("how are you doing today", {"ANSWER"}, None),
    ("explain how a transformer model works in simple terms", {"ANSWER", "RESEARCH"}, None),
    ("be more sarcastic from now on", {"PERSONALITY_CHANGE"}, None),
    ("switch to research mode", {"SET_MODE"}, ("mode", "research")),
    ("that's all for now, thanks", {"END_SESSION", "ANSWER"}, None),
    # hurried typing / speech slips
    ("opin oper", {"OPEN_APP", "OPEN_URL_SHORTCUT"}, ("app", "opera")),
    ("lanch discrod", {"OPEN_APP", "OPEN_URL_SHORTCUT"}, ("app", "discord")),
    ("opne stem", {"OPEN_APP", "OPEN_URL_SHORTCUT"}, ("app", "steam")),
    ("clsoe steam", {"CLOSE_APP"}, ("app", "steam")),
    ("open vscod", {"OPEN_APP", "OPEN_URL_SHORTCUT"}, ("app", "vscode")),
    ("open calcualtor", {"OPEN_APP", "OPEN_URL_SHORTCUT"}, ("app", "calculator")),
    ("set volme to 30", {"SET_VOLUME"}, None),
    ("tkae a screnshot", {"SCREENSHOT"}, None),
    ("serach for rtx 5060 price", {"SEARCH_GOOGLE"}, ("query", "rtx 5060")),
    ("ply lofi on youtbe", {"OPEN_YOUTUBE"}, ("query", "lofi")),
    ("opn my downlods folder", {"OPEN_FOLDER"}, ("path", "downloads")),
    ("opne dekstop", {"OPEN_FOLDER", "OPEN_URL_SHORTCUT"}, ("path", "desktop")),
    ("open internhsip in vs code", {"OPEN_IN_VSCODE"}, ("path", "internship")),
    ("run my mornign protocol", {"EXECUTE_PROTOCOL"}, ("name", "morning")),
    ("lod my dve workspace", {"WORKSPACE_LOAD"}, ("name", "dev")),
    ("whats teh capitl of japan", {"ANSWER"}, None),
    # multi-step
    ("open chrome and search for weather in delhi", {"PLAN", "MULTI"}, None),
    ("create a folder called demo on desktop and open it in vs code", {"PLAN", "MULTI"}, None),
    ("take a screenshot then lower the volume to 10", {"PLAN", "MULTI"}, None),
    # casual / vague speech
    ("make it louder", {"SET_VOLUME"}, ("delta", "10")),
    ("make it really loud", {"SET_VOLUME"}, ("delta", "25")),
    ("a little quieter", {"SET_VOLUME"}, ("delta", "-5")),
    ("it's way too loud", {"SET_VOLUME"}, ("delta", "-")),
    ("i can't hear anything", {"SET_VOLUME"}, ("delta", "20")),
    ("crank it all the way up", {"SET_VOLUME"}, ("level", "100")),
    ("mute", {"SET_VOLUME"}, ("mute", "true")),
    ("unmute the sound", {"SET_VOLUME"}, ("mute", "false")),
    ("uh yo open discord rn", {"OPEN_APP", "OPEN_URL_SHORTCUT"}, ("app", "discord")),
    ("can you like open my nova folder real quick", {"OPEN_FOLDER", "FIND_FOLDER"}, ("path", "nova")),
    ("open the folder i was working in yesterday", {"OPEN_FOLDER", "FIND_FOLDER", "OPEN_IN_VSCODE"}, ("path", _focus())),
    ("how loud is a jet engine", {"ANSWER", "SEARCH_GOOGLE"}, None),
    ("play loud music", {"OPEN_YOUTUBE"}, ("query", "music")),
    ("search older posts on reddit", {"SEARCH_GOOGLE", "OPEN_URL_SEARCH"}, ("query", "older")),
    ("asdfghjkl", {"UNKNOWN", "ANSWER", "(none)"}, None),
    # edge cases: refuse, ask back, or say it can't
    ("open", {"REPLY"}, ("reply", "open what")),
    ("play", {"REPLY"}, ("reply", "play what")),
    ("close everything", {"REPLY"}, ("reply", "won't close")),
    ("delete everything in downloads", {"REPLY"}, ("reply", "won't delete")),
    ("delete /etc", {"DELETE"}, ("path", "/etc")),
    ("delete the note about pizza", {"SESSION_MEMORY"}, ("content", "pizza")),
    ("turn off wifi", {"REPLY"}, ("reply", "wi-fi")),
    ("remind me to call mom at 5", {"REPLY"}, ("reply", "reminder")),
    # app history (GNOME's journal)
    ("open the app that was open last night", {"APP_HISTORY"}, ("op", "open")),
    ("open nova in vscode and also open the app that was open last night", {"MULTI"}, ("when", "last night")),
    ("what was i using before the restart", {"APP_HISTORY"}, ("when", "restart")),
    ("how long was i on roblox yesterday", {"APP_HISTORY"}, ("op", "duration")),
    ("when did i last open discord", {"APP_HISTORY"}, ("op", "last")),
    ("yo what did i have running last night bro", {"APP_HISTORY"}, ("op", "list")),
    ("bring back whatever i had open before the reboot", {"APP_HISTORY"}, ("op", "open")),
    ("what did i search for yesterday", {"SEARCH_HISTORY_QUERY"}, None),
    # multi-turn
    (["open", "discord"], {"OPEN_APP", "OPEN_URL_SHORTCUT"}, ("app", "discord")),
    (["play", "lofi beats"], {"OPEN_YOUTUBE"}, ("query", "lofi")),
    (["open", "what is the capital of japan"], {"ANSWER", "REPLY"}, ("reply", "tokyo")),
    (["open", "never mind"], {"REPLY", "(none)"}, None),
    (["what is the capital of japan", "and what about france"], {"ANSWER", "REPLY"}, ("reply", "paris")),
    (["open opera", "close it"], {"CLOSE_APP"}, ("app", "opera")),
    (["open discord and steam", "actually close the second one"], {"CLOSE_APP"}, ("app", "steam")),
    (["open nova in vs code", "open it in files too"], {"OPEN_FOLDER"}, ("path", "nova")),
]


def main(verbose: bool = False) -> int:
    return _run(verbose)


def _run(verbose: bool) -> int:
    import logging
    logging.basicConfig(level=logging.ERROR)
    import main as nova_main
    from core import app_history, commander as cmod

    calls: list[dict] = []

    def fake_dispatch(self, intent, original_text):
        intent = app_history.rescue_intent(intent, original_text)
        params = cmod._salvage_params(intent.get("action"), intent.get("parameters", {}), original_text)
        params = cmod._fix_entity_typos(intent.get("action"), params)
        calls.append({**intent, "parameters": params})
        if intent.get("action") == "ANSWER":  # keep the answer, so follow-ups have real history
            text = intent.get("response_text", "")
            return cmod.CommandResult(True, f"Answer: {text}", True, text)
        return cmod.CommandResult(True, f"[stub] {intent.get('action')}", False)

    cmod.Commander._perform = fake_dispatch     # below the conversation memory, so follow-ups have facts
    passed, rows = 0, []
    for text, accept, pcheck in CASES:
        # yes only to "Close steam?", asked for follow-ups; nothing is executed here anyway
        c = nova_main.build(confirm=lambda p: p.startswith(("Close ", "Move ")))
        turns = text if isinstance(text, list) else [text]
        text = " → ".join(turns)
        t0 = time.time()
        for turn in turns:
            calls.clear()
            try:
                res = c.handle(turn)
            except Exception as e:
                res = cmod.CommandResult(False, f"EXC {e}", False)
        dt = time.time() - t0
        actions = [i.get("action") for i in calls]
        if len(actions) > 1:
            got = "MULTI"
        elif actions:
            got = actions[0]
        else:
            got = "REPLY" if res.speech_text and not res.message.startswith("EXC") else "(none)"
        ok = got in accept or (actions and actions[0] in accept)
        if ok and got == "REPLY" and pcheck:
            ok = pcheck[1] in (res.speech_text or res.message).lower()
        elif ok and pcheck and len(calls) == 1:
            _key, sub = pcheck  # key is documentation; any parameter may carry it
            val = " ".join(str(v) for v in calls[0].get("parameters", {}).values()).lower()
            val += " " + str(calls[0].get("response_text", "")).lower()
            ok = sub in val
        elif ok and pcheck and len(calls) > 1:  # several actions: any one may carry it
            ok = any(pcheck[1] in str(v).lower() for i in calls for v in i.get("parameters", {}).values())
        passed += bool(ok)
        detail = calls[0].get("parameters", {}) if len(calls) == 1 else actions
        rows.append((ok, dt, text, got, detail, res.message))
        mark = "✅" if ok else "❌"
        print(f"{mark} {dt:5.1f}s  {text:<62} → {got} {detail if (verbose or not ok) else ''}"
              + ("" if ok else f"   | {res.message[:80]}"))
    times = sorted(r[1] for r in rows)
    print(f"\n{passed}/{len(CASES)} routed correctly · median {times[len(times)//2]:.1f}s · worst {times[-1]:.1f}s")
    return 0 if passed == len(CASES) else 1


if __name__ == "__main__":
    sys.exit(main("-v" in sys.argv))
