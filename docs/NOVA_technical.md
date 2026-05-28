# NOVA — Technical Architecture & Engineering Reference
### v13.0 · May 2026

---

## What This Document Is

A deep technical breakdown of NOVA's architecture, design decisions, and engineering choices. Written for developers who want to understand how it works, why specific technologies were chosen, and what makes the system non-trivial.

---

## System Overview

NOVA is a three-thread, event-driven desktop automation assistant. It is not a wrapper around an API. It is not a voice skin on top of a chatbot. It is a full local pipeline that intercepts your intent, decides the cheapest possible execution path, and routes accordingly.

```
Microphone
  → RMS analysis (clap wake) or Vosk (keyword wake)
  → Whisper STT (GPU, FP16, large-v3)
  → InputPreprocessor (strip politeness, resolve pronouns)
  → Commander.process()
      ├─ Pending state machine (multi-turn confirmations)
      ├─ Greeting detection → BehaviorTracker
      ├─ Regex pattern bank (~80% of commands, 0 API calls)
      │     └─ ANSWER action → falls through to LLM
      ├─ Forced mode override (HUD setting)
      ├─ Conversational follow-up detection
      └─ LLMManager.get_intents() → dispatch
  → CommandResult
  → TTS (pyttsx3, offline)
  → HUD update (bus signal → Qt main thread)
```

Three threads run concurrently:
- **Qt event loop** — HUD rendering, user input, signal dispatch
- **NOVA worker** — voice pipeline, command processing
- **ActivityMonitor** — background window title watcher (optional)

Thread communication is via `HUDBus` (Qt signal/slot across threads, thread-safe by design).

---

## Technology Stack — Choices and Reasoning

### Speech-to-Text: OpenAI Whisper large-v3

**Why large-v3 over base/medium:**
Whisper's accuracy gap between base and large-v3 is significant for voice commands — especially commands with proper nouns (app names, folder names, protocol names). A misheard "ravenfield" becomes "raven field" or "ravenfield.exe" at base model quality. large-v3 eliminates that class of error.

**GPU + FP16:**
On CUDA hardware, large-v3 with FP16 runs at roughly 5-8x real-time. A 3-second voice command transcribes in under 500ms. Without GPU, this would be the main bottleneck. Whisper is loaded once at startup and kept warm.

**Why not cloud STT (Google, Azure, Deepgram):**
Offline. Zero latency jitter. No per-minute billing. No internet dependency for basic commands. Voice data stays on device.

---

### Wake Word: Double-Clap RMS Detection + Vosk Keyword

**Two modes, configurable:**

**Clap detection (default):**
Continuous RMS energy monitoring on the microphone stream. Two energy spikes within a configurable window (150ms–1200ms gap) trigger recording. Threshold is tunable per environment (`clap_threshold` in config). No model inference required — pure signal math.

**Why clap over "hey nova":**
Zero false positive from ambient audio. No model running constantly. Faster to trigger in practice — a clap is intentional and precise. Works silently in meetings.

**Vosk keyword (optional):**
Offline keyword spotter using the Vosk small model (~40MB). Detects the word "nova" in continuous audio. ~5% CPU overhead, <100ms detection latency. Useful when hands are occupied.

---

### LLM: Dual-Backend Architecture (Gemini 2.5 Flash + Ollama llama3.2:3b)

This is the most architecturally interesting decision in NOVA.

**The problem with a single LLM backend:**
- Cloud-only (Gemini) = fast and smart but requires internet, has latency, costs API credits, sends data externally
- Local-only (Ollama) = private and offline but slower on CPU hardware

**NOVA's solution — three-mode routing:**

```
backend: auto   → local Ollama for OS intents, Gemini for ANSWER/RESEARCH/vision
backend: local  → always Ollama (falls back to Gemini if Ollama is down)
backend: gemini → always Gemini (original behaviour)
```

**Auto-routing logic:**
`_LOCAL_ONLY_ACTIONS` covers all OS/file/app/protocol actions — these never need the breadth of a cloud model and are handled by a small local model just fine. `_GEMINI_PREFERRED_ACTIONS` (ANSWER, RESEARCH, READ_SCREEN, PLAN) route to Gemini because they benefit from world knowledge, grounding, and vision.

**Why this matters:**
~80% of commands are caught by local regex and never hit any LLM. Of the 20% that reach the LLM, ~60% are OS intents that local handles cleanly. That means Gemini is only called for genuinely complex queries — roughly 8% of all commands. API cost collapses. Privacy improves. Offline capability is real.

**Warmup thread:**
On startup, a background thread sends a silent prompt to Ollama so the model is loaded into RAM before the first real command. First-command latency drops from ~5s to ~1s.

**Gemini 2.5 Flash:**
Chosen for speed over Pro. Intent extraction is a structured classification task, not a reasoning task — Flash is more than sufficient and returns in ~400-600ms vs Pro's ~1200ms.

---

### Intent Parsing: Regex-First, LLM-Fallback

