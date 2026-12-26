# NOVA on Linux: plan and pick-up point

Start here in a new session. Last updated 2026-12-25. Branch on GitHub: `claude/nova-linux-advanced-1766200000` (on the laptop it is called `nova-linux-browser`; the GitHub branch with that same name is older). `master` has no Linux code.

## The vision

NOVA should do far more than anyone has coded. Give it a few good building blocks and let it combine them:

> 4 building blocks should give 16 or more abilities. Nobody should have to write a feature for each request.

Examples of requests that must work **without their own code**, only by combining blocks:

- "Which of my projects haven't I touched this month?" → list a folder, read dates, answer.
- "Set me up like last night." → app history, open apps, volume.
- "Find the PDF I downloaded today and put it with my college stuff." → recent files, find a folder, move (ask first).
- "Is it safe to start a game now?" → temperatures, memory, battery, answer.

**Test for every new idea:** does it add a building block, or only one more fixed command? Prefer the block. One general planning ability should take as many steps as a request needs. Fixed rules stay only for speed (instant "open opera") and for safety.

**Priority from the user: accuracy first, latency later.** The examples show the direction; they are not a feature list. On Windows, coding each capability separately made the commands confuse each other.

## Pick up here

Written on 2026-12-25 and **not finished**: `core/tools.py` (16 blocks), `core/agent.py` (the loop) and `LLMManager.next_step()` (replies forced into a JSON schema). Four calls to read-only blocks (`find_files` twice, `app_history`, `system_health`) worked on the laptop's real data. The loop has never run with the brain, neither file has unit tests, and **NOVA does not use them yet**.

1. Unit tests with fakes: guards, confirmation after outside text, repeated calls, "finish" too early, schema shape. *(cloud)*
2. `linux/bench/goals.py`: unseen goals in a sandbox (temporary home, stubbed open, close, web, history, health and trash), scored on end state and answer. *(write in the cloud, score on the laptop)*
3. Connect the `Agent` to the commander in place of `PLAN` / `_do_agentic_plan`, and send unknown and multi-step requests to it. `command` block → the local regex commands; confirm → `_ask_confirmation`; context → `context.get_rich_context()`. *(cloud)*
4. On the laptop: measure the goals, fix failures, rerun `bench/capabilities.py`.

The user is trying NOVA by hand (text mode, commands in the rules below). Turn the failures they report into test goals.

**First hand test (2026-12-26), fixed:** new protocols saved the last command instead of what was asked; "run work" asked for a workspace; "hi" invented a holiday; "last night at 11pm" ignored the 11pm. Replayed in `linux/core/tests/test_conversation_2026_12_26.py`. New file: `core/protocol_request.py`. The user does not want NOVA to log what they type.

**Terminal display (2026-12-26):** `python3 linux/main.py` opens a full-screen display (`linux/hud/`): `orb.py` draws, `stats.py` reads RAM, CPU, both graphics cards and which one the brain uses, `app.py` runs the screen, keyboard and a worker thread for commands. Needs 80 x 24; smaller windows, pipes or `NOVA_HUD=0` get the plain prompt (`terminal_ui.py`). For voice, call `hud.voice(level)` with the loudness (0..1) of the microphone or of NOVA's speech. It draws 3 pictures a second while another window is in front, to save power.

**Loose follow-ups (2026-12-26):** `core/understanding.py`. "nah chill can go too", "bring that back", "not that one, the other". `Memory` keeps the last list, the last actions with their undo, and the last 6 exchanges, in RAM only; pointing words reach back 10 minutes. The brain turns a loose sentence into complete commands, code checks every name (one more try, then a question), and the commands run through the normal rules. Clear commands skip the brain. Rules the user chose: never show what NOVA understood; ask before closing or moving something because of a loose sentence (deleting always asks); 7-10 s is fine if it is right.

`bench/context.py` scores 80 conversations in a fake world (3 sets). Before → after: dev 18 → 32 of 32, unseen 14 → 23 of 24, fresh 10 → 22 of 24. Only 21 of 24, the **first** score on `fresh`, is a clean measure; later fixes looked at its misses. Two of the last three misses are right answers the checker did not recognise. About 5-10 s per loose sentence with the brain to itself on the Vega. Known weak spot: "and discord while you're there" sometimes gets a question back. For the next honest score, write new conversations first.

The planner should use this same `Memory`.

## Where things stand

