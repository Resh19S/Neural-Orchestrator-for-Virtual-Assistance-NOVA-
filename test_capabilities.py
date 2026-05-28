"""
NOVA Full Capability Test Suite
Tests every major feature: LLM intent accuracy, commander routing, system actions,
memory/protocol/workspace systems, clipboard, file ops, and TTS output.

Run from project root: python test_capabilities.py
Results are also written to: data/logs/test_results.txt
"""

import sys
import os
import time
import json
import logging
import traceback
from pathlib import Path

# Force UTF-8 output so results file works cross-platform
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(message)s")

# ── Setup ────────────────────────────────────────────────────────────────────

from config.settings import load_config
from core.llm_manager import LLMManager
from core.tts import TTSEngine
from core.context_manager import ContextManager
from core.commander import Commander

cfg = load_config()
llm = LLMManager(cfg.llm, cfg.user_profile)
tts = TTSEngine(cfg.tts)
context = ContextManager(cfg.context.max_history)
commander = Commander(llm=llm, context=context, confirm_callback=None)

# ── Results tracking ─────────────────────────────────────────────────────────

_results = []   # list of (section, label, passed, detail)
_section = ""

def section(title):
    global _section
    _section = title
    print(f"\n{'='*60}")
    print(f"  {title}")
    print(f"{'='*60}")

def check(label, passed, detail=""):
    icon = "[PASS]" if passed else "[FAIL]"
    line = f"  {icon}  {label}"
    if detail:
        line += f"\n         -> {detail}"
    print(line)
    _results.append((_section, label, passed, detail))
    return passed

def note(msg):
    print(f"         NOTE: {msg}")

def gap(secs=6):
    """Pause between Gemini calls to respect rate limits."""
    time.sleep(secs)


# ════════════════════════════════════════════════════════════════════════════
# SECTION 1 — TTS (no API needed)
# ════════════════════════════════════════════════════════════════════════════
section("1. TTS Output")

try:
    tts.speak("NOVA capability test beginning. All systems nominal, Sir.")
    check("TTS speaks startup phrase", True)
except Exception as e:
    check("TTS speaks startup phrase", False, str(e))

try:
    tts.speak("This is a longer sentence to verify that pyttsx3 handles sustained speech correctly without stuttering or cutting off early.")
    check("TTS handles long sentence", True)
except Exception as e:
    check("TTS handles long sentence", False, str(e))


# ════════════════════════════════════════════════════════════════════════════
# SECTION 2 — Input Preprocessor (no API)
# ════════════════════════════════════════════════════════════════════════════
section("2. Input Preprocessor (local, no API)")

from core.input_preprocessor import preprocess

cases = [
    ("can you open chrome",          "open chrome"),
    ("please search for python",     "search for python"),
    ("hey nova, set volume to 50",   "set volume to 50"),
    ("open chrome please",           "open chrome"),
    ("nova open notepad",            "open notepad"),
]
for raw, expected in cases:
    result = preprocess(raw, context)
    ok = result.strip().lower() == expected.lower()
    check(f'preprocess("{raw}")', ok, f'got "{result}", want "{expected}"')


# ════════════════════════════════════════════════════════════════════════════
# SECTION 3 — LLM Intent Accuracy (Gemini)
# ════════════════════════════════════════════════════════════════════════════
section("3. LLM Intent Accuracy (Gemini API)")
note("Each call pauses 6s to respect rate limits. This section takes ~2 min.")

