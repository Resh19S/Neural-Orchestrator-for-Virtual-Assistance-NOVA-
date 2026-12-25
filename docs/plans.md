# NOVA — Development Roadmap

---

## Frontend HUD *(do this first — changes everything about how NOVA feels)*

### Idle state — micro pill
A tiny always-on-top floating pill (~280×36px) anchored to the bottom-right corner. Just enough to show NOVA's current status:
- Grey pulse = listening for wake
- Green pulse = processing
- Short status text: `listening...` / `done` / last action in one line

No chrome, no titlebar, no resize handle. It should feel like a system indicator, not a window.

### Expanded state — triggered by hotkey (e.g. `Win+~` or user-defined)
Press the hotkey and the pill expands horizontally into a compact chat strip (~640×110px), still floating, still always-on-top:
- **Typing input bar** at the bottom — characters appear one at a time as you type, same pace feel as a chat app
- **Two message slots** above it — NOVA's last reply and the one before. Oldest fades slightly. No scroll, no history — just the two most recent. Clean.
- Press hotkey again (or `Escape`) to collapse back to the pill

### Behaviour details
- Clicking the pill also expands it
- NOVA's response text types in character-by-character (typewriter effect, ~30ms/char) to match TTS pace
- If TTS is speaking, a small animated waveform icon replaces the status dot
- `X` button only visible on hover in expanded state — doesn't kill the process, just hides to system tray
- Fully transparent background, slight frosted glass blur on Windows 11 (via `DwmExtendFrameIntoClientArea` or a tkinter/PyQt hack)

### Tech options
- **tkinter** — ships with Python, no extra deps, workable but ugly without effort
- **PyQt6 / PySide6** — clean, supports blur/transparency natively, `Qt.FramelessWindowHint` + `Qt.WindowStaysOnTopHint`
- **webview (pywebview)** — HTML/CSS frontend with Python backend, easiest to make look good fast

**Recommendation: PyQt6.** Best balance of native feel, transparency support, and staying in the Python ecosystem.

---

## Phase A — Terminal & Project Execution
*Unblocks "open X and run its startup commands" today*

| # | Task | What it does |
|---|---|---|
| A1 | `terminal_runner.py` | Open Windows Terminal in a directory, run arbitrary commands via `/K` flag |
| A2 | `project_inspector.py` | Detect project type from filesystem (package.json, requirements.txt, Makefile, docker-compose) → return startup command |
| A3 | `RUN_TERMINAL` action | Wire terminal runner into commander + LLM intent prompt |
| A4 | Session state object | Replace `_last_folder_context` string with `{"path", "project_type", "startup_cmd"}` so plan steps share typed context |

**Unlocks:** `open auth system in vscode and run its startup commands`

---

## Phase B — Deeper Project Integration

| # | Task | What it does |
|---|---|---|
| B1 | Run tests / build / stop | `run tests`, `build the project`, `stop the server` — mapped to detected project type |
| B2 | Terminal output reader | Capture stdout from terminal processes, surface errors/success back to NOVA |
| B3 | VS Code CLI commands | Open specific file, go to line, switch tab via `code --goto` |
| B4 | Git integration | `what branch am I on`, `commit with message X`, `show recent changes`, `git status` |
| B5 | Window management 2.0 | Move specific app to monitor 2, snap left/right, resize by name |

---

## Phase C — Intelligence Architecture

| # | Task | What it does |
|---|---|---|
| C1 | Claude API integration | Route `code`, `write`, `build`, `scaffold`, `draft` commands to claude-haiku-4-5 |
| C2 | File write skill | NOVA writes actual code/files to disk from Claude output |
| C3 | Multi-file project context | NOVA reads key project files before acting (package.json, main.py, etc.) |
| C4 | Agentic loop | NOVA runs a task, checks output, retries on failure — not just fire-and-forget |
| C5 | Self-correction | If terminal returns an error, NOVA reads it and suggests or auto-applies a fix |