| Piece | State |
|---|---|
| Commands, typos, casual speech | Done, 109-110 of 110 routing cases (the brain's answers vary a little between runs) |
| Loose follow-ups (`core/understanding.py`) | Done, see above |
| App history from GNOME's log (`core/app_history.py`) | Done, answers checked against the real log |
| Habits (`core/habits.py`): notice, suggest a protocol, remember the answer, offer at that hour | Done, replayed on real history |
| System health and heads-ups (`core/health.py`) | Done |
| Safety gate for every action (`core/safety.py`) | Done |
| Building blocks + planner (the vision) | **Written, not tested or connected** (see above) |
| Better brain | Researched, not started |
| GPU heat | **On hold**, ideas only, no code until the user picks |
| Floating pill, voice | After the above |

What today still falls short of the vision: about 50 separate actions, each wired by hand into `core/commander.py` and one long prompt. `PLAN` writes all steps up front and cannot react to what a step returns. The agent loop in `nova_linux/agent/loop.py` (one step, look at the result, decide again) is written and tested but not connected to anything.

## Next, in this order

### 1. Building blocks (Phase I of `docs/plans.md`, for Linux)

- [x] `core/tools.py`: a registry. One entry per block: name, one-line description, typed parameters, function, risk. **Every block returns data**, not only a spoken sentence, so the next step can use it.
- [x] 16 blocks written. The original list was: `find_files` (name, type, date, place), `read_file`, `write_file`, `move_file`, `open` (app, file, folder or link), `close_app`, `running_apps`, `app_history`, `system_health`, `web_search`, `read_page`, `remember` / `recall`. Existing code already does most of these.
- [x] Blocks that write, move or delete have a guard from `core/safety.py`, which the loop checks before each call. The guards still need unit tests.
- [ ] `remember` / `recall` have no block of their own yet; they go through `command`.
- [ ] Safe to do from a cloud session: pure Python with fakes in the tests.

### 2. The planner loop

- [ ] Test and connect `core/agent.py`: goal → pick ONE block → run → look at the result → next, or answer. Limit 12 steps.
- [ ] Note two safety modules exist: `nova_linux/risk.py` (used by the older `AgentLoop`) and `core/safety.py` (used by commands and `core/agent.py`). Merge them, and the two loops, into one.
- [ ] Order of routing: instant rules → loop. The old `PLAN` goes away.
- [ ] New test file of **unseen** goals: requests nobody wrote code for. This score is the measure of "smart". Start with the four examples above.

### 3. Make the 4B brain reliable enough for the loop

Researched 2026-12-25. Best value first:

- [ ] **Enforce the format.** Written for the loop (`next_step`), not yet run with the brain. Ordinary commands still only ask for "a JSON object". With required fields, a missing name or invented action cannot happen (wrong values still can).
- [ ] **Show fewer tools.** Only the 5-8 blocks that fit the request, as [TinyAgent](https://arxiv.org/abs/2409.00608) does.
- [ ] **Remember what worked.** Save solved goals with their steps and show the 2-3 most similar as examples. [Agent Memory Distillation](https://arxiv.org/abs/2608.07169) did this with 4-8B models and no training: +27, +11 and +3 points on three tool benchmarks; 4B models gained most. Their examples came from a stronger model, so write the first set by hand or with Claude.
- [ ] Later: fine-tune on NOVA's own logs ([FunctionGemma](https://ai.google.dev/gemma/docs/mobile-actions) went from 58% to 85% on phone actions).

### 4. Learning on its own

- [x] Habits → protocol suggestions.
- [ ] Turn a goal the loop solved twice into a named skill, after asking.
- [ ] Morning briefing from habits and health. The user wants a say in what it contains.
- [ ] Start NOVA at login (systemd user service). Until then habit offers and heads-ups only appear while NOVA is running.

### 5. Then

- [ ] GPU heat (below), floating pill (PyQt under XWayland), voice pipeline.
- [ ] Log out and in once on the laptop, then recheck window list, screenshots and minimise-all.

## GPU heat: ideas, nothing decided

The RX 6500M jumps from 70 to 100 °C within one brain call and once switched the laptop off. The Vega stays near 81 °C but is 2-3× slower.

1. **Do less work.** Items 3a and 3b shorten the prompt, so each burst is shorter. Helps everything, no hardware risk.
2. **Decider per job.** Short command and a cool card → RX 6500. Long job, game running, on battery, or warm card → Vega. It needs two brain servers, about 3-4 GB more RAM while both run.
3. **Small and big brain.** A tiny model on the Vega only routes; the RX 6500 wakes for real thinking.
4. **Gentler bursts.** Smaller batch size in llama.cpp, so the card heats more slowly.
5. **Lower power or clock limit** on the RX 6500 during brain work. Needs root once.
6. **Cooling:** clean the vents, hard surface, HP "cool" power profile.

Suggested: 1 and 4 first (measure them), then 2.

## Rules for any session

- Linux code goes in `linux/`; Windows code in the repo root stays unchanged.
- Front ends call `Commander.handle()`, not `process()`.
- Never run long brain tests on the RX 6500. Use `NOVA_BRAIN_DEVICE=Vulkan0 NOVA_BRAIN_MEM=6G linux/bin/nova-brain`.
- Commands for starting, stopping and testing NOVA: `linux/commands.md`.
- Tests that open real windows: tell the user first. `bench/live_system.py` needs their permission for each run.
- Gemini: free tier only. Never read the prepaid key.
- Unit tests: `pip install pytest psutil requests pyyaml`, then `cd linux && pytest`. These work in the cloud. The brain, `bench/` and anything using GNOME need the laptop; say so when something was not tested there.
- Commit locally on the laptop; the user pushes.
