# NOVA — Neural Operational Voice Assistant

---

## What is NOVA?

NOVA is a voice-activated desktop automation assistant built from scratch on Windows, now being ported to Linux with a fully local brain.
You speak (or type), NOVA understands, and your machine does what you meant — not just
what you literally said.

It's not a smart speaker that sets timers. It's not a chatbot in a system tray.
NOVA is a personal operating layer that controls your machine, reads your screen,
plans multi-step goals, and gets smarter every session.

---

## The Basics (covered)

NOVA handles all OS-level commands natively — open/close apps, control volume,
lock the machine, take screenshots, manage files and folders, browser searches,
YouTube, image search, clipboard operations. About 80% of commands never even
hit the LLM — local regex handles them instantly.

But that's table stakes.

---

## Where NOVA Jumps a Level

### Dual-Backend LLM — Local + Cloud

NOVA now runs two LLM backends simultaneously and routes between them intelligently.

**Backends:**
- **Local** — `llama3.2:3b` via Ollama. Runs entirely on your machine. No internet, no API cost, no data sent anywhere. Used for OS intents, app control, protocol execution, file operations.
- **Gemini 2.5 Flash** — Google's cloud model. Used for knowledge questions, research, screen reading, complex reasoning.

**Three routing modes (switchable from HUD Settings → AI Backend):**
- `auto` — NOVA decides per-command. Local for OS actions, Gemini for intelligence tasks.
- `local` — all intents go to Ollama regardless of type.
- `gemini` — all intents go to Gemini (original behaviour).

**Warmup:** On startup, NOVA silently pings Ollama in a background thread so the model is loaded into RAM before your first command. Cold-start latency is eliminated for subsequent commands.

---

### Agentic Multi-Step Planning
One sentence. Up to 6 chained actions. Each step's output feeds the next.

> *"Search for the latest on GPT-5 and tell me what you see"*
> → NOVA searches Google → waits for page load → reads results with Gemini Vision → speaks summary

> *"Create a folder called TestProject on desktop and create a file called readme.txt inside it"*
> → CREATE_FOLDER → CREATE_FILE inside that folder — no manual steps

Compound "and" commands always bypass local regex and go straight to Gemini for
true multi-intent parsing. "Open Chrome, Spotify, and set volume to 70" fires all
three simultaneously — not just the first one.

---

### Autonomous Research Pipeline
You say one sentence. NOVA delivers a document.

> *"Research quantum computing"*
> → confirms intent → opens Google → performs 3 targeted searches → reads each
> results page using Gemini Vision → synthesises a full structured report →
> saves it to ~/research/quantum_computing.txt → offers to open it

No manual steps. No copy-paste. You ask, it delivers a file.

---

### Screen Reading (Gemini Vision)
NOVA captures your screen and reasons about it.

- Scroll-based multi-frame capture for long pages
- Staleness protection — stale context (>3 min) discarded, always reads what's on screen *now*
- Used automatically inside research, news briefing, and agentic plan pipelines
- *"What does it say"* / *"Read the page"* / *"What are the results"*

---

### News Briefing
> *"Tell me the tech news"* / *"Any AI news"* / *"Latest on crypto"*

NOVA opens worldmonitor.app, scroll-captures 3 viewport frames, sends all frames
to Gemini Vision in a single call, speaks a 3-sentence topic-focused summary.
Zero manual interaction.

---

### Proactive Awareness
NOVA doesn't wait to be asked.

A background daemon watches your active window title every 15 seconds.
Two-tier detection: fast regex heuristic first, Gemini Vision only if needed —
near-zero API cost during normal use.

When you open a research paper, watch a tutorial, or browse documentation —
NOVA notices and floats a suggestion banner on the HUD:
**"▶ Research it"** — one click fires the full research pipeline in the background.

30-minute cooldown per topic. You stay in flow. NOVA does the research.

---

### Memory & Learning
NOVA remembers everything that matters across sessions:

- **Location memory** — learns folder paths once, resolves instantly forever
- **App memory** — learns custom app launch paths
- **Behavior tracking** — notices which apps you open together, offers to set up your usual workspace on greeting
- **Named protocols** — record any sequence of actions, replay with one command. Supports both `run protocol X` and `run X protocol` word orders.
- **Named workspaces** — snapshot full environments (apps + folders + URLs), load with one command
- **Search history** — every search saved, queryable by voice
- **User profile** — your name, title, tone preferences, all persistent

---

### Floating HUD Overlay
Always-on-top frosted glass pill. No terminal. No browser extension. A compact
340×36px system indicator that expands on hover into a full response panel.

**Chat panel:**
- Dynamic height — grows as NOVA's response fills in, up to a configurable max
- Previous response shown as a single dimmed line above current response
- Scrollable for long responses
- Typewriter animation on every response
- Input bar always pinned to the bottom, never overlapped