intent_cases = [
    # (command, expected_action, check_params_fn_or_None, description)
    ("open chrome",
        "OPEN_APP", lambda p: p.get("app","").lower() in ("chrome","google chrome"),
        "open app - chrome"),
    ("search for python async tutorial",
        "SEARCH_GOOGLE", lambda p: "python" in p.get("query","").lower(),
        "google search with query"),
    ("open youtube and search for lo-fi music",
        "OPEN_YOUTUBE", lambda p: "lo-fi" in p.get("query","").lower() or "lofi" in p.get("query","").lower(),
        "youtube with search query"),
    ("set volume to 75",
        "SET_VOLUME", lambda p: p.get("level") == 75,
        "set volume exact level"),
    ("take a screenshot",
        "SCREENSHOT", None,
        "screenshot"),
    ("create a folder called NovaTest on the desktop",
        "CREATE_FOLDER", lambda p: "NovaTest" in p.get("path",""),
        "create folder"),
    ("what is the capital of Japan",
        "ANSWER", None,
        "knowledge question -> ANSWER"),
    ("open chrome and open notepad",
        None, None,
        "multi-action -> array of 2 intents"),
    ("find my internship folder",
        "FIND_FOLDER", lambda p: "internship" in p.get("name","").lower(),
        "find folder by name"),
    ("open my downloads folder",
        "OPEN_FOLDER", lambda p: "download" in p.get("path","").lower(),
        "open folder in explorer"),
    ("open nova in vscode",
        "OPEN_IN_VSCODE", lambda p: "nova" in p.get("path","").lower(),
        "open in vscode"),
    ("read me the latest tech news",
        "READ_NEWS", lambda p: p.get("topic","").lower() in ("tech","technology",""),
        "read news - tech"),
    ("execute protocol rest",
        "EXECUTE_PROTOCOL", lambda p: "rest" in p.get("name","").lower(),
        "execute protocol"),
    ("what apps have you learned",
        "MEMORY_OP", lambda p: p.get("store","") == "apps" and p.get("op","") == "list",
        "memory op - list apps"),
    ("list my workspaces",
        "WORKSPACE_OP", lambda p: p.get("op","") == "list",
        "workspace list"),
    ("research quantum computing",
        "RESEARCH", lambda p: "quantum" in p.get("topic","").lower(),
        "research intent"),
    ("lock the computer",
        "LOCK", None,
        "lock screen"),
    ("minimize all windows",
        "MINIMIZE_ALL", None,
        "minimize all"),
    ("what's on my screen",
        "READ_SCREEN", None,
        "read screen"),
    ("search for react hooks and tell me what's new",
        "PLAN", lambda p: "react" in p.get("goal","").lower(),
        "multi-step goal -> PLAN"),
]

for cmd, expected_action, param_check, desc in intent_cases:
    try:
        intents = llm.get_intents(cmd)
        got_action = intents[0]["action"] if intents else "NONE"
        params = intents[0].get("parameters", {}) if intents else {}

        if expected_action is None:
            # Expect array (multiple intents)
            ok = len(intents) > 1
            detail = f"got {len(intents)} intent(s): {[i['action'] for i in intents]}"
        else:
            action_ok = got_action == expected_action
            param_ok = param_check(params) if (action_ok and param_check) else (not param_check)
            ok = action_ok and param_ok
            detail = f"action={got_action}, params={json.dumps(params)}"

        check(desc, ok, detail)
    except Exception as e:
        check(desc, False, f"exception: {traceback.format_exc(limit=1).strip()}")

    gap()


# ════════════════════════════════════════════════════════════════════════════
# SECTION 4 — Commander Local Regex Routing (no API)
# ════════════════════════════════════════════════════════════════════════════
section("4. Commander Local Regex Routing (no API)")

from core.commander import _try_local_match, _build_patterns
patterns = _build_patterns()

local_cases = [
    ("open chrome",          "OPEN_APP"),
    ("close chrome",         "CLOSE_APP"),
    ("set volume to 50",     "SET_VOLUME"),
    ("take a screenshot",    "SCREENSHOT"),
    ("lock",                 "LOCK"),
    ("minimize all",         "MINIMIZE_ALL"),
    ("screenshot",           "SCREENSHOT"),
    ("volume 80",            "SET_VOLUME"),
]
for cmd, expected in local_cases:
    intent = _try_local_match(cmd, patterns)
    got = intent["action"] if intent else "NO_MATCH"
    check(f'local regex: "{cmd}"', got == expected, f"got {got}, want {expected}")


# ════════════════════════════════════════════════════════════════════════════
# SECTION 5 — Commander Full Pipeline (uses API for non-local commands)
# ════════════════════════════════════════════════════════════════════════════
section("5. Commander Full Pipeline")

pipeline_cases = [
    # (command, expect_success, expect_speech, description)
    ("",             False, False, "empty command blocked"),
    ("nevermind",    True,  True,  "cancel clears pending state"),
    ("nvm",          True,  True,  "nvm alias works"),
    ("open notepad", True,  True,  "open app + verbal confirm"),
    ("set volume to 60", True, False, "volume set - local regex, no speech"),
    ("take a screenshot", True, True, "screenshot - reports path"),
]

