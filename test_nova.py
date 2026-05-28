"""
NOVA Integration Test
Tests LLM intent parsing, TTS output, and commander routing.
Run from project root: python test_nova.py
"""

import sys
import json
import time
import logging

# Minimal logging — only show test output
logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(message)s")

from config.settings import load_config
from core.llm_manager import LLMManager
from core.tts import TTSEngine
from core.context_manager import ContextManager
from core.commander import Commander

# -------------------------------------------------- Helpers ────────────────────────────────────────────────────────────────

PASS  = "[PASS]"
FAIL  = "[FAIL]"
SKIP  = "[SKIP]"

results = []

def check(label: str, condition: bool, detail: str = ""):
    icon = PASS if condition else FAIL
    line = f"  {icon} {label}"
    if detail:
        line += f"  ({detail})"
    print(line)
    results.append(condition)
    return condition


def section(title: str):
    print(f"\n{'-'*55}")
    print(f"  {title}")
    print(f"{'-'*55}")


# -------------------------------------------------- Load config once ────────────────────────────────────────────────────────

print("\nLoading NOVA config...")
cfg = load_config()


# --------------------------------------------------
# 1. TTS OUTPUT TEST
# --------------------------------------------------
section("1 - TTS Output")
try:
    tts = TTSEngine(cfg.tts)
    print("  Speaking test phrase - listen for NOVA's voice...")
    tts.speak("NOVA systems online. All modules operational, Sir.")
    check("TTS spoke without crashing", True)
except Exception as e:
    check("TTS spoke without crashing", False, str(e))


# --------------------------------------------------
# 2. LLM INTENT PARSING
# --------------------------------------------------
section("2 - LLM Intent Parsing (Gemini API)")

llm = LLMManager(cfg.llm, cfg.user_profile)

intent_cases = [
    # (command, expected_action, description)
    ("open chrome",                   "OPEN_APP",      "app launch"),
    ("search for python tutorials",   "SEARCH_GOOGLE", "google search"),
    ("set volume to 60",              "SET_VOLUME",    "volume control"),
    ("what is the capital of France", "ANSWER",        "knowledge question"),
    ("open chrome and open notepad",  None,            "multi-action array"),
]

for cmd, expected_action, desc in intent_cases:
    try:
        intents = llm.get_intents(cmd)
        got_action = intents[0]["action"] if intents else "NONE"

        if expected_action is None:
            # Multi-action: expect more than one intent
            ok = len(intents) > 1
            check(f"'{cmd}'", ok, f"got {len(intents)} intents (expected array)")
        else:
            ok = got_action == expected_action
            check(f"'{cmd}'", ok, f"got {got_action}, want {expected_action}")

        # 7s gap between calls — free tier is ~10 RPM
        time.sleep(7)

    except Exception as e:
        check(f"'{cmd}'", False, f"exception: {e}")
        time.sleep(7)


# --------------------------------------------------
# 3. COMMANDER ROUTING (no real system actions)
# --------------------------------------------------
section("3 - Commander Routing")

context = ContextManager(cfg.context.max_history)
commander = Commander(llm=llm, context=context, confirm_callback=None)

routing_cases = [
    # (command, expect_success, expect_speech, description)
    # OPEN_APP always speaks a confirmation — needs_speech=True is correct
    ("",          False, False, "empty command blocked"),
    ("nevermind", True,  True,  "cancel/nvm clears state"),
    ("open chrome", True, True, "OPEN_APP launched + spoke confirmation"),
]

for cmd, expect_success, expect_speech, desc in routing_cases:
    try:
        result = commander.process(cmd)
        ok_success = result.success == expect_success
        ok_speech  = result.needs_speech == expect_speech
        ok = ok_success and ok_speech
        detail = f"success={result.success} speech={result.needs_speech} | {result.message[:60]}"
        check(desc, ok, detail)
        time.sleep(7)
    except Exception as e:
        check(desc, False, f"exception: {e}")
        time.sleep(7)


# --------------------------------------------------
# 4. TTS SPEAKS COMMANDER RESPONSE
# --------------------------------------------------
section("4 - End-to-End: Voice Out for Answer")

try:
    result = commander.process("what is today's date")
    if result.needs_speech and result.speech_text:
        print(f"  NOVA says: \"{result.speech_text[:80]}\"")
        tts.speak(result.speech_text)
        check("Commander response spoken aloud", True)
    else:
        check("Commander response spoken aloud", False, "no speech_text returned")
    time.sleep(7)
except Exception as e:
    check("Commander response spoken aloud", False, str(e))


# SUMMARY
passed = sum(results)
total  = len(results)
print(f"\n{'='*55}")
print(f"  Results: {passed}/{total} passed")
print(f"{'='*55}\n")

sys.exit(0 if passed == total else 1)
