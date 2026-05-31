# NOVA — Project Context (for new sessions)

## What is NOVA
A Windows voice-activated desktop automation assistant. The user speaks a command, NOVA routes it, executes system actions, and responds via TTS + a floating HUD overlay.

**User:** Reshal (developer, addressed as "Sir"). Quality-first approach — fix bugs before adding features.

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
      ├─ local regex _patterns         # ~80% of commands matched here, no API call
      │     └─ if ANSWER action → fall through to LLM
      ├─ forced_mode check (HUD)       # convo/search/research override
      ├─ _is_conversational_followup() # skip intent parse for follow-up questions
      └─ llm.get_intents()             # dual-backend → list of {action, parameters, response_text}
  → _dispatch() per intent
  → CommandResult(success, message, needs_speech, speech_text)
  → TTS speaks if hud.tts_enabled and needs_speech
```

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
- Strips politeness: "can you please", "hey nova", "thanks"
- Pronoun resolution: "open it" → last opened path, "research on it" → last subject
- Normalises hyphens/underscores to spaces in name-like tokens
- Skips URLs and absolute paths

---

## Commander Pending States
Multi-turn state machine — checked at top of `process()` in this order:
1. `nevermind` → clears all pending states
2. `_pending_overwrite_url` — URL already exists, awaiting yes/no
3. `_pending_suggestions` — startup routine yes/no
4. `_pending_path_learn` — user supplying path for unknown folder
5. `_pending_app_learn` — user supplying exe path for unknown app
6. `_last_research_path` — "want me to open the research file?" yes/no
7. `_pending_search_result` — found folder, "open it?" yes/no
8. `_pending_memory_edit` — multi-turn memory edit (protocol step, profile field)

---

## LLM Routing Rules (Gemini prompt)
- `ANSWER` — knowledge from training data (facts, explanations, code help)
- `SEARCH_GOOGLE` — real-time data: prices, news, live scores, current events
- `RESEARCH` — only when user explicitly asks to compile/save findings
- `PLAN` — multi-step agentic goals

---

## Protocol Word Order Fix
Both `"run protocol X"` and `"run X protocol"` match the regex — either word order works.

---

## Config Keys Added (this session)
| Key | Default | Purpose |
|---|---|---|
| `llm.backend` | `auto` | `auto` / `local` / `gemini` |
| `llm.ollama_model` | `llama3.2:3b` | Ollama model name |

---

## GitHub
Repository: https://github.com/Resh19S/Neural-Orchestrator-for-Virtual-Assistance-NOVA-
Branch: master — latest push (v13.x, active development)

---

## New Modules (recent sessions)

### `core/intent_matcher.py`
Embedding-based fuzzy intent classifier. `sentence-transformers all-MiniLM-L6-v2` (~90MB).
- Warms up in background thread at startup (~1s), costs ~3-8ms per query
- ~100 anchor phrases covering every action type
- Pipeline position: regex → **fuzzy matcher** → LLM
- Handles typos, synonyms, missing apostrophes, alternate phrasing
- Threshold: 0.52 cosine similarity — below that falls through to LLM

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
  → regex / fuzzy / LLM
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
```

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

**Known bugs fixed:**
- `monitor_on`/`dnd` now read from `hud_prefs.json` directly at startup (not HUD instance — race condition)
- Tier 1 slug normalisation strips `…` and `-` suffixes so truncated VS Code titles don't bypass cooldown
- Both raw slug and confirmed_slug written to cooldowns after Tier 2 fires

---