for cmd, exp_success, exp_speech, desc in pipeline_cases:
    try:
        # Reset pending state
        commander._pending_suggestions = []
        commander._pending_path_learn = None
        commander._pending_app_learn = None
        r = commander.process(cmd)
        ok = (r.success == exp_success) and (r.needs_speech == exp_speech)
        detail = f"success={r.success} speech={r.needs_speech} | {r.message[:70]}"
        check(desc, ok, detail)
    except Exception as e:
        check(desc, False, traceback.format_exc(limit=1).strip())
    gap(2)


# ════════════════════════════════════════════════════════════════════════════
# SECTION 6 — System Control: Clipboard
# ════════════════════════════════════════════════════════════════════════════
section("6. System Control: Clipboard")

import system_control.clipboard as clipboard_ctrl

try:
    ok = clipboard_ctrl.write_clipboard("NOVA test string 12345")
    check("write_clipboard", ok)
except Exception as e:
    check("write_clipboard", False, str(e))

try:
    text = clipboard_ctrl.read_clipboard()
    check("read_clipboard matches written", text == "NOVA test string 12345", f'got "{text}"')
except Exception as e:
    check("read_clipboard", False, str(e))

try:
    ok = clipboard_ctrl.clear_clipboard()
    check("clear_clipboard", ok)
    after = clipboard_ctrl.read_clipboard()
    check("clipboard empty after clear", after == "", f'got "{after}"')
except Exception as e:
    check("clear_clipboard", False, str(e))


# ════════════════════════════════════════════════════════════════════════════
# SECTION 7 — System Control: File Manager
# ════════════════════════════════════════════════════════════════════════════
section("7. System Control: File Manager")

import system_control.file_manager as fm

test_dir = Path.home() / "Desktop" / "_nova_test_dir"
test_file = test_dir / "test_note.txt"

try:
    ok = fm.create_folder(str(test_dir))
    check("create_folder on desktop", ok, str(test_dir))
except Exception as e:
    check("create_folder", False, str(e))

try:
    ok = fm.create_file(str(test_file))
    check("create_file inside folder", ok, str(test_file))
except Exception as e:
    check("create_file", False, str(e))

try:
    files = fm.list_files(str(test_dir))
    check("list_files returns created file", any("test_note" in f for f in files), str(files))
except Exception as e:
    check("list_files", False, str(e))

# Path security: must block system folders
try:
    blocked = fm.create_folder("C:/Windows/nova_test")
    check("forbidden path blocked (C:/Windows)", not blocked, f"returned {blocked}")
except Exception as e:
    # Exception counts as blocked — acceptable
    check("forbidden path blocked (C:/Windows)", True, f"raised exception (ok): {e}")

try:
    ok = fm.delete_file_or_folder(str(test_dir))
    check("delete folder (cleanup)", ok)
    check("folder actually gone", not test_dir.exists())
except Exception as e:
    check("delete folder", False, str(e))


# ════════════════════════════════════════════════════════════════════════════
# SECTION 8 — System Control: Screenshot & Volume
# ════════════════════════════════════════════════════════════════════════════
section("8. System Control: Screenshot & Volume")

import system_control.windows_control as wc

try:
    path = wc.take_screenshot()
    ok = path is not None and Path(path).exists()
    check("take_screenshot saves PNG to desktop", ok, path)
    if ok:
        Path(path).unlink()  # cleanup
except Exception as e:
    check("take_screenshot", False, str(e))

try:
    ok = wc.set_volume(50)
    check("set_volume(50) succeeds", ok)
except Exception as e:
    check("set_volume", False, str(e))

try:
    ok = wc.minimize_all()
    check("minimize_all", ok)
    time.sleep(1)
except Exception as e:
    check("minimize_all_windows", False, str(e))


# ════════════════════════════════════════════════════════════════════════════
# SECTION 9 — Protocol Manager
# ════════════════════════════════════════════════════════════════════════════
section("9. Protocol Manager")

import core.protocol_manager as pm