**Unlocks:** `scaffold a 2FA auth project in the internship folder` → Claude writes files → NOVA creates them

---

---

## Further Ideas — Making NOVA Genuinely Intelligent

---

### Context & Memory

**Persistent session memory** ⭐
NOVA currently forgets everything on restart. Add a session journal — what was opened, what commands ran, what errors occurred. On next startup: *"Last session you were working on Rex-aigenthix. Resume?"*

**Project-aware context** ⭐
When NOVA opens a VS Code project, it automatically reads README + package.json + recent git log. It now "knows" the project before you ask anything. Ask `what is this project` and it answers from those files, not the internet.

**Cross-session task memory**
*"Remind me to push the auth branch before I shut down"* — NOVA saves a task, checks on shutdown, and either reminds you or blocks.

---

### Proactive Intelligence

**Error detection** ⭐
NOVA watches terminal output in the background. If it sees `ERROR`, `FAILED`, `Exception` — it proactively says *"Looks like something failed in the terminal, want me to read it?"* This is the leap from "tool you talk to" to "assistant watching over your work."

**Idle suggestions** ⭐
If NOVA notices you haven't committed in 2 hours of active VS Code use, it says *"You've been at this a while, Sir. Might want to checkpoint with a commit."*

**Smart morning briefing**
On first greeting of the day: time, weather (via search), any pending git branches with no PR, any calendar events (if Google Calendar integrated). One spoken summary, no asking.

---

### Natural Language Power-ups

**Voice-to-code dictation**
*"Write a function that takes a list of strings and returns them sorted by length"* → Claude writes it → NOVA copies to clipboard or pastes directly into the active VS Code window.

**Explain what's on screen**
Current screen reader describes what it sees. Next step: *"explain this error"* → NOVA reads the error from screen, asks Claude for a fix, speaks the answer.

**Natural file queries**
*"Which of my projects haven't been touched in a month"* → NOVA scans project directories, checks modification dates, reports back. Zero API calls.

**Intent chaining with conditionals**
*"Open chrome, and if youtube is already open just search there instead"* — conditional logic in multi-step plans.

---

### System Integration

**Windows notifications**
Read incoming notifications aloud. *"You have a new message from Slack"* — no need to alt-tab.

**Startup/shutdown routines**
*"Save my morning protocol"* — on next unlock: opens apps, reads briefing, sets volume, starts music. Full automated morning.

**Auto-organize downloads**
*"Clean up my downloads"* → NOVA moves files by type into subfolders (Images/, Docs/, Installers/). Rule-based, no AI needed.

**Screen zone memory**
*"Always open Spotify on the right monitor"* — NOVA remembers window placement preferences per app.

---

### Developer-Specific

**PR description writer**
*"Write a PR description for my last 3 commits"* → reads git log → Claude drafts description → copied to clipboard.

**Changelog generator**
*"What changed since last week"* → `git log --since="7 days ago"` → summarized in plain English.

**Dependency checker**
*"Are any of my packages outdated"* → runs `npm outdated` or `pip list --outdated` → reads results aloud.

**Local docs search**
*"What does the auth middleware do in this project"* → NOVA searches project files for relevant code → Claude explains it. Fully local, no internet.

---

### Frontend (Future)

**Floating HUD**
Small always-on-top window (500×200px) in the corner. Shows last command, NOVA status, and last response. Replaces the terminal entirely as the primary interface.

**Visual feedback**
Waveform animation while listening, spinner while processing, green tick on success. Makes NOVA feel alive rather than a terminal process.

**Quick command bar**
`Ctrl+Space` opens a spotlight-style input anywhere on screen. Type or speak. Dismiss on `Escape`.

---

## Priority Order (Recommended)

```
Now        →  Frontend HUD (pill + expand — changes daily feel immediately)
Then       →  Phase A (terminal + project detection)
Then       →  Persistent session memory + project-aware context
After that →  Claude API for code generation
Long term  →  Proactive intelligence (error detection, idle suggestions)
```

