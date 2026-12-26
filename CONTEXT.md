# NOVA — Project Context (for new sessions)

## What is NOVA
A Windows voice-activated desktop automation assistant. The user speaks a command, NOVA routes it, executes system actions, and responds via TTS + a floating HUD overlay.

**User:** Reshal (developer, addressed as "Sir"). Quality-first approach — fix bugs before adding features.

---

## Linux Port — In Progress (branch `claude/nova-linux-advanced-1766200000`)

> **Picking up work? Read [`docs/plans_linux.md`](docs/plans_linux.md) first:** the vision, what is done, what is next, and the rules. Newest work: the general planner (`linux/core/tools.py`, `linux/core/agent.py`) is written but not tested or connected yet.

NOVA is moving to the user's Fedora 44 laptop (GNOME 50 on Wayland, Ryzen 5 5600H, 14 GB RAM, RX 6500M 4 GB + Vega iGPU). **Everything Linux-only lives in `linux/`**; the Windows code described in the rest of this file is unchanged and is the reference. Full design, benchmarks and test results: `linux/DESIGN.md`.

**Why:** Gemini became prepaid (~500 INR/month), which is too expensive. The Linux build uses a **local model**, and Gemini only as a free-tier fallback (max 40 calls/day). The prepaid key is never read on Linux.

| Layer | Linux |
|---|---|
| Brain | Qwen3.5 4B (Q4_K_M) on the RX 6500 via llama.cpp Vulkan (`linux/bin/nova-brain`, port 8090); reads images too (vision projector) |
| Speech-to-text | whisper.cpp large-v3-turbo on the Vega iGPU (built and timed, not wired in yet) |
| Desktop control | computer-use-linux (AT-SPI MCP server) + its GNOME Shell extension |
| Browser goals | browser-use, handed whole goals; risky goals (login, payment, messages, forms) need confirmation twice |
| Apps / files / volume / clipboard | `.desktop` entries, `gio open`, `wpctl`, `wl-clipboard` |
| Search / news / research | Bing results + page text + RSS, summarised by Qwen (no browser screenshots) |
| Entry point | `python3 linux/main.py` (text REPL until the voice pipeline is ported) |