**The core performance insight:**
Most voice assistant frameworks send every command to an LLM. NOVA does not. A 200-pattern local regex bank handles ~80% of commands in under 5ms. No API call, no network, no cost.

The regex patterns are compiled at startup and organised by priority. Each pattern maps to an action + parameter extractor lambda. When a command matches, it never reaches the LLM.

**Two-pass ANSWER handling:**
When the LLM classifies a command as ANSWER, a second dedicated `generate_response()` call is made. This is intentional — the intent-parse prompt is optimised for classification (returns JSON), not for answering questions. A separate clean answer-focused prompt is used for the response. Two calls is better than one bad answer.

**Conversational follow-up detection:**
`_is_conversational_followup()` detects when the user is continuing a conversation rather than issuing a new command. In that case, the full intent parse is skipped and the query goes directly to `generate_response()`. One API call instead of two.

---

### Input Preprocessor

Runs before Commander on every input:

- **Politeness stripping:** "Can you please open chrome for me" → "open chrome"
- **Pronoun resolution:** "open it" → last opened path; "search for it" → last subject; "research on it" → last discussed topic
- **Normalisation:** hyphens/underscores to spaces for name-like tokens
- **Bypass rules:** URLs and absolute paths are never modified

This means users speak naturally. "Hey NOVA, could you please search for it?" and "search it" produce identical internal commands.

---

### Commander: Multi-Turn State Machine

Commander maintains a pending state stack checked at the top of every `process()` call, in priority order:

1. `nevermind` → clears all pending states (always works)
2. `_pending_overwrite_url` — URL already exists, awaiting yes/no
3. `_pending_suggestions` — startup routine yes/no
4. `_pending_path_learn` — user supplying path for unknown folder
5. `_pending_app_learn` — user supplying exe path for unknown app
6. `_last_research_path` — "want me to open the research file?" yes/no
7. `_pending_search_result` — found folder, "open it?" yes/no
8. `_pending_memory_edit` — multi-turn memory edit

This is how NOVA handles multi-turn confirmations without a session management framework. Each pending state is a simple dict on the Commander instance.

---

### Agentic Planning: PLAN Action

When a command requires steps that depend on each other's output, Commander dispatches a PLAN. The LLM decomposes the goal into up to 6 sequential action steps. Each step is a standard intent dict — the same schema used for single commands. Steps execute sequentially; `{prev_result}` in a parameter value is replaced with the output of the previous step.

The planning prompt is separate from the intent prompt and always routes to Gemini regardless of backend setting — plan decomposition requires reasoning quality that local 3B models don't reliably provide.

---

### Autonomous Research Pipeline

One of the most complex features in NOVA:

1. `plan_research(topic)` — Gemini decides 3 optimal search queries and source types (wikipedia / article / official / results)
2. For each query: opens Google → waits for page load → captures screen
3. For "wikipedia" / "article" source hints: clicks the top result → scroll-captures 3 viewport frames
4. `read_multi_screen()` — sends all frames to Gemini Vision in a single multimodal call → extracts raw findings
5. After 3 sources: `synthesise_research()` — Gemini compiles all findings into a structured report
6. Saves to `~/research/{topic}.txt` → offers to open the file

Total: 4-6 Gemini API calls, ~30-45 seconds. Output: a structured document.

---

### Screen Reader: Multi-Frame Vision

`read_multi_screen()` sends multiple JPEG frames (3 viewport scroll captures) to Gemini Vision in a single request. This is not sequential — all frames are included in one `contents[]` array. Gemini Vision reads the full page as a continuous document.

Staleness protection: if the last search was more than 3 minutes ago, the screen context is discarded. "What does it say" always refers to what's on screen now.

---

### HUD: PyQt6 Frameless Window with DWM Acrylic Blur

The HUD is a frameless `QWidget` with `WindowStaysOnTopHint | Tool` flags. Background blur is applied via Windows DWM (`DwmExtendFrameIntoClientArea`) — real OS-level acrylic, not a CSS filter.

**Dynamic sizing:**
The chat panel grows dynamically as response text fills in. `ScrollableMessage` emits `content_height_changed(int)` on every typewriter tick. `NOVAHud._on_content_height()` recalculates the required window height, clamps to `[CHAT_MIN_H, CHAT_MAX_H]`, and resizes the window live. The effect is the window smoothly grows as NOVA types.

**Thread-safety:**
All HUD updates come via Qt signals (HUDBus). The NOVA worker thread emits signals; Qt's signal/slot mechanism handles cross-thread delivery safely. Direct widget manipulation from non-Qt threads is never done.

**State persistence:**
`hud_prefs.json` saves muted, monitor_on, dnd, forced_mode, backend on every change. On restart, HUD initialises with the last known state.

---

### Memory Architecture

All memory is file-backed JSON, loaded on demand, written atomically:

| Store | File | What it holds |
|---|---|---|
| Location memory | `learned_locations.json` | folder name → absolute path |
| App memory | `learned_apps.json` | app name → exe path |
| Quick URLs | `quick_urls.json` | name → {url, tags} |
| Protocols | `protocols.json` | name → [step strings] |
| Workspaces | workspace data | name → {apps, folders, urls, vscode} |
| Search history | search log | timestamped entries, 200-cap, 60-day TTL |
| User profile | `config.yaml` | name, title, role, preferences, personality |
| HUD prefs | `hud_prefs.json` | muted, monitor_on, dnd, forced_mode |