> ⭐ = highest leverage ideas — biggest intelligence jump per hour of work

---

---

## Phase D — Cowork (Parallel Task Execution)
*Replicate Claude Code's Cowork feature — multiple tasks running simultaneously*

| # | Task | What it does |
|---|---|---|
| D1 | `task_runner.py` | ThreadPoolExecutor wrapper — runs N independent NOVA actions in parallel |
| D2 | Task status model | Data structure tracking each task: id, label, status (queued/running/done/failed), result |
| D3 | HUD multi-task view | Expand HUD to show parallel task progress bars / status lines simultaneously |
| D4 | Intent splitter | Gemini call that decomposes one compound goal into independent parallel sub-tasks |
| D5 | Result synthesizer | After all threads complete, merge outputs into one coherent spoken summary |

**Unlocks:** *"Clean up my downloads, research Python async, and open my dev workspace"* → all three fire at once

---

## Phase E — Communication Integrations (OpenClaw parity)
*Close the gap on email and calendar — the two things OpenClaw has that NOVA doesn't*

| # | Task | What it does |
|---|---|---|
| E1 | Gmail OAuth setup | `google-auth` + `gmail API` — read, compose, send, label emails |
| E2 | `gmail_skill.py` | NOVA actions: READ_MAIL, SEND_MAIL, SUMMARIZE_INBOX, REPLY_MAIL |
| E3 | Contact memory | `data/contacts.json` — "send to Reshal" resolves to email/number |
| E4 | Google Calendar OAuth | `google-calendar API` — read events, create reminders, check schedule |
| E5 | `calendar_skill.py` | NOVA actions: CHECK_SCHEDULE, CREATE_EVENT, REMIND_ME |
| E6 | Document → send flow | Research/draft a doc → `send this to X on email` closes the loop in one voice command |

**Unlocks:** *"Draft a summary of my research and send it to my manager"* → full loop, zero manual steps

---

## Phase F — Context Graph (The Brain Upgrade)
*NOVA gets smarter every time it solves something new — your senior's suggestion*

| # | Task | What it does |
|---|---|---|
| F1 | `context_graph.py` | Graph structure: nodes = problem classes, edges = solution paths taken |
| F2 | Solution path recorder | After any LLM fallback resolves a task, record: input pattern → steps taken → outcome |
| F3 | Pattern matcher | Before hitting LLM, check graph for similar past problem — if match, replay optimized path |
| F4 | Confidence scoring | Track success rate per path — high confidence = skip LLM entirely, low = re-verify |
| F5 | Graph persistence | `data/context_graph.json` — survives restarts, grows over time |
| F6 | Graph inspector | `"what have you learned to do"` — NOVA summarizes its own learned solution paths |

**Unlocks:** First time solving something = 3 API calls, 8 seconds. Tenth time = 0 API calls, instant.

---

## Phase G — Ambient Intelligence (Pre-Assistant Layer)
*NOVA watches, filters, and only surfaces what actually matters — the Jarvis leap*

| # | Task | What it does |
|---|---|---|
| G1 | `ambient_monitor.py` | Background daemon polling Gmail + Windows notifications every 60s |
| G2 | Relevance scorer | Gemini call on each incoming item: urgency (1-5) + topic + suggested action |
| G3 | Interrupt threshold | Only surface if urgency ≥ 4 — everything else stays silent |
| G4 | Ambient HUD banner | Same banner system as activity monitor but for comms — *"Sir, mail from X about Y"* |
| G5 | One-tap action | Banner shows suggested reply/action — one click or voice confirm executes it |
| G6 | Silence learning | If user dismisses same type of alert 3x, NOVA raises the threshold for that category |

**Unlocks:** *"I don't check WhatsApp/mail — but important things find me"*

---

## Updated Priority Order

