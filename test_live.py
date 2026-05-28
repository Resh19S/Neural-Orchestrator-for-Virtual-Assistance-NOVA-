"""
NOVA Live Execution Test
Actually executes complex features on-screen: browser, search, screen reading,
PLAN pipeline, protocol execution, and RESEARCH.

Run from project root: python test_live.py
Watch your screen — things will visibly happen.
"""

import sys
import time
import logging

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(message)s")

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

_results = []

def section(title):
    print(f"\n{'='*60}")
    print(f"  {title}")
    print(f"{'='*60}")

def check(label, passed, detail=""):
    icon = "[PASS]" if passed else "[FAIL]"
    line = f"  {icon}  {label}"
    if detail:
        line += f"\n         -> {detail[:120]}"
    print(line)
    _results.append((label, passed, detail))
    return passed

def run(cmd, label=None, expect_success=True, expect_speech=None):
    """Run a command through commander and check result."""
    label = label or cmd
    print(f"\n  >> Running: \"{cmd}\"")
    r = commander.process(cmd)
    ok = r.success == expect_success
    if expect_speech is not None:
        ok = ok and (r.needs_speech == expect_speech)
    detail = f"success={r.success} speech={r.needs_speech} | {r.message}"
    check(label, ok, detail)
    if r.needs_speech and r.speech_text:
        print(f"         NOVA: \"{r.speech_text[:100]}\"")
        tts.speak(r.speech_text)
    return r


# ============================================================
# TEST 1 — Google Search (browser actually opens)
# ============================================================
section("1. Live Browser: Google Search")
print("  Chrome will open and search Google.")

r = run("search for Python 3.13 new features",
        "Chrome opens + Google search executes")

time.sleep(3)  # let Chrome load


# ============================================================
# TEST 2 — Screen Reading (vision API reads the live browser)
# ============================================================
section("2. Live Screen Reading (Gemini Vision)")
print("  NOVA will screenshot your screen and read the search results.")
time.sleep(1)

r = run("what are the results",
        "READ_SCREEN reads live browser content")

time.sleep(4)


# ============================================================
# TEST 3 — YouTube
# ============================================================
section("3. Live Browser: YouTube")
print("  YouTube will open with a search query.")

r = run("open youtube and search for lo-fi study music",
        "YouTube opens with search")

time.sleep(3)


# ============================================================
# TEST 4 — PLAN pipeline (search + read screen in sequence)
# ============================================================
section("4. Agentic PLAN: search then read results")
print("  NOVA will plan steps, execute them in sequence, and report back.")
time.sleep(1)

r = run("search for FastAPI vs Django and tell me what's new",
        "PLAN executes search then reads screen")

time.sleep(4)


# ============================================================
# TEST 5 — Protocol Execution: 'work' protocol
# ============================================================
section("5. Protocol Execution: 'work'")
print("  Executing 'work' protocol: opens VS Code (projects), searches perplexity, opens YouTube.")

r = run("execute protocol work",
        "work protocol runs all 3 steps")

time.sleep(4)


# ============================================================
# TEST 6 — Protocol Execution: 'rest' protocol
# ============================================================
section("6. Protocol Execution: 'rest'")
print("  Executing 'rest' protocol: opens games folder + Spotify.")

r = run("execute protocol rest",
        "rest protocol runs both steps")

time.sleep(3)


# ============================================================
# TEST 7 — Multi-action command (two independent actions)
# ============================================================
section("7. Multi-Action: Two independent commands")
print("  NOVA should open Chrome AND Calculator in one command.")

r = run("open chrome and open calculator",
        "both apps launch from single command")

time.sleep(3)


# ============================================================
# TEST 8 — Clipboard round-trip via commander
# ============================================================
section("8. Clipboard via Commander")

r = run('copy "NOVA live test clipboard value" to clipboard',
        "clipboard write via commander")

time.sleep(1)

r2 = run("what's in my clipboard",
         "clipboard read via commander")

time.sleep(1)


# ============================================================
# TEST 9 — Context-aware follow-up
# ============================================================
section("9. Context-Aware Follow-up")
print("  First search, then ask a follow-up without specifying the topic.")

run("search for Rust programming language")
time.sleep(3)
run("what are the results",
    "follow-up READ_SCREEN uses prior search context")
time.sleep(3)


# ============================================================
# TEST 10 — RESEARCH pipeline (autonomous multi-search)
# ============================================================
section("10. Autonomous RESEARCH Pipeline")
print("  NOVA will autonomously research 'Python 3.13' across multiple sources.")
print("  This opens Chrome multiple times, reads pages, and saves a report.")
print("  Takes ~60-90 seconds.")

r = run("research Python 3.13",
        "RESEARCH pipeline: multi-search + vision + report saved")

time.sleep(5)


# ============================================================
# SUMMARY
# ============================================================
passed = sum(1 for _, p, _ in _results if p)
failed = sum(1 for _, p, _ in _results if not p)
total = len(_results)

print(f"\n{'='*60}")
print(f"  LIVE TEST RESULTS: {passed}/{total} passed, {failed} failed")
print(f"{'='*60}")

if failed:
    print("\nFAILED:")
    for label, p, detail in _results:
        if not p:
            print(f"  {label}")
            if detail:
                print(f"    {detail[:120]}")

tts.speak(f"Live test complete. {passed} out of {total} passed.")

from pathlib import Path
import datetime
log = Path("data/logs/test_live_results.txt")
log.parent.mkdir(parents=True, exist_ok=True)
with open(log, "w", encoding="utf-8") as f:
    f.write(f"NOVA Live Test Results — {datetime.datetime.now()}\n")
    f.write(f"Model: {cfg.llm.model}\n{'='*60}\n\n")
    for label, p, detail in _results:
        f.write(f"  [{'PASS' if p else 'FAIL'}]  {label}\n")
        if detail:
            f.write(f"         {detail[:120]}\n")
    f.write(f"\nTOTAL: {passed}/{total}\n")

print(f"\nResults saved to: {log.resolve()}")
sys.exit(0 if failed == 0 else 1)