TEST_PROTOCOL = "_nova_test_proto"
test_steps = [
    {"action": "OPEN_APP", "parameters": {"app": "notepad"}, "needs_response": False, "response_text": ""},
    {"action": "SET_VOLUME", "parameters": {"level": 50}, "needs_response": False, "response_text": ""},
]

try:
    ok = pm.save(TEST_PROTOCOL, test_steps)
    check("protocol save", ok)
except Exception as e:
    check("protocol save", False, str(e))

try:
    loaded = pm.get(TEST_PROTOCOL)
    check("protocol load returns steps", loaded == test_steps, str(loaded))
except Exception as e:
    check("protocol load", False, str(e))

try:
    all_names = pm.list_protocols()
    check("protocol list includes test protocol", TEST_PROTOCOL in all_names, str(all_names))
except Exception as e:
    check("protocol list", False, str(e))

try:
    ok = pm.delete(TEST_PROTOCOL)
    check("protocol delete", ok)
    check("protocol gone after delete", pm.get(TEST_PROTOCOL) is None)
except Exception as e:
    check("protocol delete", False, str(e))


# ════════════════════════════════════════════════════════════════════════════
# SECTION 10 — Workspace Manager
# ════════════════════════════════════════════════════════════════════════════
section("10. Workspace Manager")

import core.workspace_manager as wm

TEST_WS = "_nova_test_ws"
test_ws_data = {
    "apps": ["chrome", "vscode"],
    "folders": [],
    "urls": ["localhost:3000"],
    "vscode": [],
}

try:
    result_str = wm.save_workspace(TEST_WS,
        apps=test_ws_data["apps"],
        folders=test_ws_data["folders"],
        urls=test_ws_data["urls"],
        vscode=test_ws_data["vscode"],
    )
    check("workspace save", "saved" in result_str.lower() or TEST_WS in result_str.lower(), result_str)
except Exception as e:
    check("workspace save", False, str(e))

try:
    loaded = wm.get_workspace(TEST_WS)
    check("workspace load non-None", loaded is not None, str(loaded))
except Exception as e:
    check("workspace load", False, str(e))

try:
    names_str = wm.list_workspaces()
    check("workspace list includes test workspace", TEST_WS in names_str.lower(), names_str[:80])
except Exception as e:
    check("workspace list", False, str(e))

try:
    result_str = wm.delete_workspace(TEST_WS)
    check("workspace delete", "deleted" in result_str.lower() or "removed" in result_str.lower(), result_str)
    check("workspace gone after delete", wm.get_workspace(TEST_WS) is None)
except Exception as e:
    check("workspace delete", False, str(e))


# ════════════════════════════════════════════════════════════════════════════
# SECTION 11 — Memory Manager (location + app memory)
# ════════════════════════════════════════════════════════════════════════════
section("11. Memory Manager: Location & App Memory")

import core.location_memory as lm
import core.app_memory as am

TEST_LOC = "_nova_test_loc"
TEST_APP = "_nova_test_app"

try:
    lm.remember(TEST_LOC, "C:/test/path")
    got = lm.lookup(TEST_LOC)
    # Normalize slashes for comparison — Windows may store backslashes
    check("location_memory remember + lookup",
          got is not None and got.replace("\\", "/") == "C:/test/path", f'got "{got}"')
except Exception as e:
    check("location_memory", False, str(e))

try:
    lm.forget(TEST_LOC)
    check("location_memory forget", lm.lookup(TEST_LOC) is None)
except Exception as e:
    check("location_memory forget", False, str(e))

try:
    am.remember(TEST_APP, "C:/fake/app.exe")
    got = am.lookup(TEST_APP)
    check("app_memory remember + lookup",
          got is not None and got.replace("\\", "/") == "C:/fake/app.exe", f'got "{got}"')
except Exception as e:
    check("app_memory", False, str(e))

try:
    am.forget(TEST_APP)
    check("app_memory forget", am.lookup(TEST_APP) is None)
except Exception as e:
    check("app_memory forget", False, str(e))


# ════════════════════════════════════════════════════════════════════════════
# SECTION 12 — Context Manager
# ════════════════════════════════════════════════════════════════════════════
section("12. Context Manager")

from core.context_manager import ContextManager as CM