No database. No ORM. JSON files are human-readable, directly editable, and trivially backed up. The entire memory system fits in a directory you can zip and copy to a new machine.

---

### Behavior Tracker & Startup Suggestions

`BehaviorTracker` logs every app opened with a timestamp. On greeting (first command of a session), it analyses recent sessions to detect co-occurrence patterns — which apps appear together frequently. If a pattern is found, it suggests setting up the workspace.

Suggestion is offered once per session. User can say yes (fires the workspace load), no (dismisses), or ignore it. No nagging.

---

### Proactive Activity Monitor

Optional background daemon (toggleable from HUD). Polls the active window title every 15 seconds using Win32 API (`GetForegroundWindow` + `GetWindowText`).

Two-tier detection to minimise cost:
1. Fast regex heuristic on window title (zero cost)
2. If heuristic passes → Gemini Vision check (confirms it's actually something worth researching)

30-minute per-topic cooldown prevents repeated suggestions. DND mode suppresses all suggestions without disabling the monitor.

---

## Performance Characteristics

| Operation | Typical latency |
|---|---|
| Regex-matched command (local) | < 10ms |
| Ollama intent parse (local, warm) | 1-2s (CPU) |
| Gemini intent parse | 400-600ms |
| Gemini answer (grounded) | 600-900ms |
| Screen read (Vision) | 1.5-3s |
| News briefing | 4-6s |
| Full research pipeline | 30-45s |
| Wake word detection (clap) | < 50ms |
| Whisper transcription (GPU) | 300-600ms |

---

## Planned: Future Architecture

### RAG Memory Layer
Replace flat JSON lookups with a vector store (ChromaDB or FAISS). Every past command, correction, and conversation turn is embedded and retrieved at inference time. The model gets relevant context injected automatically. This is what makes the system feel like it "remembers you" rather than just knowing your folder paths.

### Cross-Session Conversation Memory
Current context resets between sessions. RAG layer enables persistent multi-session memory — NOVA recalls what you worked on yesterday, which projects are active, what you asked last week. Context window grows from session-scoped to indefinitely long.

### Sub-Agent Specialists
Dedicated fine-tuned micro-models for specific task domains:
- Intent classifier: TinyBERT / DistilBERT fine-tuned on NOVA's command taxonomy — sub-10ms, pure classification, no generation
- File operations: rule engine, zero LLM
- Screen reading: MobileVLM or moondream2 for fast local vision

Router decides which specialist handles each request. Main model only handles genuinely ambiguous or complex queries.

### Self-Improving via LoRA Fine-Tuning
Correction logging: when NOVA misclassifies a command and the user corrects it, the correction is logged with full context. Periodically (nightly, when idle), a LoRA fine-tune run on `llama3.2:3b` incorporates the corrections. Model weights update. Next session, the same class of error is less likely.

Not continuous weight updates (unsafe, slow) — scheduled overnight fine-tunes on logged correction data.

### GPU Inference (ROCm / Vulkan)
Current bottleneck: RX 6500M RDNA2 is CPU-only under Ollama on Windows (no ROCm support for that card yet). When Ollama adds Vulkan backend support (in progress upstream), local inference drops from ~2s to ~200-300ms for 3B models. The architecture is already positioned for this — backend swap requires zero code changes.

### Parallel Task Execution
Multiple independent tasks running simultaneously. `"Clean downloads, research async Python, and open dev workspace"` fires three threads, HUD tracks all three. The HUD architecture already supports this visually.

### Gmail + Google Calendar
Voice-driven email and calendar. Draft, send, read, reply. Attach research output directly. Schedule from conversation context. Closes the feature gap with cloud-only assistants.

---

## Why This Architecture vs. Alternatives

**vs. LangChain / LlamaIndex agents:**
NOVA doesn't use an agent framework. Every routing decision is explicit code — regex → state machine → LLM with known schema. This gives deterministic behaviour for OS commands (you never want an agent "reasoning" about whether to delete a file), and makes debugging straightforward. Framework agents add abstraction that works against you when you need sub-100ms command dispatch.

**vs. cloud-first assistants (Google Assistant, Cortana, Siri):**
NOVA runs locally. STT is local. TTS is local. Wake word is local. LLM is optional cloud. You can run NOVA with zero internet and it handles 80% of commands. Cloud assistants send every word you say to a remote server. And the responses are instant when handled by Regex. rarely exceeding 10ms per task

**vs. AutoGPT / agent loops:**
NOVA is not an autonomous agent. It is a responsive assistant. It executes what you tell it, not what it decides. The PLAN action decomposes multi-step goals but always executes the planned steps immediately — no unattended loops, no side effects beyond what was requested.

---

*NOVA · v13.0 · Built on Windows 11 · Python 3.10+*