**Status (2026-12-25):** Windows brain ported (commander, memory, protocols, workspaces, quick URLs, context). Windows data migrated (`C:\` → `/mnt/windows`). Tests: unit 129/129, routing 109/110 (`linux/bench/capabilities.py`, on the Vega; the miss was a timeout on the first call), live actions 34/36 (`linux/bench/live_system.py`; the 2 failures need one log out and in for the GNOME extension).

**Not ported yet:** wake word, voice capture, TTS, the HUD/floating pill.

**Typo tolerance:** `linux/core/spell.py` snaps misspelled app/folder/protocol/workspace names to known ones and retries the regex layer with fixed command words, all locally in ~1 ms ("opin oper" → Opera).

**Casual speech** (`linux/core/casual.py`): fillers stripped ("uh yo open discord rn"), vague volume ("make it really loud"), bare verbs ask back ("open" → "Open what?"), honest "can't do that yet" for Wi-Fi / Bluetooth / brightness / reminders, refusals for "close everything" and bulk delete.

**Conversation history:** front ends must call `Commander.handle()`, not `process()`. `handle()` records the turn; without it "close it" and "and what about france" cannot work.

**Loose follow-ups** (`linux/core/understanding.py`): "nah chill can go too", "bring that back". Facts of the conversation live in RAM only; the brain completes the sentence, code checks every name in it, and NOVA asks when several things fit. Scored by `linux/bench/context.py`.

**App history** (`linux/core/app_history.py`): GNOME runs each app in its own systemd unit, and the user journal keeps every start and stop. NOVA reads that live (nothing copied): "what was I using last night", "how long was I on roblox yesterday", "when did I last open discord", "what do I usually open", "open the app that was open last night", "reopen everything I had open before the restart". Several candidates → NOVA asks which. "Open" means running, not in front: a background Discord counts. Files opened from the Files app (e.g. LibreOffice) are logged under Files.

**Habits** (`linux/core/habits.py`): apps opened together around the same time on 4 of the last 7 days → NOVA suggests a protocol. Yes saves it and NOVA offers it at that hour from then on; no is respected for 30 days; three refused offers in a row stop it. Shown at start-up and on "hi".

**System health** (`linux/core/health.py`): "how's my battery", "how hot is my laptop", "why is my laptop slow", "check my system". A background check sends a desktop notification for low battery, heat, full memory or a full disk.

**Safety gate** (`linux/core/safety.py`): every action passes it, including protocols and plans. Blocks keys and login files, asks before overwriting files or deleting protocols and workspaces. Deleting now moves to the Trash.

**Memory:** llama-server's RAM prompt cache defaults to 8 GB and caused the out-of-memory kills; `nova-brain` caps it at 768 MB.

**Known issue:** a game on the RX 6500 slows the brain ~7× (it shares the card). Normal apps don't. Proposed: game mode that moves the brain to the Vega.

**GPU heat (undecided, do not build yet):** the RX 6500M goes from 70 to 100 °C within one brain burst; on 2026-12-23 a long test made the driver power the laptop off. `core/thermal.py` pauses between requests, which is not enough on its own. **Never run a long brain test on the RX 6500**; use `NOVA_BRAIN_DEVICE=Vulkan0 NOVA_BRAIN_MEM=6G linux/bin/nova-brain` (Vega, about 81 °C peak, 2-3× slower). The user wants more ideas before choosing.

**Routing fixes found by the Linux tests** (likely also present on Windows): imperative "move X to Y" was stored as a location memory; "delete the folder X" hit the memory-forget pattern; underscores became spaces in names; "switch to research mode" started research; "save site.com as name" became a note; WRITE_FILE / SET_MODE / END_SESSION were missing from the intent prompt.

---

## Tech Stack
| Layer | Tech |
|---|---|
| Speech-to-Text | OpenAI Whisper (large-v3, GPU) |
| Wake word | Double-clap detection (RMS) or Vosk keyword |
| TTS | pyttsx3 (offline, Windows voices) |
| LLM — cloud | Google Gemini 2.5 Flash (intent routing + answers + vision) |
| LLM — local | Ollama + llama3.2:3b (Q4_K_M, CPU inference) |
| HUD | PyQt6 floating pill overlay |
| OS | Windows 11, Python 3.10+ |

---

## Project Structure
```
c:\projects\NOVA\
├── main.py                          # Entry point, full pipeline orchestration
├── config/
│   ├── config.yaml                  # All settings (tts rate, model, wake word, backend, etc.)
│   ├── settings.py                  # Typed config loaders
│   ├── api_keys.py                  # Gemini API key (env var / secrets.yaml)
│   └── secrets.yaml.example         # Template for secrets.yaml (gitignored)
├── core/
│   ├── commander.py                 # ★ Central router — regex → LLM → dispatch
│   ├── llm_manager.py               # Dual-backend: Gemini + Ollama, routing logic
│   ├── context_manager.py           # Conversation history (last N turns)
│   ├── input_preprocessor.py        # Strip politeness, resolve pronouns ("open it")
│   ├── memory_manager.py            # Unified store: protocols, locations, apps, profile
│   ├── location_memory.py           # learned_locations.json (folder name → path)
│   ├── app_memory.py                # learned_apps.json (app name → exe path)
│   ├── quick_urls.py                # quick_urls.json (name → URL)
│   ├── protocol_manager.py          # protocols.json (named action chains)
│   ├── behavior_tracker.py          # Startup suggestions from usage patterns
│   ├── search_history.py            # Logs Google/image searches
│   ├── workspace_manager.py         # Named workspace snapshots
│   └── activity_monitor.py          # Proactive monitor (optional)
├── hud/
│   ├── nova_hud.py                  # ★ PyQt6 HUD — pill widget, tabs, settings panel
│   └── hud_bridge.py                # Thread-safe bridge: main thread Qt ↔ worker thread NOVA
├── system_control/
│   ├── apps.py                      # open_app(), close_app(), open_in_vscode()
│   ├── browser.py                   # search_google(), open_youtube(), open_url()
│   ├── file_manager.py              # create/delete/move/find folders + files
│   ├── windows_control.py           # volume, screenshot, lock, shutdown
│   ├── clipboard.py                 # read/write/search clipboard
│   ├── screen_reader.py             # Screenshot → Gemini vision → text
│   ├── web_reader.py                # Fetch + summarise webpage content
│   └── news_sources.py              # Headline scraping
└── data/
    ├── learned_locations.json       # 28 entries — projects, nova, internship, rex, games, etc.
    ├── learned_apps.json            # ravenfield, vlc, steam, discord, opera
    ├── quick_urls.json              # github, perplexity, claude, gmail, localhost, etc.
    ├── protocols.json               # rest, work, morning, focus, dev, research mode, shutdown routine
    ├── workspaces.json              # dev, internship, gaming, research, chill
    ├── hud_prefs.json               # muted, monitor_on, dnd, forced_mode
    └── logs/nova.log
```

---

## Command Pipeline
```
voice input
  → input_preprocessor.preprocess()   # strip politeness, resolve "it/that" pronouns
  → commander.process()
      ├─ pending state checks          # confirmations, path/app learning, research follow-up
      ├─ greeting detection            # startup suggestion via BehaviorTracker
      ├─ rich_parse()                  # ★ runs FIRST — conversational multi-intent (>50 chars + transition markers)
      ├─ _needs_gemini(text)?
      │     YES → Gemini with get_rich_context()   # pronouns, follow-ups, narratives
      │     NO  → local regex _patterns            # short, clean, unambiguous commands only
      │               └─ if ANSWER → fall through to Gemini
      ├─ forced_mode check (HUD)       # convo/search/research override
      ├─ _is_conversational_followup() # skip intent parse, go direct to generate_response()
      └─ llm.get_intents(rich_context) # Gemini resolves pronouns + routes
  → _dispatch() per intent
  → CommandResult(success, message, needs_speech, speech_text)
  → TTS speaks if hud.tts_enabled and needs_speech
```

**`_needs_gemini(text)` — the hybrid filter (5 conditions, any one → Gemini):**
- `len > 6 words` — long commands likely have structure regex can't parse
- `it / that / this` — pronouns need conversation context to resolve
- `,` in text — preamble+command pattern (`"I downloaded X, search it"`)
- narrative words: `called, named, downloaded, moved, just, was, could, should, maybe, found, placed`
- Result: ~69% stay on regex fast-path (<1ms), ~31% go to Gemini with full context

---

## Dual-Backend LLM (llm_manager.py)

Three routing modes set via `config.yaml llm.backend` or HUD Settings → AI Backend:

| Mode | Behaviour |
|---|---|
| `auto` | OS/file/app intents → Ollama; ANSWER/RESEARCH/PLAN/READ_SCREEN → Gemini |
| `local` | Always Ollama; falls back to Gemini if Ollama is unreachable |
| `gemini` | Always Gemini (original behaviour) |

**Key classes:**
- `OllamaBackend` — pure stdlib REST client (`urllib`), no extra deps, hits `localhost:11434`
- `LLMManager` — owns both backends, `_use_local(action_hint)` decides per-call
- `_ollama_ok()` — lazy availability probe, cached after first check
- `set_backend(str)` — hot-swap at runtime from HUD signal
- `_warmup_ollama()` — background thread on startup, sends silent "hi" to load model into RAM

**Action routing sets:**
- `_LOCAL_ONLY_ACTIONS` — all OS/file/app/protocol/memory/workspace actions
- `_GEMINI_PREFERRED_ACTIONS` — ANSWER, RESEARCH, READ_SCREEN, READ_NEWS, PLAN

**Current limitation:** `get_intents()` calls `_use_local(action_hint=None)` — no hint before parse, so Ollama gets all ambiguous commands in `auto` mode. Pre-classification (sub-agent) is the roadmap fix.

**Ollama timeout:** 25s minimum (regardless of `config.yaml timeout`) to handle cold CPU load.

**Model:** `llama3.2:3b` Q4_K_M, 2GB, 100% CPU (RX 6500M not supported by Ollama ROCm on Windows yet). Warm inference ~2-5s. Gemini inference ~400-600ms.

---

## Key Action Types (VALID_ACTIONS)
`OPEN_APP`, `CLOSE_APP`, `SEARCH_GOOGLE`, `OPEN_YOUTUBE`, `OPEN_URL`, `OPEN_URL_SEARCH`,
`CREATE_FOLDER`, `CREATE_FILE`, `WRITE_FILE`, `DELETE`, `MOVE_FILE`, `OPEN_FILE`, `LIST_FILES`,
`OPEN_FOLDER`, `OPEN_IN_VSCODE`, `FIND_FOLDER`,
`SCREENSHOT`, `SET_VOLUME`, `LOCK`, `SHUTDOWN`, `RESTART`, `MINIMIZE_ALL`,
`CLIPBOARD_READ/WRITE/SEARCH/PASTE/CLEAR`,
`ANSWER`, `SEARCH_GOOGLE` (real-time), `RESEARCH` (compile + save to file),
`READ_SCREEN`, `READ_NEWS`,
`EXECUTE_PROTOCOL`, `SAVE_PROTOCOL`, `LIST_PROTOCOLS`,
`MEMORY_OP`, `PERSONALITY_CHANGE`,
`WORKSPACE_LOAD/SAVE/OP`,
`SAVE_URL`, `OPEN_URL_SHORTCUT`, `URL_OP`,
`SEARCH_HISTORY_QUERY`, `SET_MODE`, `PLAN`, `END_SESSION`, `UNKNOWN`

---

## HUD (nova_hud.py) — Current State

**Geometry constants:**
- `PILL_W/H` = 340×36px (idle)
- `ACTIVE_W` = 660px
- `CHAT_MIN_H` = 160px, `CHAT_MAX_H` = 340px (dynamic — grows with response)
- `SETTINGS_H` = 460px

**Structure:**
```
NOVAHud (QWidget)
├── _pill_row          # dot, status text, mute/monitor/dnd icons, close btn
└── _expansion (hidden when idle, fixed height = current_h - PILL_H)
    ├── separator line
    ├── _tab_strip     # [chat] [settings] tabs
    └── _tab_stack (QStackedWidget)
        ├── [0] _chat_panel
        │     ├── _msg_old  QLabel (single elided dim line, previous response)
        │     ├── _msg_new  ScrollableMessage (scrollable, grows dynamically)
        │     └── HUDInput  ("> type a command...")
        └── [1] _settings_panel (SettingsPanel)
              ├── Controls tab: MODE / TTS SPEED / AI BACKEND / GEMINI MODEL / WAKE WORD / ADDRESS ME AS
              └── Data tab: learned locations/apps/protocols/URLs with delete buttons
```

**Dynamic chat sizing:**
- `ScrollableMessage.content_height_changed(int)` fires on every typewriter tick
- `NOVAHud._on_content_height()` recalculates window height, clamps to `[CHAT_MIN_H, CHAT_MAX_H]`
- `_last_content_h` stored so window restores correct size on re-expand after collapse
- Window resets to `CHAT_MIN_H` on every new command (`_on_user_spoke`)

**Key behaviours:**
- Hover → expand (guarded by 1500ms `_initializing` flag on startup)
- `_expand()` also checks `_initializing` directly — belt-and-suspenders
- Mouse leave → 5s timer → collapse
- NOVA typing → hold open, collapse 5s after done
- Settings tab → 460px height; never auto-collapses while settings open
- `hud_prefs.json` persists: muted, monitor_on, dnd, forced_mode
- `update_config(key_path, value)` — thread-safe yaml write with Lock

**Bus signals (HUDBus):**
`status_changed`, `nova_spoke`, `user_spoke`, `typing_update`, `expand_toggle`,
`hide_hud`, `command_entered`, `tts_toggled`, `monitor_toggled`, `dnd_toggled`,
`show_suggestion`, `mode_forced`, `backend_changed`

---

## Forced Mode (HUD Settings → Controls tab)
- `auto` — normal routing (regex → LLM intent)
- `convo` — every input goes straight to `llm.generate_response()`
- `search` — every input goes to `_do_search_google()`
- `research` — every input goes to `_do_research()`
- Voice commands: `"switch to convo mode"`, `"search mode"`, `"auto mode"`, etc. → `SET_MODE` action
- Persisted in `hud_prefs.json["forced_mode"]`

---

## Memory / Data Files
| File | Key | Value |
|---|---|---|
| `learned_locations.json` | folder name | absolute path |
| `learned_apps.json` | app name | exe path |
| `quick_urls.json` | name | `{url, tags}` |
| `protocols.json` | protocol name | list of intent dicts |
| `workspaces.json` | workspace name | `{apps, folders, urls, vscode}` |
| `hud_prefs.json` | various | muted, monitor_on, dnd, forced_mode |
| `config.yaml` | nested keys | tts.rate, llm.model, llm.backend, llm.ollama_model, wake_word.mode, user_profile.title, etc. |

---

## Input Preprocessor (input_preprocessor.py)

- Strips politeness: "can you please", "hey nova", "morning nova", "good afternoon nova", "thanks"
- Pronoun resolution: "open it" → last opened path, "research on it" → last subject
- `_SUBJECT_MORE_GUARD`: skips pronoun substitution when input contains `more...this/that` or `explain/elaborate/tell me` — prevents "explain more about this" from resolving to the last command target
- Normalises hyphens/underscores to spaces in name-like tokens
- Skips URLs and absolute paths

---

## Commander Pending States
Multi-turn state machine — checked at top of `process()` in this order:
1. `nevermind` → clears all pending states
2. `_pending_overwrite_url` — URL already exists, awaiting yes/no
3. `_pending_suggestions` — startup routine yes/no
4. `_pending_path_learn` — user supplying path or **location hint** for unknown folder
5. `_pending_app_learn` — user supplying exe path for unknown app
6. `_pending_app_url_choice` — user chose app vs browser for a new app
7. `_last_research_path` — "want me to open the research file?" yes/no
8. `_pending_search_result` — found folder, "open it?" yes/no
9. `_pending_memory_edit` — multi-turn memory edit (protocol step, profile field)
10. `_pending_rich_suggestion` — rich parse offered a protocol/action, awaiting yes/no

**Location hint handling in `_pending_path_learn`:**
When NOVA can't find a folder and asks "do you know where it is?", the user can reply with a location hint instead of a full path:
- `"it should be in Old Laptop Backup folder"` → extracts `"Old Laptop Backup"`, looks it up in memory/drives, calls `_find_in(folder_name, hint_path)` directly
- `"search in X folder it must be there somewhere"` → same — trailing noise stripped
- Only falls through to ask for a full path if the hint doesn't resolve

---

## LLM Routing Rules (Gemini prompt)
- `ANSWER` — knowledge from training data (facts, explanations, code help)
- `SEARCH_GOOGLE` — real-time data: prices, news, live scores, current events
- `RESEARCH` — only when user explicitly asks to compile/save findings
- `PLAN` — multi-step agentic goals

---

## Config Keys
| Key | Default | Purpose |
|---|---|---|
| `llm.backend` | `auto` | `auto` / `local` / `gemini` |
| `llm.ollama_model` | `llama3.2:3b` | Ollama model name |

---

## GitHub
Repository: https://github.com/Resh19S/Neural-Orchestrator-for-Virtual-Assistance-NOVA-
Branch: master — latest push (v13.x, active development)
Branch: `claude/nova-linux-advanced-1766200000` — Linux port (`linux/`); worked on locally as `nova-linux-browser`, pushed manually by the user

---

## New Modules (recent sessions)

### `core/intent_matcher.py`
Embedding-based fuzzy intent classifier. `sentence-transformers all-MiniLM-L6-v2` (~90MB).
- Module still loaded at startup (warmup thread runs) but **no longer called in routing**
- Removed from pipeline after field test showed 17% accuracy on ambiguous inputs — was primary source of wrong routing
- `_resolve_fuzzy_params` and related helpers kept in file for reference

### `core/session_memory.py`
Cross-session persistent memory. `data/session_memory.json`.
- Entry types: `preference`, `fact`, `correction`, `context`
- Scored retrieval: `recency*0.4 + frequency*0.6`, top 15 injected into every LLM prompt
- Auto-detect: fires on ANSWER dispatch, detects save-worthy phrases silently
- Voice: `"remember that X"`, `"forget X"`, `"what do you remember"`
- Max 200 entries, prunes lowest-scored on overflow
- Async writes, never blocks pipeline

### `core/context_graph.py`
Real-time working state tracker. `data/context_graph.json`.
- Tracks: `active_focus` (project + path), `active_mode` (protocol name), `pending_threads`
- Auto-updated from: OPEN_FOLDER, OPEN_IN_VSCODE, EXECUTE_PROTOCOL, research start/complete, activity_monitor
- `infer_focus_from_path()` extracts project name from any folder path
- Context block injected into LLM system prompt alongside session memory
- Async writes, never blocks

---

## Updated Pipeline (input_preprocessor.py)

Step 0 added — **Intent Extractor**:
```
raw text
  → extract_intent()          # splits noise preamble from command
      ├─ context clause        → saved to session_memory + context_graph (background)
      │                        → if MEMORY_OP pattern matches, dispatched immediately
      │                          (e.g. "I moved internship to desktop" → updates learned_locations.json)
      └─ command clause        → continues through normal pipeline
  → politeness strip
  → pronoun resolution
  → separator normalization
  → _needs_gemini()? → Gemini with rich context / regex fast-path
```

Handles:
- `"I'll be working on Nova today, open nova folder"` → saves focus, routes clean command
- `"just a heads up I moved internship to desktop, open it"` → updates location, opens new path
- `"by the way I prefer dark themes, search pytorch docs"` → saves preference, searches
- `"ill be focusing on rex today so open rex in vscode"` → saves focus, opens in vscode
- Whisper no-apostrophe variants: `"ill be"`, `"whats"` handled throughout

---

## LLM System Context (what Gemini/Ollama sees at every call)
```
[user profile block]
[session memory block]     ← top 15 scored entries from session_memory.json
[context graph block]      ← active_focus, active_mode, pending_threads
[rich context block]       ← last 3 turns + last referenced entity + last NOVA response
                              (get_rich_context() — used for pronoun/follow-up resolution)
```

**`get_rich_context()` vs `get_context_string()`:**
- `get_context_string()` — compact command history, used by rich_parse and generate_response
- `get_rich_context()` — richer block for intent parsing: includes last subject entity and last NOVA answer text, enabling Gemini to resolve "it/that/this" without Python heuristics

---

## Activity Monitor — Current State (`core/activity_monitor.py`)

Multi-category proactive detection. Watches window title every 15s.

**Categories + responses:**
| Category | Trigger | Suggestion |
|---|---|---|
| `study` | Wikipedia, tutorial, docs, educational YouTube | "Studying X? Want me to research in the background?" |
| `gaming` | Steam, game sites, gameplay YouTube | "Noticed you're looking at X. Want me to open the games folder?" |
| `news` | BBC, TechCrunch, Reuters, Hacker News | "Following X? Want me to pull a live briefing?" |
| `coding` | VS Code, GitHub, Stack Overflow | "Working on X? Want me to open it in VS Code?" |
| `entertainment` | Netflix, social media | Silent — context graph updated only |

**Two-tier detection:**
- Tier 1: keyword regex on window title (free, <1ms) — if miss, reads browser URL via Windows UIAutomation
- Tier 2: Gemini vision call — only fires when Tier 1 passes, max 20 calls/day
- Cooldown: 30 min per topic slug (normalised, first 40 chars to handle truncated titles)
- Cooldown set at Tier 1 pass (before Tier 2) — prevents repeated vision calls on same window

---

## Rich Parse — Current State (`core/llm_manager.py` + `core/commander.py`)

Handles fully conversational commands that mix greetings, context, and actions.

**Trigger:** `_is_rich_command()` — input >50 chars AND contains transitional markers:
- `"done playing/working/watching"`, `"switching to"`, `"have to work/code"`
- `"for the next X hours"`, `"mind opening"`, `"going to code/work"`
- AND at least one command verb (`open`, `run`, `search`, `launch` etc)

**Pipeline:**
```
rich_parse() → Gemini returns:
  intents:       [structured action dicts] → dispatched immediately
  context_notes: ["done playing games", "switching to work"] → session_memory async
  suggestion:    {"text": "Should I run work protocol?", "action": "EXECUTE_PROTOCOL"}
                 → pending yes/no (_pending_rich_suggestion)
```

**Ordering:** Rich parse runs BEFORE conversational follow-up check — previously follow-up intercepted long sentences when last turn was ANSWER.

---

## Smart App/URL Resolver — Current State (`system_control/apps.py` + `core/commander.py`)

Unified resolution chain for all `"open X"` commands. Priority order:

```
1. learned_apps.json          — previously saved path (exe, shell: URI, or url:)
2. APP_REGISTRY whitelist     — known apps (Claude, ChatGPT, Opera, Discord, Steam, Teams, Docker etc)
3. find_app_exe()             — filesystem search (Program Files, AppData, Start Menu)
                                + Store app fallback via Get-StartApps (PowerShell)
4. quick_urls.json            — saved URL shortcuts
5. _WEB_SERVICE_MAP           — 30 built-in web fallbacks (notion, figma, spotify etc)
6. Two-option ask             — "Want me to open X.com, or do you have a local path?"
```

**APP_REGISTRY entries (notable):**
- Claude → `shell:AppsFolder\Claude_pzs8sxrjxfjjc!Claude`
- ChatGPT → `shell:AppsFolder\OpenAI.ChatGPT-Desktop_...!ChatGPT`
- Teams → `shell:AppsFolder\MSTeams_8wekyb3d8bbwe!MSTeams`
- Docker / Docker Desktop → `C:\Program Files\Docker\Docker\Docker Desktop.exe`
- Zoom → `shell:AppsFolder\Zoom.Zoom_ztvnmgcpfqnhp!Zoom`
- Opera, Opera GX, Discord, Steam, VLC, Spotify, Postman, PyCharm, Roblox, Roblox Studio

**Learning behaviour:**
- Desktop app found via filesystem → saved to `learned_apps.json` as exe path
- Store app found via Get-StartApps → saved as `shell:AppsFolderAppID`
- Web fallback used → saved as `url:https://...`
- User provides path → saved and opened immediately
- All saved entries → instant on next call, no search

---

## LLM Routing Stats

**Pre-hybrid field test (46 commands, old architecture):**

| Layer | Count | % | Accuracy | Notes |
|---|---|---|---|---|
| Regex | 33 | 72% | 76% | Fired confidently on things it shouldn't |
| Fuzzy matcher | 6 | 13% | **17%** | Primary source of wrong routing — removed |
| Gemini direct | 4 | 9% | **100%** | Never wrong when called |
| Pending state | 2 | 4% | 0% | Context hints not handled |
| Overall | 45 | — | **67%** | |

**Post-hybrid projected (same 46 commands):**

| Layer | Count | % | Notes |
|---|---|---|---|
| Regex fast-path | 31 | 69% | Short, clean, unambiguous only |
| Gemini with rich context | 14 | 31% | Pronouns, narratives, follow-ups |
| Projected accuracy | — | — | **~87-93%** |
| Gemini tokens/session | — | — | ~4,900 (20x free tier headroom at 10 sessions/day) |

**Ollama:** Removed from primary path — 0% success rate in field test (cold-start timeout). Still available as fallback if backend set to `local` or `auto` in config.

**How to identify routing in logs:**
- `Local pattern matched` → regex fast-path, no LLM
- `Sending to Gemini with rich context` → hybrid Gemini path
- `Conversational follow-up` → `generate_response()` direct
- `get_intents: using Ollama` → Ollama (only if backend=local/auto and Ollama warm)

---

## PLAN Pipeline — Verified Working

`"search for the best FastAPI alternatives and tell me what's new"` confirmed pipeline:
```
No local match → LLM → PLAN (2 steps)
  Step 1: SEARCH_GOOGLE "best FastAPI alternatives" → browser opened
  Step 2: READ_SCREEN (3.5s wait + browser focus) → Gemini vision reads results
  Answer from vision — NOT from training data
```

---

## HUD Icons Reference
| Icon | Name | What it does |
|---|---|---|
| Speaker | Mute | TTS on/off — NOVA still processes and shows responses, just doesn't speak |
| Eye | Activity monitor | Watches active window title every 15s — fires category-aware suggestions |
| Moon | Do Not Disturb | Silences suggestions without stopping monitor; context graph still updated |

---

## Docs
| File | Purpose |
|---|---|
| `docs/feature_list.md` | Full feature reference — every command, trigger, and output |
| `docs/plans.md` | Full roadmap — Phases A–I with complexity ratings |
| `docs/NOVA.md` | Developer capability reference + test commands |
| `README.md` | GitHub showcase — autonomous intelligence framing |
| `linux/DESIGN.md` | Linux port — design, model benchmarks, port mapping, test results, next steps |

---

## Field Test Results (latest session)

**What worked ✅**
- "open nova in vscode" — regex, instant
- "how are the system vitals" — ANSWER, correct
- "i wanted to study about YOLO model..." — RESEARCH, 5 sources, file saved
- "use vision" — fuzzy 1.00, READ_SCREEN correct
- "open claude and search youtube and search yolo models" — multi-intent, typo handled, all 3 fired
- "list files in game folder" / "list all files" — found C:\game correctly
- "create test29 folder in game folder and make x.txt in that" — PLAN → correct paths
- "list my protocols" / "run work protocol" — regex, instant
- "load my dev workspace" — correct
- "read my screen" — READ_SCREEN, read Perplexity page correctly
- "where is my F Drive folder" — found C:\Old Laptop Backup\F Drive
- "save that as a protocol called test" — saved 3-step protocol
- "open claude" — desktop app opened (not URL)

---

## Bugs Fixed (all sessions)

**Input understanding:**
- `"search it"` → searched literal "it" — `_SUBJECT_IT_PATTERN` in preprocessor
- `"try searching it"` → literal search — extended pattern to match `try searching/searching it`
- `"explain more about this"` → over-substituted last subject — `_SUBJECT_MORE_GUARD` skips pronoun resolution when input contains `more...this/that` or `explain/elaborate/tell me`
- `"afternoon nova open vscode"` → FIND_FOLDER — greeting before "nova" not stripped; added `[morning/afternoon/evening] nova` to `_POLITENESS_PREFIX`
- `"whats on my screen"` → ANSWER — fixed `what(?:'?s|\s+is)` for Whisper apostrophe drops
- `"i wanted to study about YOLO model i have a usecase related to it"` → topic included trailing clause — research regex now stops at: `i have/want/need/wanna`, `for a`, `my X has/wants/asked`, `related to it/my`, `have a usecase`
- `"from now on always..."` → PERSONALITY_CHANGE — added explicit save pattern before PC check
- `"show all memories"` → MINIMIZE_ALL collision — tightened MINIMIZE_ALL to require "windows"

**Routing / context:**
- **Fuzzy matcher removed from pipeline** — 17% accuracy on ambiguous commands; replaced with `_needs_gemini()` hybrid filter + Gemini with rich context (projected 87-93% accuracy)
- Gemini now receives `get_rich_context()` on every LLM call — includes last 3 turns, last referenced entity, last NOVA response — enabling it to resolve pronouns and follow-ups without Python heuristics
- Gemini intent prompt updated with explicit pronoun resolution rules: never pass `"it"/"that"/"this"` literally, strip preambles, resolve follow-ups using history
- `"run gaming from workspaces"` → WORKSPACE_SAVE — swapped pattern registration: `from workspaces` pattern now fires before generic `workspace` pattern
- `"run dev workspace"` → name=`"run dev workspace"` in fuzzy — added verb+suffix strip in `_resolve_fuzzy_params` for workspace/protocol actions (kept as safety net for any future fuzzy calls)
- `"set vol to 50"` → wrong params in fuzzy fallback — added `SET_VOLUME: "level"` to `_PARAM_KEY`
- `"it should be in Old Laptop Backup"` after failed FIND_FOLDER → asked for full path — `_pending_path_learn` now detects location hints, resolves via memory/drive scan, calls `_find_in` directly
- Rich parse intercepted by conversational follow-up when last turn was ANSWER — ordering fixed, rich parse runs first
- `"run work protocol"` took 3-5s — regex only matched `run protocol X`, not `run X protocol`
- `"i downloaded a file called X, search it"` → searched literally — now caught by `_needs_gemini()` (comma + pronoun), routed to Gemini with context which resolves "it" to X
- `"i downloaded a file called X, where is it"` → FIND_FOLDER with name=`"it"` — same fix

**Folder / file search:**
- `"search for a folde called F Drive"` → Google search — FIND_FOLDER pattern now typo-tolerant: `fold(?:er|e[rs]?)?`; placed before SEARCH_GOOGLE
- `"open game folder"` took 89s — `_find_in` had no depth limit; Stage 1 direct drive root check added (<1ms for `C:\game`)

**App resolution:**
- `"open claude"` → opened URL instead of desktop app — URL shortcut fired before app registry check; fixed by unified resolver priority
- `"open my github profile"` → opened github.com — three root causes: fuzzy matcher action, regex extraction, fuzzy_lookup scoring; all fixed
- Docker Desktop took ~3.5 min — not in APP_REGISTRY; added with direct exe path
- `"open teams"` → filesystem scan — Teams is a Store app; added as `shell:AppsFolder\MSTeams_...`
- All browser focus calls hardcoded to `"Chrome"` — now tries Chrome → Opera → Edge → Firefox → Brave

**HUD / system:**
- HUD opened too large on startup — 1500ms `_initializing` guard + `_expand()` check
- HUD dynamic sizing: `ScrollableMessage` emits `content_height_changed`, window grows/shrinks live
- `_msg_old` overlapping `_msg_new` — converted to plain `QLabel` with elide, fixed height 18px
- After collapse+reopen, chat restored to wrong height — `_last_content_h` persists across collapse
- Settings panel squished — SETTINGS_H bumped to 460px
- READ_NEWS read page too early — worldmonitor.app JS-heavy, wait bumped 4s → 8s + browser focus
- `"nova,im done..."` prefix not stripped — `nova[\s,]+` now handles all no-space variants

**Activity monitor:**
- `monitor_on`/`dnd` always False at startup — race condition; now reads `hud_prefs.json` directly
- Tier 2 vision called repeatedly on same window — cooldown now set before Tier 2 fires
- VS Code truncated title bypassed cooldown — `…` suffix normalised in slug
- BBC Sport articles not detected — URL domain fallback via UIAutomation added
- DND ON yet suggestion fired — `hud_prefs.json dnd:true` not reaching activity_monitor at init

**API / network:**
- Gemini 429 `RESOURCE_EXHAUSTED` (prepaid credits depleted) → NOVA said "trouble reaching network" — now says correct billing message; auto-switches to free-tier fallback key and retries transparently

**Other:**
- `NameError: stripped` in `_do_open_in_vscode`
- Research confirmation loop — removed `_pending_research`, fires directly
- `_pending_memory_edit` collision — warns before overwriting
- Silent URL overwrite — added `_pending_overwrite_url` confirm flow
- Duplicate protocol steps — `add_protocol_step` dedup check
- Ollama timeout too short — bumped to `max(config.timeout, 25.0)`
- `sentence_transformers` missing in NOVA venv — installed in venv

---

## Gemini Dual-Key Fallback (llm_manager.py + config/api_keys.py)

Primary key is prepaid (`gemini_api_key` in `secrets.yaml`). Free-tier key stored as `gemini_api_key_fallback`.

**Auto-switch behaviour:**
- Any 429 / `RESOURCE_EXHAUSTED` response → sets `__QUOTA_EXHAUSTED__` sentinel (distinct from `__NETWORK_ERROR__`)
- `_call_with_retry` and `_call_with_grounding` both detect quota exhaustion → swap `self.client` to fallback key mid-session → retry the same call transparently
- If both keys exhausted → NOVA says `"Gemini API credits are exhausted. Top up at ai.google.dev or check your billing."` (no more misleading "network error")
- `_using_fallback_key` flag prevents infinite retry loop between keys

**`api_keys.py`:**
- `get_gemini_api_key()` → primary key from `secrets.yaml` or `GEMINI_API_KEY` env var
- `get_gemini_fallback_key()` → fallback key from `secrets.yaml` or `GEMINI_API_KEY_FALLBACK` env var; returns `""` if not set (no error)

**`secrets.yaml` format:**
```yaml
gemini_api_key: <primary prepaid key>
gemini_api_key_fallback: <free-tier key>
```

---

## Known Remaining Edge Cases
- `"X could be in this or that folder"` — two candidate locations; hint extractor gets `"this or that"`. NOVA fails gracefully and asks for full path. Multi-branch hint search not yet implemented.
- Ollama cold-start timeout — 0% success in field test. Removed from default path; available via `backend: local` in config for warm sessions.
- `"open teams"` — routes to OPEN_URL_SHORTCUT (quick_urls match) instead of OPEN_APP. Teams is in APP_REGISTRY but URL shortcut fires first. Structural priority issue, not yet fixed.
- Fuzzy matcher module still loaded at startup (warmup thread runs, ~1s) — wasted. Can be disabled in config once hybrid is validated stable.

---

## Next: Planned / In Progress
- **Linux port** (`linux/`) — see `docs/plans_linux.md`: building blocks → planner loop → better 4B brain → GPU heat → floating pill → voice
- **Sequence pattern learning (Phase B)** — NOVA learns co-occurrence habits, suggests proactively
- **Terminal execution (Phase A)** — run commands in Windows Terminal, read output back
- **Context graph hardening** — multi-clause noise (multiple side-effects in one preamble)
- **Gmail + Google Calendar** — voice-driven email/calendar (Phase E)
- **GPU inference** — solved on Linux: llama.cpp Vulkan runs Qwen3.5 4B on the RX 6500M at ~480 tokens/s prompt, ~31 tokens/s reply (Windows still CPU-only)