```
Phase D  →  Cowork parallel tasks      (highest visible impact, architecture already close)
Phase E  →  Gmail + Calendar           (closes OpenClaw gap, unlocks document→send flow)
Phase F  →  Context graph              (compounding — makes everything smarter over time)
Phase G  →  Ambient intelligence       (the Jarvis moment — NOVA watches so you don't have to)
```

---

## Complexity Ratings

| Phase | Feature | Complexity | Why |
|---|---|---|---|
| D1 | Task runner (ThreadPoolExecutor) | 🟢 Low | Standard Python threading, NOVA actions already modular |
| D2 | Task status model | 🟢 Low | Simple dataclass + dict |
| D3 | HUD multi-task view | 🟡 Medium | Qt layout changes, dynamic rows, thread-safe signals |
| D4 | Intent splitter (Gemini) | 🟢 Low | One extra Gemini call with structured JSON output |
| D5 | Result synthesizer | 🟢 Low | String merge + one Gemini summary call |
| E1 | Gmail OAuth | 🟡 Medium | OAuth2 flow is annoying first time, google-auth library handles most of it |
| E2 | gmail_skill.py | 🟡 Medium | API calls are simple, but edge cases (attachments, threads) add up |
| E3 | Contact memory | 🟢 Low | Just a JSON store + fuzzy name match |
| E4 | Google Calendar OAuth | 🟡 Medium | Same OAuth pain as Gmail, but simpler API |
| E5 | calendar_skill.py | 🟢 Low | Read/create events is well-documented |
| E6 | Document → send flow | 🟡 Medium | Orchestration across research + file + mail skills |
| F1 | context_graph.py | 🟡 Medium | Graph structure is straightforward, schema design needs thought |
| F2 | Solution path recorder | 🟡 Medium | Hooking into LLM fallback path without breaking existing flow |
| F3 | Pattern matcher | 🔴 High | Semantic similarity matching (need embeddings or fuzzy logic) |
| F4 | Confidence scoring | 🟡 Medium | Stats tracking per path, decay over time |
| F5 | Graph persistence | 🟢 Low | JSON serialization |
| F6 | Graph inspector | 🟢 Low | Summarize graph nodes via Gemini |
| G1 | ambient_monitor.py | 🟡 Medium | Background thread + Gmail polling, rate limit awareness |
| G2 | Relevance scorer | 🟡 Medium | Gemini call per item — needs batching to avoid cost explosion |
| G3 | Interrupt threshold | 🟢 Low | Simple numeric gate |
| G4 | Ambient HUD banner | 🟢 Low | Already built for activity monitor — reuse same system |
| G5 | One-tap action | 🟡 Medium | Banner needs to carry action payload, not just text |
| G6 | Silence learning | 🔴 High | Requires per-category feedback loop and threshold memory |

**🟢 Low** = 1-3 hours  **🟡 Medium** = half day to a day  **🔴 High** = 2-3 days, needs design work

---

## Phase H — Deep App Integrations (WhatsApp + Gmail with People Memory)
*"Send this to X" just works — NOVA knows who X is, their number, their email, and handles the whole flow*

### H1 — People Memory (the foundation for everything below)
A dedicated contacts store that grows over time. Every time you say "send to Reshal" and
confirm, NOVA saves the association. Never asks twice for the same person.

  data/people.json structure:
  {
    "reshal": {
      "whatsapp": "+91XXXXXXXXXX",
      "email": "reshaldahima0@gmail.com",
      "aliases": ["my manager", "reshal", "boss"]
    }
  }

  Voice commands:
  - "remember Reshal's number is +91XXXXXXXXXX"
  - "Reshal's email is reshaldahima0@gmail.com"
  - "who do you know" → lists all saved contacts
  - "forget Reshal's number"
  - "update Reshal's email"

  Resolution logic:
  - Exact name match → use immediately
  - Alias match → use immediately
  - No match → ask once, save on confirm, never ask again

| # | Task | What it does |
|---|---|---|
| H1a | `people_memory.py` | CRUD for contacts store — name, WhatsApp, email, aliases |
| H1b | Name resolver | Fuzzy match "my manager" / "reshal" / "Reshal bhai" → same person |
| H1c | Memory commands | Add/update/forget/list contacts by voice |
| H1d | Learn-on-send | First time "send to X" fails resolution → ask → save → confirm |

