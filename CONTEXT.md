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
| LLM | Google Gemini 2.5 Flash (intent routing + answers) |
| HUD | PyQt6 floating pill overlay |
| OS | Windows 11, Python 3.10+ |

---

## Project Structure
```
c:\projects\NOVA\
├── main.py                          # Entry point, full pipeline orchestration
├── config/
│   ├── config.yaml                  # All settings (tts rate, model, wake word, etc.)
│   ├── settings.py                  # Typed config loaders
│   └── api_keys.py                  # Gemini API key (env var)
├── core/
│   ├── commander.py                 # ★ Central router — regex → Gemini → dispatch
│   ├── llm_manager.py               # Gemini API: get_intents() + generate_response()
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
    ├── learned_locations.json
    ├── learned_apps.json
    ├── quick_urls.json
    ├── protocols.json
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
      └─ llm.get_intents()             # Gemini → list of {action, parameters, response_text}
  → _dispatch() per intent
  → CommandResult(success, message, needs_speech, speech_text)
  → TTS speaks if hud.tts_enabled and needs_speech
```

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
**Pill states:**
- IDLE: 340×36px, bottom-right corner, shows status dot + text
- ACTIVE: 660×140px (chat) or 660×320px (settings), expands on hover

**Structure:**
```
NOVAHud (QWidget)
├── _pill_row          # dot, status text, mute/monitor/dnd icons, close btn
└── _expansion (hidden when idle)
    ├── separator line
    ├── _tab_strip     # [chat] [settings] tabs
    └── _tab_stack (QStackedWidget)
        ├── [0] _chat_panel
        │     ├── _msg_old  TypewriterLabel  (dim, previous response)
        │     ├── _msg_new  ScrollableMessage (bright, current response, scrollable)
        │     └── HUDInput  ("> type a command...")
        └── [1] _settings_panel (SettingsPanel)
              ├── Controls tab: mode toggle, TTS rate, LLM model, wake word, title
              └── Data tab: learned locations/apps/protocols/URLs with delete buttons
```

**Key behaviours:**
- Hover → expand, mouse leave → 5s timer → collapse
- NOVA typing → hold open, collapse 5s after done
- Settings tab → 320px height; chat tab → 140px (fixed, no dynamic resize)
- Startup: 800ms suppress on enterEvent to prevent auto-expand on launch
- `hud_prefs.json` persists: muted, monitor_on, dnd, forced_mode
- `update_config(key_path, value)` — thread-safe yaml write with Lock

**Bus signals (HUDBus):**
`status_changed`, `nova_spoke`, `user_spoke`, `typing_update`, `expand_toggle`,
`hide_hud`, `command_entered`, `tts_toggled`, `monitor_toggled`, `dnd_toggled`,
`show_suggestion`, `mode_forced`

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
| `protocols.json` | protocol name | list of step strings |
| `hud_prefs.json` | various | muted, monitor_on, dnd, forced_mode |
| `config.yaml` | nested keys | tts.rate, llm.model, wake_word.mode, user_profile.title, etc. |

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

## Bugs Fixed (this session)
- "search it" → searched literal "it" (fixed `_SUBJECT_IT_PATTERN` in preprocessor)
- `NameError: stripped` in `_do_open_in_vscode`
- Research confirmation loop (removed `_pending_research`, fires directly)
- HUD opened too large on startup (800ms `_initializing` guard)
- HUD expanded when typing (removed `size_changed` → `_fit_to_content` connection)
- HUD stays 140px for chat, 320px for settings (no dynamic resize)
- `_pending_memory_edit` collision (warns before overwriting)
- Silent URL overwrite (added `_pending_overwrite_url` confirm flow)
- Duplicate protocol steps (`add_protocol_step` dedup check)

---

## Next Planned: Edge AI Integration
User wants to test running a local on-device model (Edge AI) as an alternative to Gemini API calls. Integration point would be `llm_manager.py` — swap or supplement `get_intents()` / `generate_response()` with a local model inference call.

Candidates to evaluate: Phi-3 Mini, Gemma 2B, Mistral 7B (via llama.cpp / ollama).
