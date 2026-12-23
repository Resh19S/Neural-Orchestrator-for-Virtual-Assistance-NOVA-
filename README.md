<div align="center">

```
 ███╗   ██╗ ██████╗ ██╗   ██╗ █████╗ 
 ████╗  ██║██╔═══██╗██║   ██║██╔══██╗
 ██╔██╗ ██║██║   ██║██║   ██║███████║
 ██║╚██╗██║██║   ██║╚██╗ ██╔╝██╔══██║
 ██║ ╚████║╚██████╔╝ ╚████╔╝ ██║  ██║
 ╚═╝  ╚═══╝ ╚═════╝   ╚═══╝  ╚═╝  ╚═╝
```

**Neural Orchestrator for Virtual Assistance**

*Not a chatbot. Not a script runner. An autonomous desktop intelligence.*

![Python](https://img.shields.io/badge/Python-3.10+-3776AB?style=flat-square&logo=python&logoColor=white)
![Gemini](https://img.shields.io/badge/Gemini-2.5_Flash-4285F4?style=flat-square&logo=google&logoColor=white)
![Ollama](https://img.shields.io/badge/Ollama-llama3.2:3b-black?style=flat-square)
![Windows](https://img.shields.io/badge/Windows-11-0078D4?style=flat-square&logo=windows&logoColor=white)
![Fedora](https://img.shields.io/badge/Fedora_Linux-port_in_progress-51A2DA?style=flat-square&logo=fedora&logoColor=white)
![PyQt6](https://img.shields.io/badge/HUD-PyQt6-41CD52?style=flat-square)

</div>

---

## What NOVA Actually Is

Most "AI assistants" are reactive. You speak — they act. You stop — they wait. They have no memory of who you are, no awareness of what you're doing, and no ability to act without being told.

NOVA is different. It **watches**, **learns**, and **acts on its own**.

It noticed you were reading a BBC Sport article about Ducati at midnight and surfaced a research suggestion — before you asked. You confirmed in one word, and it ran a 6-source autonomous research pipeline, read each result with Gemini Vision, synthesised a structured report, and saved it to disk. You never typed a URL.

That's not a script. That's not a chatbot wrapper. That's an autonomous intelligence operating your computer.

---

## Linux Port — In Progress

NOVA is being ported to Fedora Linux (GNOME on Wayland) in [`linux/`](linux/DESIGN.md), with a **fully local brain**: Qwen3.5 4B running on the laptop's own AMD GPU through llama.cpp (Vulkan), including image reading. Gemini is only a capped free-tier fallback.

| | Status |
|---|---|
| Brain (routing, memory, protocols, workspaces, research) | Ported, tested: routing 71/71 (typos included), live actions 34/36 |
| Apps, files, volume, clipboard, web search, news | Working (`.desktop` apps, `gio`, `wpctl`, `wl-clipboard`) |
| Desktop control (windows, screenshots, clicks) | computer-use-linux + GNOME extension, final checks pending |
| Browser goals | browser-use hand-off with double confirmation for risky goals (logic written) |
| Voice (wake word, Whisper, TTS), floating pill | Next |

Try it in text mode: `linux/bin/nova-brain &` then `python3 linux/main.py`. Details, benchmarks and test results: [`linux/DESIGN.md`](linux/DESIGN.md).

---

## The Brain — How It Actually Works

### Three-Layer Command Intelligence

NOVA never sends a command straight to an AI. It runs a tiered pipeline that optimises for speed, cost, and accuracy simultaneously:

```
Your command (voice or text)
  │
  ▼
[Intent Extractor]          — strips noise preamble, saves context side-effects
  │
  ▼
[Regex layer]               — ~80% of commands matched here, zero API cost, <1ms
  │   miss
  ▼
[Fuzzy Embedding Matcher]   — sentence-transformers all-MiniLM-L6-v2, ~5ms
  │   sentence too ambiguous
  ▼
[Ollama / Gemini LLM]       — structured intent parse, falls back Ollama→Gemini
  │
  ▼
[Dispatcher]                — executes action, updates context graph
```

The result: simple commands ("open chrome") fire in under 10ms with no API call. Complex commands ("research X while I keep working") go to the right backend automatically.

---

### Cross-Session Memory

NOVA remembers things across sessions — not in a chat history that resets, but in a persistent scored memory store that evolves over time.

Every session, NOVA loads the top-scored memories and injects them into every LLM prompt. Gemini and Ollama both "know" your preferences before you say a word.

```
"remember that I prefer Opera over Chrome"
"from now on always use brief answers"
"I prefer dark themes in all apps"
```

These are saved as typed entries — `preference`, `fact`, `correction`, `context` — and scored by:

```
score = recency × 0.4 + access_frequency × 0.6
```

Frequently-accessed memories stay near the top. Old irrelevant ones sink and are eventually pruned. The system is self-maintaining — it never needs manual cleanup.

**Auto-detection:** NOVA silently saves memory-worthy content from natural speech. Say *"I prefer Opera"* in any context and it saves. Say *"no, I meant VS Code not Notepad"* — the correction is saved automatically.

---

### Context Graph

NOVA maintains a live model of what you're currently doing — not what you told it, but what it *inferred* from watching your behaviour.

```json
{
  "active_focus": { "project": "NOVA", "path": "C:/projects/NOVA" },
  "active_mode":  { "mode": "work" },
  "pending_threads": [
    { "description": "Research on: Ducati V4 specs", "resolved": false }
  ]
}
```

This updates automatically:
- Open a folder → focus inferred from path
- Run "work protocol" → mode set to `work`
- Start a research pipeline → pending thread created, resolved on completion
- Activity monitor detects VS Code → focus confirmed via window title

The context graph is injected into every LLM prompt. NOVA always knows what project you're on, what mode you're in, and what's unfinished.

---

### Intent Extraction

Real people don't speak in commands. They give context, make comments, then ask for something — all in one breath.

NOVA separates the noise from the action before routing:

```
"I'll be working on the auth feature of Nova today, open the nova folder"
  → context saved: "working on auth feature of Nova" → session_memory + context_graph
  → command routed: "open the nova folder" → regex match → opens instantly

"just a heads up I moved internship to desktop, open it"
  → context dispatched: MEMORY_OP → learned_locations.json updated immediately
  → command routed: "open it" → pronoun resolved → opens from new path
```

The extracted context isn't just saved as text — if it contains a structured action (like a location update), NOVA dispatches it as a real command in the background. Your memory stays correct without you doing anything.

---

### Fuzzy Intent Matching

Whisper (the speech-to-text engine) drops apostrophes, mishears words, and produces contractions without punctuation. Rigid regex breaks on all of these.

NOVA's fuzzy matcher uses `sentence-transformers all-MiniLM-L6-v2` — a 90MB embedding model loaded at startup — to match intent by semantic similarity, not exact string:

| You say | Matched action |
|---|---|
| `"whats on my screen"` | `READ_SCREEN` (1.00 confidence) |
| `"serach for pytorch"` | `SEARCH_GOOGLE` (0.78) |
| `"tke a screenshot"` | `SCREENSHOT` (0.70) |
| `"use vision"` | `READ_SCREEN` (1.00) |
| `"reed my screen"` | `READ_SCREEN` (0.54) |
| `"lok up machine learning"` | `SEARCH_GOOGLE` (0.62) |

~100 anchor phrases covering every action type. 5ms per query. Zero API cost. The model encodes once at startup in a background thread — no latency impact on first command.

---

### Proactive Activity Monitor

NOVA watches your active window every 15 seconds. When it detects something interesting, it surfaces a contextually appropriate suggestion — without you asking.

**Two-tier detection — near-zero wasted cost:**
- Tier 1: keyword regex on window title (free, <1ms)
- Tier 2: Gemini Vision screenshot analysis (only fires when Tier 1 passes)
- Daily cap: 20 vision calls maximum — resets at midnight
- 30-minute cooldown per topic — never spams the same suggestion

**Category-aware responses:**

| What you're doing | What NOVA says |
|---|---|
| Reading a Wikipedia article / tutorial | *"Studying X, Sir? Want me to research it in the background?"* |
| Browsing Steam / watching gameplay | *"Noticed you're looking at X. Want me to open the games folder?"* |
| On BBC / TechCrunch / Hacker News | *"Following X, Sir? Want me to pull a live briefing?"* |
| Working in VS Code / browsing GitHub | *"Working on X, Sir? Want me to open it in VS Code?"* |
| Watching a movie / on social media | Silent — context graph updated, no interruption |

**URL domain fallback:** When the window title contains no keywords (e.g. *"Michael Dunlop: Ducati Superbike..."*), NOVA reads the browser URL via Windows UI Automation and classifies by domain. `bbc.com` → news. `github.com` → coding. No keystrokes, no clipboard interference.

All detections silently update the context graph regardless of DND state.

---

### Autonomous Research Pipeline

One word triggers a full multi-source research operation:

```
"research Michael Dunlop Ducati Superbike"
```

What happens next — automatically:
1. Gemini plans the research strategy (3 targeted queries)
2. Google search opened for each query
3. Gemini Vision reads each results page
4. Deep-link click into top results for richer content
5. All findings synthesised into a structured report
6. Report saved to `~/research/<topic>.txt`
7. NOVA tells you it's done and offers to open the file

No prompting. No babysitting. Six sources in ~90 seconds.

The proactive monitor can trigger this pipeline on your behalf — you browse an article, NOVA notices, you say *"yes"*, and it runs while you keep working.

---

### Dual-Backend LLM with Intelligent Routing

NOVA runs two LLMs simultaneously and routes between them per-call:

| Backend | Model | Speed | Used for |
|---|---|---|---|
| Ollama (local) | llama3.2:3b Q4_K_M | 2-5s warm | OS actions, file ops, app control, protocols |
| Gemini 2.5 Flash (cloud) | Google | 400-600ms | Answers, research, vision, news, planning |

Routing logic (`auto` mode):
- Local actions (open, close, create, move, search) → Ollama
- Knowledge, vision, research, planning → Gemini
- Ollama failure → silent fallback to Gemini

Both backends receive the same system context: user profile + session memory + context graph injected at every call.

The model warms up in a background thread at startup — first command is never slow.

---

### Smart App & URL Resolution

NOVA knows how you access every service — desktop app or browser — and remembers it permanently after the first lookup.

```
"open claude"    → desktop app (Store app, shell: URI)
"open chatgpt"   → desktop app if installed, otherwise chat.openai.com
"open notion"    → no app found → opens notion.com → saved for next time
"open X" (new)   → filesystem search → found → saved → instant next time
"open X" (unknown) → "Want me to open X.com, or do you have a local path?"
```

**Resolution order (first match wins):**
1. `learned_apps.json` — previously saved (exe path, Store app URI, or URL)
2. App whitelist — known apps with hardcoded paths
3. Filesystem search — scans Program Files, AppData, Start Menu, Store apps
4. Saved URL shortcuts — `quick_urls.json`
5. Built-in web map — 30 known services (Notion, Figma, Spotify, Discord etc)
6. Two-option ask — browser or local path, both saved on confirm

After the first resolution, every subsequent `"open X"` is instant — NOVA never re-derives how you access something it already knows.

---

### Multi-Step Agentic Planning

For goals where steps depend on each other's output, NOVA decomposes them into an ordered execution plan:

```
"search for the best FastAPI alternatives and tell me what's new"
  → SEARCH_GOOGLE
  → wait for page render
  → READ_SCREEN (Gemini Vision reads the results)
  → ANSWER (synthesises and speaks findings)
```

Up to 6 dependent steps. Each step's output feeds the next. Vision steps automatically focus the right window and wait for page load before capturing.

---

## Natural Language Command Handling

NOVA handles the full spectrum from terse commands to fully conversational speech.

**Simple:**
```
"open chrome"  →  OPEN_APP, instant, no LLM
```

**Compound:**
```
"open chrome and discord and set volume to 50"
  → Gemini multi-intent → [OPEN_APP, OPEN_APP, SET_VOLUME] — all fire
```

**Preamble + command (Intent Extractor):**
```
"I'll be working on Nova today, open nova in vscode"
  → context "working on Nova today" saved to session memory
  → "open nova in vscode" routed cleanly through regex layer
```

**Fully conversational (Rich Parse):**
```
"wake up nova, done playing games, mind opening my github so i can review commits"
  → rich_parse() — Gemini reads the full sentence
  → intents:       [OPEN_URL_SHORTCUT "my github"] — executed
  → context_notes: ["done playing games"] — saved to session memory
  → suggestion:    "Should I run the work protocol, Sir?" — pending yes/no

"yes"  →  EXECUTE_PROTOCOL work fires
```

Rich parse triggers on long conversational inputs (>50 chars) containing transitional markers (`"done playing"`, `"switching to work"`, `"have to code"`, `"for the next X hours"` etc). Every differently-phrased variant works — NOVA reads intent semantically, not by pattern.

---

## Memory Architecture — The Full Stack

```
┌─────────────────────────────────────────────────────────┐
│                    LLM System Prompt                     │
│  ┌─────────────────┐  ┌──────────────────────────────┐  │
│  │  User Profile   │  │     Session Memory (top 15)  │  │
│  │  name, title,   │  │  [preference] prefer Opera   │  │
│  │  role, prefs    │  │  [correction] use VS Code    │  │
│  └─────────────────┘  │  [context] working on NOVA   │  │
│                        └──────────────────────────────┘  │
│  ┌──────────────────────────────────────────────────┐    │
│  │              Context Graph                        │    │
│  │  focus: NOVA (C:/projects/NOVA)                  │    │
│  │  mode: work                                       │    │
│  │  pending: Research on Ducati V4                   │    │
│  └──────────────────────────────────────────────────┘    │
└─────────────────────────────────────────────────────────┘
         │
         ▼
┌──────────────────────────────────────────────────────────┐
│               Structured Data Stores                      │
│  learned_locations.json  — 28+ folder paths              │
│  learned_apps.json       — custom app launchers          │
│  quick_urls.json         — named URL shortcuts           │
│  protocols.json          — named action chains           │
│  workspaces.json         — named window snapshots        │
│  context_graph.json      — live working state            │
│  session_memory.json     — cross-session memory (200 cap)│
└──────────────────────────────────────────────────────────┘
```

---

## Tech Stack

| Layer | Technology |
|---|---|
| Speech-to-Text | OpenAI Whisper large-v3 (GPU, CUDA) |
| Wake word | Double-clap RMS detection or Vosk keyword |
| TTS | pyttsx3 (offline, Windows SAPI voices) |
| LLM — cloud | Google Gemini 2.5 Flash |
| LLM — local | Ollama + llama3.2:3b Q4_K_M |
| Intent matching | sentence-transformers all-MiniLM-L6-v2 |
| Vision | Gemini 2.5 Flash multimodal |
| HUD | PyQt6 floating pill overlay |
| OS | Windows 11, Python 3.10+ |

---

## Setup

```bash
git clone https://github.com/Resh19S/Neural-Orchestrator-for-Virtual-Assistance-NOVA-
cd Neural-Orchestrator-for-Virtual-Assistance-NOVA-
pip install -r requirements.txt
```

Add your Gemini API key to `config/secrets.yaml`:
```yaml
gemini_api_key: "your-key-here"
```

Run:
```bash
# Voice mode (double-clap to activate)
python main.py

# Text mode (type commands)
python main.py --text
```

> **Note:** PyTorch with CUDA must be installed separately — see `requirements.txt` for instructions. Do not reinstall via pip or it will be replaced with a CPU-only build.

---

## What It Can't Do Yet

Honest limitations:

- **No terminal execution** — NOVA can open a terminal but can't run commands and read output back. Phase A on the roadmap.
- **No Gmail/Calendar** — Phase E on the roadmap.
- **GPU inference (local LLM) on Windows** — RX 6500M (RDNA2) not supported by Ollama ROCm on Windows. Solved in the Linux port with llama.cpp Vulkan.
- **Multiple structured side-effects in one preamble** — `"I moved X, I prefer Y, open Z"` — only the first side-effect is dispatched from the preamble. Rich parse handles multiple *intents* but context notes are saved as text not re-dispatched.

---

## Roadmap

| Phase | Feature | Status |
|---|---|---|
| A | Terminal execution — run commands, read output | Planned |
| B | Sequence pattern learning — NOVA learns your habits, acts proactively | Planned |
| C | Claude API code generation — scaffold, write, edit files by voice | Planned |
| D | Parallel task execution — multiple actions simultaneously | Planned |
| E | Gmail + Google Calendar | Planned |
| F | Context graph deepening — solution path recorder | Planned |
| G | Ambient intelligence — Gmail/notification monitoring | Planned |
| H | People memory + WhatsApp integration | Planned |
| I | Formal tool registry — declarative tool use architecture | Planned |
| L | Linux port — local Qwen brain, GNOME desktop control, browser-use | In progress (`linux/`) |

---

<div align="center">

Built by [Resh19S](https://github.com/Resh19S)

*NOVA is not finished. It is becoming.*

</div>