**Settings panel:**
- **MODE** — auto / convo / search / research (forces routing override)
- **TTS SPEED** — live slider, persists across restarts
- **AI BACKEND** — auto / local / gemini (new — hot-swaps LLM at runtime)
- **GEMINI MODEL** — flash / pro
- **WAKE WORD** — clap / keyword
- **ADDRESS ME AS** — live text field

**All state persists across restarts** via `hud_prefs.json` and `config.yaml`.

**Other:**
- TTS mute, activity monitor, DND toggles in pill bar
- Ctrl+Space hotkey from anywhere
- Suggestion banners float above the pill — 12s auto-dismiss
- 1500ms startup guard prevents auto-expand on launch

---

## How It's Built

| Component | Technology |
|---|---|
| Wake word | Double-clap RMS detection (default) / Vosk keyword (optional) |
| Speech-to-text | OpenAI Whisper large-v3 (GPU, CUDA, FP16) |
| Text-to-speech | pyttsx3 (offline Windows voices) |
| LLM — cloud | Google Gemini 2.5 Flash (intent + answers + vision) |
| LLM — local | Ollama + llama3.2:3b (Q4_K_M, 2GB) |
| Vision / Screen | Gemini Vision (multimodal, multi-frame) |
| HUD overlay | PyQt6 (frameless, DWM acrylic blur, dynamic sizing) |
| OS automation | subprocess, pyautogui, Win32 API |
| Persistence | JSON (locations, apps, protocols, workspaces, prefs) |

Three-thread model: Qt event loop (HUD) · NOVA worker · background activity monitor

---

## Competitive Position

### vs Claude Code (Cowork)

| Feature | NOVA | Claude Code + Cowork |
|---|---|---|
| Interface | Floating HUD, voice-first | Terminal / IDE extension |
| Voice control | YES | NO |
| OS automation | YES — full desktop control | Limited (shell commands only) |
| Screen reading | YES — Gemini Vision | NO |
| Proactive awareness | YES — watches your desktop | NO |
| Local LLM (private mode) | YES — llama3.2:3b via Ollama | NO |
| Parallel tasks | Coming next | YES |
| Code understanding | NO | Deep |
| Memory across sessions | YES | NO |
| Works offline (STT/TTS) | YES | NO |
| Browser automation | YES | NO |

Claude Code wins on code editing depth. NOVA wins on everything else.

---

### vs OpenClaw

| Feature | NOVA | OpenClaw |
|---|---|---|
| Interface | Voice + floating HUD | WhatsApp / Telegram / chat |
| Email (Gmail) | Coming next | YES (core feature) |
| Calendar | Coming next | YES (core feature) |
| OS control (apps, files) | YES | NO |
| Voice pipeline (offline) | YES | NO |
| Screen reading | YES | NO |
| Browser automation | YES | NO |
| Local LLM / private mode | YES | NO |
| Proactive desktop awareness | YES | NO |
| Memory / learning | YES — deep | Unknown |
| Works offline | YES | NO (cloud-dependent) |
| Lives on your machine | YES | NO (their cloud) |

---

## What's Coming Next

### RAG Cross-Session Memory
Vector-embedded memory store (ChromaDB / FAISS). Every command, conversation turn, and correction is embedded and retrieved at inference time. The model gets relevant personal context injected automatically. NOVA stops knowing your folder paths and starts knowing how you work.

### Self-Improvement via LoRA Fine-Tuning
Correction logging: when NOVA misclassifies a command and you correct it, the correction is logged. Nightly scheduled LoRA fine-tune on `llama3.2:3b` incorporates corrections. The model adapts to your specific vocabulary and command patterns over time.

### Sub-Agent Specialists
Dedicated micro-models per domain:
- Intent classifier: TinyBERT fine-tuned on NOVA's command taxonomy — sub-10ms, zero generation
- Screen reader: local vision model (moondream2) for offline screen reading
- File ops: rule engine, zero LLM

### Parallel Task Execution (Cowork parity)
Multiple independent tasks running simultaneously. HUD tracks all threads. Architecture already supports this.

### Gmail + Google Calendar Integration
Full voice-driven email and calendar. Draft from conversation context. Attach research output. Read inbox as briefing. Closes the OpenClaw gap.

### Deep App Integration — WhatsApp + People Memory
People memory (names → numbers/emails). "Send this to Reshal on WhatsApp" just works. "Draft a mail to my manager about what we just discussed" — alias lookup, Gemini drafts from context, HUD preview, send.

### GPU Inference (Vulkan backend)
When Ollama adds Vulkan support for RDNA2, local inference drops from ~2s to ~200-300ms on the RX 6500M. Zero code changes required — backend is already abstracted.

---

*Built with Python. Designed for one user. Engineered to feel like having an actual
intelligent assistant — not a search bar with a microphone.*

*NOVA · v13.0*