---

### H2 — WhatsApp Integration
Send texts, forward documents, share research output — all by voice.

  Flow:
  "send this to Reshal on whatsapp"
    → resolves "Reshal" from people_memory
    → opens WhatsApp Web in Chrome
    → searches contact by name/number
    → pastes message (last NOVA output / clipboard / spoken text)
    → sends

  "send my research doc to Reshal"
    → resolves contact
    → opens WhatsApp Web
    → attaches file from ~/research/topic.txt
    → sends with optional caption

  Approach: whatsapp-web via pyautogui + Chrome automation (no API needed)
  - No third-party WhatsApp API required — uses the web interface directly
  - Same pattern as existing browser.py automation

| # | Task | What it does |
|---|---|---|
| H2a | `whatsapp_skill.py` | Open WhatsApp Web, search contact, type + send message |
| H2b | File share via WA | Attach file (research doc, screenshot, any file) and send |
| H2c | SEND_WHATSAPP action | Wire into commander + intent prompt |
| H2d | "Send this" context | "this" resolves to: last NOVA response / clipboard / last created file |

---

### H3 — Gmail Deep Integration (with People Memory)
Not just send — draft, attach, reply, with full people memory backing it.

  Flow:
  "send my research on quantum computing to Reshal on mail"
    → resolves "Reshal" → reshaldahima0@gmail.com from people_memory
    → attaches ~/research/quantum_computing.txt
    → drafts subject line via Gemini ("Research: Quantum Computing")
    → sends via Gmail API

  "draft a mail to my manager about the project update"
    → resolves "my manager" from alias in people_memory
    → Gemini drafts body from context (last session work / spoken content)
    → shows draft in HUD → "send it" confirms

  "reply to the last mail from Reshal"
    → Gmail API reads last thread from that sender
    → Gemini drafts reply from context
    → confirms before sending

| # | Task | What it does |
|---|---|---|
| H3a | Gmail API send with attachment | Compose + attach file + send in one call |
| H3b | Gemini subject/body drafter | Auto-draft subject + body from context and intent |
| H3c | Reply flow | Read last thread from sender → draft reply → confirm → send |
| H3d | Draft preview in HUD | Show draft before sending — "send it" / "edit it" / "cancel" |
| H3e | People memory → email resolve | "my manager" → alias lookup → email address, zero friction |

---

### Combined "send this" voice flows (what it feels like end to end)

  After research:
    "research quantum computing" → doc saved
    "send this to Reshal on whatsapp" → sent, no questions asked (contact known)

  After a conversation:
    "draft a mail to my manager about what we just discussed"
    → Gemini uses session context → drafts → HUD preview → "send it" → gone

  New contact, first time:
    "send this to John on whatsapp"
    → NOVA: "I don't have John's number. What is it?"
    → you say it → sent → saved → never asked again

---

## Updated Complexity Ratings (Phase H)

| Phase | Feature | Complexity | Why |
|---|---|---|---|
| H1a | people_memory.py | 🟢 Low | Same pattern as learned_locations.json |
| H1b | Name resolver (fuzzy) | 🟡 Medium | Fuzzy string match + alias table |
| H1c | Memory voice commands | 🟢 Low | Pattern matches + CRUD calls |
| H1d | Learn-on-send | 🟢 Low | One pending state + save on confirm |
| H2a | whatsapp_skill.py | 🟡 Medium | pyautogui + Chrome automation, fragile to UI changes |
| H2b | File share via WA | 🟡 Medium | File attach via clipboard + pyautogui click sequence |
| H2c | SEND_WHATSAPP action | 🟢 Low | Commander wire-up, intent prompt addition |
| H2d | "Send this" context resolver | 🟡 Medium | Priority chain: last response → clipboard → last file |
| H3a | Gmail send with attachment | 🟡 Medium | Gmail API, MIME construction for attachments |
| H3b | Gemini subject/body drafter | 🟢 Low | One Gemini call with session context |
| H3c | Reply flow | 🟡 Medium | Thread read + draft + confirm loop |
| H3d | Draft preview in HUD | 🟡 Medium | New HUD state for multi-line preview + confirm buttons |
| H3e | People memory → email resolve | 🟢 Low | Alias lookup, already built in H1 |