## Bugs Fixed (all sessions)
- "search it" → searched literal "it" (fixed `_SUBJECT_IT_PATTERN` in preprocessor)
- `NameError: stripped` in `_do_open_in_vscode`
- Research confirmation loop (removed `_pending_research`, fires directly)
- HUD opened too large on startup (1500ms `_initializing` guard + `_expand()` check)
- HUD dynamic sizing: `ScrollableMessage` emits `content_height_changed`, window grows/shrinks live
- `_msg_old` overlapping `_msg_new` (converted to plain `QLabel` with elide, fixed height 18px)
- After collapse+reopen, chat restored to wrong height (`_last_content_h` persists across collapse)
- `_pending_memory_edit` collision (warns before overwriting)
- Silent URL overwrite (added `_pending_overwrite_url` confirm flow)
- Duplicate protocol steps (`add_protocol_step` dedup check)
- "run work protocol" took 3-5s (regex only matched `run protocol X`, not `run X protocol`)
- Ollama timeout too short for cold CPU load (bumped to `max(config.timeout, 25.0)`)
- Settings panel squished (SETTINGS_H bumped to 460px)
- Ravenfield exe path wrong in config.yaml (corrected to `C:/games/Ravenfield/ravenfield.exe`)
- `"whats on my screen"` → ANSWER instead of READ_SCREEN (Whisper drops apostrophes, fixed `what(?:'?s|\s+is)`)
- `"forget the opera preference"` → no match (fuzzy token matching in `forget_by_content`)
- `"list all memories"` regex miss (expanded SESSION_MEMORY list patterns)
- `"from now on always..."` → PERSONALITY_CHANGE instead of SESSION_MEMORY (added explicit save pattern before PC)
- `"show all memories"` → MINIMIZE_ALL collision (tightened MINIMIZE_ALL to require "windows" after "show all")
- `sentence_transformers` missing in NOVA venv (was only in system Python, now installed in venv)
- Activity monitor `enabled` always `False` at startup (read from HUDBridge not NOVAHud — now reads hud_prefs.json)
- Activity monitor DND ignored at startup (same race condition — fixed same way)
- Tier 2 vision called repeatedly on same window (cooldown set after Tier 2 instead of before — fixed)
- VS Code truncated title bypassed cooldown (`…` suffix made slug different every tick — now normalised)
- BBC Sport articles not detected (article title had no keywords — URL domain fallback via UIAutomation added)
- DND ON yet suggestion fired (hud_prefs.json `dnd:true` not reaching activity_monitor at init — fixed)
- `"open my github profile"` → opened `https://github.com` instead of `https://github.com/Resh19S` — three root causes: fuzzy matcher used `OPEN_URL` not `OPEN_URL_SHORTCUT`; regex extracted `"github profile"` instead of `"my github"`; `fuzzy_lookup` substring match picked shorter key over more specific one — all fixed
- All browser focus calls hardcoded to `"Chrome"` — silently failed for Opera users; now tries Chrome → Opera → Edge → Firefox → Brave in order

---

## LLM Routing Stats (last 3 days, 46 routing events)

| Layer | Count | % | Notes |
|---|---|---|---|
| Regex | 33 | 72% | Zero cost, <1ms |
| Conversational follow-up | 4 | 9% | Regex-detected ANSWER → `generate_response()` direct |
| Fuzzy matcher | 2 | 4% | Zero API cost, ~5ms |
| Ollama | 2 | 4% | Both timed out (cold CPU), fell to Gemini |
| Gemini direct | 5 | 11% | No local match, compound/PLAN commands |

**Ollama success rate: 0%** — both calls hit cold-load timeout. Warm Ollama (used earlier in same session) would succeed.

**Gemini token usage (97 calls, ~3 days):** ~107,500 tokens total — ~10.7% of free tier daily quota spread over 3 days. ~$0.008 paid cost. Activity monitor Tier 2 was the dominant driver (~49% of tokens) — cooldown bugs now fixed.

**How to identify which backend handled a command in logs:**
- `Local pattern matched` → regex, no LLM
- `IntentMatcher: matched` → fuzzy, no LLM
- `get_intents: using Ollama` → Ollama
- Gemini HTTP call with no Ollama line → Gemini
- `Conversational follow-up` → `generate_response()` direct to Gemini

---

## PLAN Pipeline — Verified Working

`"search for the best FastAPI alternatives and tell me what's new"` confirmed pipeline:
```
No local match → LLM → PLAN (2 steps)
  Step 1: SEARCH_GOOGLE "best FastAPI alternatives" → browser opened
  Step 2: READ_SCREEN (3.5s wait + browser focus) → Gemini vision reads results
  Answer from vision — NOT from training data
```
Gemini answered from what was on screen, not from training knowledge. Pipeline matches README description exactly.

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

---

## Smart App/URL Resolver — Current State (`system_control/apps.py` + `core/commander.py`)

Unified resolution chain for all `"open X"` commands. Priority order:

```
1. learned_apps.json          — previously saved path (exe, shell: URI, or url:)
2. APP_REGISTRY whitelist     — known apps (Claude, ChatGPT, Opera, Discord, Steam etc)
3. find_app_exe()             — filesystem search (Program Files, AppData, Start Menu)
                                + Store app fallback via Get-StartApps (PowerShell)
4. quick_urls.json            — saved URL shortcuts
5. _WEB_SERVICE_MAP           — 30 built-in web fallbacks (notion, figma, spotify etc)
6. Two-option ask             — "Want me to open X.com, or do you have a local path?"
```

**Learning behaviour:**
- Desktop app found via filesystem → saved to `learned_apps.json` as exe path
- Store app found via Get-StartApps → saved as `shell:AppsFolderAppID`
- Web fallback used → saved as `url:https://...`
- User provides path → saved and opened immediately
- All saved entries → instant on next call, no search

**Key insight:** NOVA knows *how* you access each service — app or browser. `"open claude"` opens the desktop app. `"open chatgpt"` (no app installed) opens chat.openai.com. Never re-derives after first resolution.

**APP_REGISTRY additions:** Claude (Store), ChatGPT (Store), Opera, Opera GX
**Bugs fixed:**
- `"open claude"` → opened claude.ai URL instead of desktop app (URL shortcut fired before app check)
- All browser focus calls hardcoded to Chrome — now tries Chrome → Opera → Edge → Firefox → Brave
- `"open my github profile"` → opened github.com instead of github.com/Resh19S (3 root causes in fuzzy lookup, regex extraction, and fuzzy matcher anchors — all fixed)

---

## Bugs Fixed (all sessions)
- "search it" → searched literal "it" (fixed `_SUBJECT_IT_PATTERN` in preprocessor)
- `NameError: stripped` in `_do_open_in_vscode`
- Research confirmation loop (removed `_pending_research`, fires directly)
- HUD opened too large on startup (1500ms `_initializing` guard + `_expand()` check)
- HUD dynamic sizing: `ScrollableMessage` emits `content_height_changed`, window grows/shrinks live
- `_msg_old` overlapping `_msg_new` (converted to plain `QLabel` with elide, fixed height 18px)
- After collapse+reopen, chat restored to wrong height (`_last_content_h` persists across collapse)
- `_pending_memory_edit` collision (warns before overwriting)
- Silent URL overwrite (added `_pending_overwrite_url` confirm flow)
- Duplicate protocol steps (`add_protocol_step` dedup check)
- "run work protocol" took 3-5s (regex only matched `run protocol X`, not `run X protocol`)
- Ollama timeout too short for cold CPU load (bumped to `max(config.timeout, 25.0)`)
- Settings panel squished (SETTINGS_H bumped to 460px)
- Ravenfield exe path wrong in config.yaml (corrected to `C:/games/Ravenfield/ravenfield.exe`)
- `"whats on my screen"` → ANSWER instead of READ_SCREEN (Whisper drops apostrophes, fixed `what(?:'?s|\s+is)`)
- `"forget the opera preference"` → no match (fuzzy token matching in `forget_by_content`)
- `"list all memories"` regex miss (expanded SESSION_MEMORY list patterns)
- `"from now on always..."` → PERSONALITY_CHANGE instead of SESSION_MEMORY (added explicit save pattern before PC)
- `"show all memories"` → MINIMIZE_ALL collision (tightened MINIMIZE_ALL to require "windows" after "show all")
- `sentence_transformers` missing in NOVA venv (was only in system Python, now installed in venv)
- Activity monitor `enabled` always `False` at startup (read from HUDBridge not NOVAHud — now reads hud_prefs.json)
- Activity monitor DND ignored at startup (same race condition — fixed same way)
- Tier 2 vision called repeatedly on same window (cooldown set after Tier 2 instead of before — fixed)
- VS Code truncated title bypassed cooldown (`…` suffix made slug different every tick — now normalised)
- BBC Sport articles not detected (article title had no keywords — URL domain fallback via UIAutomation added)
- DND ON yet suggestion fired (hud_prefs.json `dnd:true` not reaching activity_monitor at init — fixed)
- `"open my github profile"` → opened wrong URL (3 root causes: fuzzy matcher action, regex extraction, fuzzy_lookup scoring — all fixed)
- All browser focus calls hardcoded to `"Chrome"` — now tries Chrome → Opera → Edge → Firefox → Brave
- `"open claude"` → opened URL instead of desktop app (URL shortcut fired before app registry check — fixed by unified resolver)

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