ctx = CM(max_history=3)
ctx.add_command("open chrome", "OPEN_APP", "Opened chrome")
ctx.add_command("search for python", "SEARCH_GOOGLE", "Searching: python")
ctx.add_command("what is FastAPI", "ANSWER", "FastAPI is a Python web framework")

recent = ctx.get_recent(10)
check("context stores 3 entries", len(recent) == 3, f"got {len(recent)}")

ctx.add_command("open notepad", "OPEN_APP", "Opened notepad")
recent = ctx.get_recent(10)
check("context max_history=3 evicts oldest", len(recent) == 3 and recent[0].action == "SEARCH_GOOGLE",
      f"first entry action={recent[0].action if recent else 'N/A'}")

ctx_str = ctx.get_context_string()
check("context_string is non-empty", bool(ctx_str) and "FastAPI" in ctx_str)


# ════════════════════════════════════════════════════════════════════════════
# SECTION 13 — LLM: Answer Quality & Grounding (Gemini)
# ════════════════════════════════════════════════════════════════════════════
section("13. LLM: Answer Quality & Grounding")
note("Tests grounded ANSWER responses. 3 calls x 6s = ~20s.")

answer_cases = [
    ("what is Python",           lambda r: "python" in r.lower() and len(r) > 30,
     "Python definition - substantive answer"),
    ("what time is it",          lambda r: any(c.isdigit() for c in r),
     "current time has digits"),
    ("who built you",            lambda r: "reshal" in r.lower() or "nova" in r.lower(),
     "identity question - knows builder"),
]
for query, quality_check, desc in answer_cases:
    try:
        response = llm.generate_response(query)
        ok = quality_check(response)
        check(desc, ok, f'response: "{response[:100]}"')
    except Exception as e:
        check(desc, False, str(e))
    gap()


# ════════════════════════════════════════════════════════════════════════════
# SECTION 14 — End-to-End: Commander speaks answers
# ════════════════════════════════════════════════════════════════════════════
section("14. End-to-End: Answer Route + TTS")

try:
    r = commander.process("what is 15 multiplied by 7")
    # Needs speech regardless of success (ANSWER or UNKNOWN both set needs_speech=True)
    check("math question generates spoken response", r.needs_speech, f"speech={r.needs_speech} msg={r.message[:60]}")
    if r.speech_text:
        note(f'NOVA says: "{r.speech_text[:80]}"')
        tts.speak(r.speech_text)
        check("answer spoken aloud", True)
    else:
        check("answer spoken aloud", False, "no speech_text")
except Exception as e:
    check("end-to-end answer", False, str(e))


# ════════════════════════════════════════════════════════════════════════════
# RESULTS SUMMARY
# ════════════════════════════════════════════════════════════════════════════

passed = sum(1 for _, _, p, _ in _results if p)
failed = sum(1 for _, _, p, _ in _results if not p)
total  = len(_results)

print(f"\n{'='*60}")
print(f"  FINAL RESULTS: {passed}/{total} passed, {failed} failed")
print(f"{'='*60}")

if failed:
    print("\nFAILED TESTS:")
    for sec, label, p, detail in _results:
        if not p:
            print(f"  [{sec}]  {label}")
            if detail:
                print(f"    {detail[:120]}")

# Write results to log file
log_path = Path("data/logs/test_results.txt")
log_path.parent.mkdir(parents=True, exist_ok=True)
with open(log_path, "w", encoding="utf-8") as f:
    import datetime
    f.write(f"NOVA Capability Test Results\n")
    f.write(f"Run at: {datetime.datetime.now()}\n")
    f.write(f"Model: {cfg.llm.model}\n")
    f.write(f"{'='*60}\n\n")
    cur_sec = None
    for sec, label, p, detail in _results:
        if sec != cur_sec:
            f.write(f"\n{sec}\n{'-'*40}\n")
            cur_sec = sec
        icon = "PASS" if p else "FAIL"
        f.write(f"  [{icon}]  {label}\n")
        if detail:
            f.write(f"         {detail[:120]}\n")
    f.write(f"\n{'='*60}\n")
    f.write(f"TOTAL: {passed}/{total} passed\n")

print(f"\nFull results saved to: {log_path.resolve()}")
sys.exit(0 if failed == 0 else 1)