**🟢 Low** = 1-3 hours  **🟡 Medium** = half day to a day  **🔴 High** = 2-3 days, needs design work


1. HUD 
2. convo 
3. 

---

## Phase I — Formal Tool Registry (Architecture Upgrade)
*Replace hardcoded "fetch then inject" logic with a declarative tool system*

### The problem it solves
Currently every action that needs data has bespoke logic: `LIST_FILES` reads the directory,
`READ_SCREEN` takes a screenshot, `MEMORY_OP` reads JSON — each wired manually into commander.
Adding a new data source means touching commander, the LLM prompt, and the dispatch block.

A formal tool registry inverts this: Gemini declares what data it needs, NOVA fetches it,
Gemini reasons over the result. Same pattern as Claude tool use / ChatGPT plugins — but local.

### How it works
```
User: "which of my projects haven't been touched in a month?"
  → Gemini: I need tool=list_directory(path="C:/projects")
  → NOVA executes, returns file list with modification dates
  → Gemini reasons over result → natural language answer
```

### Why it matters
- Adding a new data source = register one tool, zero commander changes
- Gemini can chain tools autonomously (read dir → read file → summarise)
- Eliminates the "hardcoded inject" pattern that's already scattered across 8 actions
- Foundation for true agentic behaviour — NOVA can solve novel problems by composing tools

| # | Task | What it does |
|---|---|---|
| I1 | `tool_registry.py` | Declarative tool definitions: name, description, params schema, executor fn |
| I2 | Tool-aware LLM prompt | Gemini prompt includes available tools + structured tool-call output format |
| I3 | Tool execution loop | Commander runs tool calls, feeds results back to Gemini until final answer |
| I4 | Migrate existing actions | Port READ_SCREEN, LIST_FILES, MEMORY_OP, RESEARCH to tool pattern |
| I5 | Tool chaining | Multi-hop: Gemini calls tool A, gets result, calls tool B with that result |

**Complexity:** 🔴 High — architectural change, needs careful migration to avoid breaking existing flows.
**When to do it:** After Phase D (parallel tasks) — the tool loop and task runner share similar concurrency concerns.

**Unlocks:** Any "NOVA can't do X because it can't see Y" problem becomes "register a tool for Y" — one file change.

## Phase L — Linux Port *(in progress, branch `claude/nova-linux-advanced-1766200000`)*

> The current plan is in [`plans_linux.md`](plans_linux.md).

Move NOVA to Fedora Linux (GNOME, Wayland) with a fully local brain, so it costs nothing to run. Full design and test results: `linux/DESIGN.md`.

| Step | Status |
|---|---|
| Local brain: Qwen3.5 4B on the RX 6500 via llama.cpp Vulkan, with vision | Done |
| Port the Windows brain (commander, memory, protocols, workspaces, research) | Done — routing 71/71 (typos included), live 34/36 |
| Desktop control via computer-use-linux | Set up; final checks need one log out/in |
| Browser goals via browser-use, risky goals confirmed twice | Logic written, not run against a real browser yet |
| Floating pill (PyQt under XWayland, GNOME Shell extension as fallback) | Next |
| Game mode: brain moves to the Vega iGPU while a game uses the RX 6500 | Proposed |
| Voice: whisper.cpp on the Vega, Silero VAD, openWakeWord, Piper, barge-in | Planned |

**Complexity:** 🟡 Medium — most work is swapping OS calls; the hard parts are the overlay on Wayland and sharing one 4 GB GPU.