**Ordering fix:** Rich parse runs BEFORE conversational follow-up check — previously follow-up intercepted long sentences when last turn was ANSWER.

**Bugs fixed:**
- `"nova,im done..."` — `nova[\s,]+` prefix pattern now strips all variants (no space after comma)
- Rich parse returning `None` (nothing actionable) → falls through to `get_intents()` correctly

---

## Bugs Fixed (all sessions)
- "search it" → searched literal "it" (fixed `_SUBJECT_IT_PATTERN` in preprocessor)
- `NameError: stripped` in `_do_open_in_vscode`
- Research confirmation loop (removed `_pending_research`, fires directly)
- HUD opened too large on startup (1500ms `_initializing` guard + `_expand()` check)
- HUD dynamic sizing: `ScrollableMessage` emits `content_height_changed`, window grows/shrinks live
- `_msg_old` overlapping `_msg_new` (converted to plain `QLabel` with elide, fixed height 18px)
- After collapse+reopen, chat restored to wrong height (`_last_content_h` persists across collapse)
- `_pending_memory_edit` collision (warns before overwriting)
- Silent URL overwrite (added `_pending_overwrite_url` confirm flow)
- Duplicate protocol steps (`add_protocol_step` dedup check)
- "run work protocol" took 3-5s (regex only matched `run protocol X`, not `run X protocol`)
- Ollama timeout too short for cold CPU load (bumped to `max(config.timeout, 25.0)`)
- Settings panel squished (SETTINGS_H bumped to 460px)
- Ravenfield exe path wrong in config.yaml (corrected to `C:/games/Ravenfield/ravenfield.exe`)
- `"whats on my screen"` → ANSWER instead of READ_SCREEN (Whisper drops apostrophes, fixed `what(?:'?s|\s+is)`)
- `"forget the opera preference"` → no match (fuzzy token matching in `forget_by_content`)
- `"list all memories"` regex miss (expanded SESSION_MEMORY list patterns)
- `"from now on always..."` → PERSONALITY_CHANGE instead of SESSION_MEMORY (added explicit save pattern before PC)
- `"show all memories"` → MINIMIZE_ALL collision (tightened MINIMIZE_ALL to require "windows" after "show all")
- `sentence_transformers` missing in NOVA venv (was only in system Python, now installed in venv)
- Activity monitor `enabled` always `False` at startup (read from HUDBridge not NOVAHud — now reads hud_prefs.json)
- Activity monitor DND ignored at startup (same race condition — fixed same way)
- Tier 2 vision called repeatedly on same window (cooldown set after Tier 2 instead of before — fixed)
- VS Code truncated title bypassed cooldown (`…` suffix made slug different every tick — now normalised)
- BBC Sport articles not detected (article title had no keywords — URL domain fallback via UIAutomation added)
- DND ON yet suggestion fired (hud_prefs.json `dnd:true` not reaching activity_monitor at init — fixed)
- `"open my github profile"` → opened wrong URL (3 root causes: fuzzy matcher action, regex extraction, fuzzy_lookup scoring — all fixed)
- All browser focus calls hardcoded to `"Chrome"` — now tries Chrome → Opera → Edge → Firefox → Brave
- `"open claude"` → opened URL instead of desktop app (URL shortcut fired before app registry check — fixed by unified resolver)
- `"open game folder"` took 89 seconds — `_find_in` had no depth limit, now has Stage 1 direct drive root check (<1ms for `C:\game`)
- READ_NEWS read page too early — worldmonitor.app JS-heavy, wait bumped 4s → 8s + browser focus before capture
- `"nova,im done..."` prefix not stripped — `nova[\s,]+` now handles all no-space variants
- Rich parse intercepted by conversational follow-up when last turn was ANSWER — ordering fixed, rich parse runs first

---

## Next: Planned / In Progress
- **Sequence pattern learning (Phase B)** — NOVA learns co-occurrence habits, suggests proactively
- **Terminal execution (Phase A)** — run commands in Windows Terminal, read output back
- **Context graph hardening** — multi-clause noise (multiple side-effects in one preamble)
- **Gmail + Google Calendar** — voice-driven email/calendar (Phase E)
- **GPU inference** — waiting on Ollama Vulkan backend for RDNA2 (RX 6500M)
