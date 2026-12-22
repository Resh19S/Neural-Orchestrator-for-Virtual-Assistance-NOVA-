# NOVA — Voice Assistant Documentation

---

# Capabilities Reference

NOVA is a voice-activated desktop automation assistant for Windows (a Fedora Linux port is in progress in `linux/`, text mode: `python3 linux/main.py`). Commands can be spoken (wake with a double-clap or "nova") or typed (`python main.py --text`). NOVA handles commands locally via regex first; ambiguous or complex commands fall back to Gemini.

---

## App Control

**Open an application**
- Simple: `open chrome` / `launch notepad` / `start spotify`
- Complex: `open chrome and search for python tutorials` (compound — opens Chrome then searches)

**Close an application**
- Simple: `close spotify` / `quit notepad` / `kill discord`

**Supported apps (whitelist):** Chrome, Notepad, Calculator, File Explorer, VS Code, Spotify, Word, Excel, PowerPoint, Paint, CMD, PowerShell, Task Manager, Discord, Steam, VLC, Snipping Tool, Settings

---

## Browser

**Google Search**
- Simple: `search for Python tutorials` / `google what is FastAPI`
- Complex: `search for machine learning courses` → then say `what are the results` to have NOVA read them aloud

**YouTube**
- Simple: `open YouTube`
- With query: `YouTube lo-fi music` / `open YouTube and search for cooking videos`

**Open URL**
- Simple: `open github.com` / `go to stackoverflow.com`

**Image Search**
- Simple: `search images of cats` / `show me pictures of the Eiffel Tower`
- Variations: `google images sunset photography` / `find photos of golden retrievers`

---

## File System

**Create folder**
- Simple: `create folder Notes` (creates on Desktop)
- Complex: `create folder Projects on desktop` / `make a new folder called Archive`
- In specific location: `create a folder in adire automations called claude-automations`

**Create file**
- Simple: `create file readme.txt`
- Context-aware: after opening a folder, `create file notes.txt` creates inside that folder

**Open folder**
- Simple: `open downloads` / `open documents folder`
- By name (auto-searches filesystem): `open nova` / `open my projects folder`
- NOVA auto-learns locations — if it can't find a folder it asks for the path and remembers it

**Open file**
- Simple: `open notes.txt` / `open the report`

**Delete file or folder** *(requires voice confirmation)*
- Simple: `delete file temp.txt` / `delete folder old_backup`

**Move file**
- Simple: `move report.txt to documents`

**List files/folders**
- Simple: `list files in downloads` / `show files on desktop`
- All items: `list all files in my internship folder`
- NOVA labels accurately: "3 files", "8 folders", or "11 items (3 files, 8 folders)"

---

## VS Code Integration

**Open in VS Code**
- Simple: `open nova in VS Code` / `open this project in code`
- Complex: `open the projects folder in VS Code`
- Resolves path via learned memory → alias → filesystem search → asks user
- When NOVA finds a folder and asks to open it, reply `open in vscode` to override to VS Code

---

## Screen Reading (Gemini Vision)

NOVA captures the screen and asks Gemini Vision what's on it. After a search, it auto-focuses Chrome before capturing. Stale context (> 3 minutes since last search) is discarded — so "what does it say" always reads what's actually on screen now.

**Trigger phrases**
- `what's on my screen` / `what's on the page`
- `read the screen` / `read the page`
- `what does it say` / `tell me what you see` / `what are the results`

**Suggested flow:**
1. `search for Python 3.13 release notes` — opens browser
2. `what are the results` — NOVA focuses Chrome, captures, reads aloud

---

## News Briefing

NOVA opens [worldmonitor.app](https://www.worldmonitor.app/), scroll-captures 3 viewport frames, sends them all to Gemini Vision in a single call, and speaks a 3-sentence spoken summary focused on the topic you asked about.

**Trigger phrases**
- `tell me the tech news` / `any AI news` / `what's happening in the world`
- `latest market news` / `any news on crypto`
- `give me a news briefing`

**Supported topics:** world, tech, AI, markets, finance, science, sports, weather, crypto, politics, health

---

## Proactive Awareness

A background daemon watches your active window title every 15 seconds. When NOVA detects you may be studying something, it floats a suggestion banner above the HUD pill.

- **Eye toggle (👁)** in the HUD turns this on/off (off by default)
- **DND toggle (🌙)** suppresses suggestions temporarily without disabling the monitor
- Banner shows topic and a "▶ Research it" button — one click fires the full research pipeline
- 30-minute cooldown per topic so it never spams the same suggestion
- Two-tier detection: fast regex check on window title first; Gemini Vision only fires if the heuristic passes (near-zero API cost during normal use)

---

## Research Pipeline (Confirmed)

"Research X" now requires confirmation before running — avoids accidentally triggering a 30-second multi-source pipeline.

- `research quantum computing` → NOVA asks: *"Should I run a full research pipeline on quantum computing, or just search Google?"*
- Reply `yes` → full pipeline (3 Google searches + Gemini Vision reads + structured report saved to file)
- Reply `no` → simple Google search
- `nevermind` → cancels

---

## System Control

**Volume:** `set volume to 50` / `volume 80`

**Screenshot:** `take a screenshot` — saves to Desktop

**Lock screen:** `lock` / `lock the computer`

**Minimize all:** `minimize all` / `show desktop`

**Shutdown** *(confirmation required):* `shut down` / `shutdown the computer`

**Restart** *(confirmation required):* `restart` / `reboot the PC`

---

## Clipboard

**Read:** `read my clipboard` / `what's in my clipboard`

**Copy text:** `copy hello world`

**Copy NOVA's last answer:** `copy that`

**Paste:** `paste` / `paste into notepad`

**Search clipboard:** `search my clipboard`

**Clear:** `clear clipboard`

---

## Q&A and Conversation

NOVA routes questions to Gemini and answers aloud. Conversational follow-ups (no command verb, previous turn was an answer) go directly to the answer call — skipping the intent parse for faster responses and fewer API calls.

**Simple:** `what is Python` / `who invented the internet`
**Follow-up:** `what is FastAPI` → `how does it compare to Flask`
**Trigger words:** `what`, `who`, `where`, `when`, `why`, `how`, `tell me about`, `define`, `explain`, `describe`

---

## Multi-step Agentic Plans

For complex goals NOVA decomposes the task into up to 6 sequential steps, each step's output feeding the next.

**Examples:**
> `search for best Python web frameworks and tell me what you see`
→ SEARCH_GOOGLE → wait for page load → READ_SCREEN (Gemini Vision) → speaks summary

> `create a folder called TestProject on desktop and create a file called readme.txt inside it`
→ CREATE_FOLDER → CREATE_FILE inside that folder

**Compound "and" commands** always bypass local regex and go straight to Gemini for proper multi-intent array parsing. `open Chrome and Spotify and set volume to 70` fires all three actions — not just the first one.

---

## Protocols

Named sequences of actions saved and replayed by voice.

**Save:** run some commands → `save that as protocol morning`
**Run:** `execute protocol morning` / `run protocol morning`
**List:** `list all protocols`
**Inspect:** `show me the morning protocol`
**Edit:**
- `add a step to morning protocol` → reply with e.g. `OPEN_APP app=discord`
- `remove step 2 from morning protocol`
- `rename morning protocol to startup`
- `delete the startup protocol`

---

## Memory Brain

### Location Memory
NOVA auto-learns folder locations. Once learned, `open nova` always resolves instantly.

- `what folders do you know` / `show saved locations`
- `forget the internship path`
- `update the nova path to D:/projects/NOVA`
- `I moved internship folder to desktop keep it in mind`
- `internship is now at C:/projects/work/internship`

### App Memory
- `what apps have you learned` / `show learned apps`
- `forget ravenfield app`

### User Profile
- `what do you know about me` / `show my profile`
- `change my title to Boss` / `change my name to Reshal`
- `what are my preferences`
- `add a preference: always respond in bullet points`
- `remove preference 1`

### Behavioral Memory & Startup Suggestions
NOVA tracks which apps you open together. On greeting it may offer:
> *"Hey. Based on your recent sessions, want me to set up your usual workspace? That's Chrome, VS Code, and Spotify."*

---

## Search History

Every Google/YouTube/image/URL search is saved (cap: 200 entries, 60-day TTL).

- `what have I been searching`
- `show my youtube search history`
- `what was that react thing I searched`
- `find my searches about python`
- `clear my search history`

---

## Workspaces

Named snapshots of apps + folders + URLs + VS Code paths.

**Create:** `create a dev workspace` → `add chrome to dev workspace`
**Snapshot current state:** `save what I have open as morning workspace`
**Load:** `load my dev workspace`
**Inspect:** `show my dev workspace` / `list my workspaces`
**Edit:** `remove spotify from dev workspace` / `rename dev workspace to focus`
**Delete:** `delete the morning workspace`

---

## Quick URLs

Named URL shortcuts.

**Save:** `remember my dev server is localhost:3000` / `save github.com as my github`
**Open:** `open my dev server` / `go to my github`
**List:** `what urls do I have saved`
**Delete:** `forget my dev server url`

---

## Personality & Tone (Live Reload)

Changes write to `config/config.yaml` and apply immediately — no restart.

- `call me Boss from now on`
- `change my title to Boss`
- `be more concise from now on`

Response length is context-aware: greetings get 1-2 sentences; technical questions get full answers. The `length_hint` is set per intent type — casual conversation never triggers a 20-second TTS monologue.

---

## Session Management

**End session:** `thanks` / `bye` / `that's all` / `stop listening` / `goodnight`

**Confirmation for destructive actions** (delete, shutdown, restart): NOVA asks, listens for `yes/yeah/sure` or `no/cancel/nope`.

---

## Input Modes

| Mode | How | Command |
|---|---|---|
| Voice (wake-word) | Double-clap or say "nova" | `python main.py` |
| Voice (continuous) | Stays active until silence | set `conversation_mode: continuous` in config |
| Text | Type in terminal | `python main.py --text` |

---

## Configuration (`config/config.yaml`)

| Setting | Default | What it does |
|---|---|---|
| `wake_word.mode` | `clap` | `clap` = double-clap, `keyword` = say "nova" |
| `wake_word.clap_threshold` | `1000` | RMS amplitude for clap detection |
| `speech.model_size` | `large-v3` | Whisper model size |
| `speech.silence_threshold` | `500` | RMS below which audio is considered silent |
| `speech.silence_duration` | `2.0` | Seconds of silence before stopping recording |
| `speech.conversation_mode` | `continuous` | `wake_word` = one command; `continuous` = stays active |
| `llm.model` | `gemini-2.0-flash` | Gemini model |
| `llm.retry_delay` | `15.0` | Seconds before retrying on 429 rate limit |
| `context.max_history` | `10` | Conversation turns kept in context |
| `user_profile.title` | `Sir` | How NOVA addresses you |
| `tts.rate` | `180` | TTS words per minute |

---

---

# Test Commands

Run with: `python main.py --text`

---

## Single-Step (local regex — fast, no LLM)

```
open chrome
open notepad
open calculator
close chrome
set volume to 60
take a screenshot
lock the computer
minimize all windows
open youtube
```

---

## Single-Step (LLM)

```
what is the capital of France
what is 15 percent of 340
who invented the telephone
what year did world war 2 end
how far is the moon from earth
explain what a REST API is
define recursion
```

---

## Multi-Intent Array

```
open chrome and open notepad
close chrome and close notepad
open spotify and set volume to 70
```

---

## Agentic PLAN

```
search for augmented AI and tell me about it
search for latest python version and tell me what's new in it
create a folder called TestProject on desktop and create a file called readme.txt inside it
search for fastapi documentation and tell me what FastAPI is
```

---

## Clipboard

```
copy hello world
read my clipboard
clear my clipboard
paste
paste into notepad
search for what I copied
copy that
```

---

## File Management

```
create folder TestFolder on desktop
create file notes.txt on desktop
list files on desktop
list all files in my internship folder
open file desktop/notes.txt
create a folder in TestFolder called subfolder
```

---

## Browser

```
open youtube and search for lofi hip hop
youtube study music
search for python tutorials
google best VS Code extensions
open url https://github.com
```

---

## System Control

```
set volume to 0
set volume to 100
take a screenshot
minimize all
lock
```

---

## Session / Edge Cases

```
thanks
bye
stop listening
goodnight
```

---

## Screen Reading (READ_SCREEN)

```
what's on my screen
read the screen
what does it say
tell me what you see
what are the results
```

Suggested flow:
1. `search for python 3.13 release notes`
2. `what are the results`

---

## News Briefing

```
tell me the tech news
what's happening in the world
any AI news
latest market news
give me a news briefing
what's happening with crypto
any sports news
```

---

## Research Pipeline

```
research quantum computing
```
→ confirmation prompt →
```
yes
```
→ full pipeline (3 searches, Gemini Vision reads, report saved)

```
research on neural networks
no
```
→ falls back to Google search

---

## Conversation / JARVIS Personality

```
hi nova
how are you
good morning
how are the systems
what can you do
who made you
```

---

## Follow-up Context

```
what is react
tell me more about it
how does it compare to vue
give me an example
so which one should I use for a small project
```

Expected: each reply uses prior context. Last one should be a conversational follow-up (1 API call, not 2).

---

## Regression Checklist

| Command | Expected action | Pass? |
|---|---|---|
| `open chrome` | OPEN_APP + proactive hint spoken | |
| `what is 2 + 2` | ANSWER "4" | |
| `open chrome and open notepad` | Array [OPEN_APP, OPEN_APP] — both fire | |
| `open chrome and spotify and set volume to 70` | Array of 3 intents — all fire | |
| `search for python and tell me about it` | PLAN → SEARCH + ANSWER | |
| `research on quantum computing` | confirmation prompt (not immediate search) | |
| `research on quantum computing` → `yes` | full pipeline fires | |
| `research on quantum computing` → `no` | simple Google search | |
| `tell me the tech news` | READ_NEWS → worldmonitor.app → 3-sentence summary | |
| `what's happening in the world` | READ_NEWS topic=world | |
| `set volume to 50` | SET_VOLUME 50 | |
| `take a screenshot` | SCREENSHOT + hint spoken | |
| `copy hello world` | CLIPBOARD_WRITE | |
| `read my clipboard` | CLIPBOARD_READ | |
| `what's on my screen` | READ_SCREEN → Vision answer | |
| `bye` | END_SESSION | |
| `load my dev workspace` | WORKSPACE_LOAD | |
| `what have I been searching` | SEARCH_HISTORY_QUERY | |
| `open my dev server` | OPEN_URL_SHORTCUT | |
| `call me Boss from now on` | PERSONALITY_CHANGE → config write | |
| `can you open my games folder` | OPEN_FOLDER (not URL shortcut) | |
| `open excelbot folder` | OPEN_FOLDER (not OPEN_APP excel) | |
| `list all files in my internship folder` | LIST_FILES, all items shown | |
| `create a folder in X called Y` | CREATE_FOLDER at correct path | |
| `execute protocol work` | OPEN_IN_VSCODE → SEARCH_GOOGLE → OPEN_YOUTUBE (no profile picker) | |
| `hi nova` | greeting → 1-2 sentence response (not a 6-sentence monologue) | |

---

## Custom App Launcher

```
open ravenfield
```
Expected first time: asks for `.exe` path. Provide it. Launches and saves.

```
open ravenfield
```
Expected second time: launches immediately from `data/learned_apps.json`.

```
what apps have you learned
forget ravenfield app
```

---

## Smart Folder Finding

```
open rex folder
```
Expected: *"Found it — it's in ~/path. Should I open it?"*

```
yes
open it in vscode
```
Expected: second reply opens in VS Code instead of Explorer.

```
open someunknownfolder
```
Expected: asks for full path.

```
do you know where my projects folder is
where is my internship folder
```
Expected: searches, reports, asks to open.

---

## Casual Location Updates

```
I moved internship folder to desktop keep it in mind
internship is now at C:/projects/work/internship
update the nova path to D:/projects/NOVA
```

---

## Protocols

```
open chrome
open spotify
save that as protocol morning
execute protocol morning
list all protocols
show me the morning protocol
add a step to morning protocol
```
Reply: `OPEN_APP app=discord`
```
remove step 2 from morning protocol
rename morning protocol to startup
delete the startup protocol
```

---

## Search History

```
search for react hooks
search for python async tutorial
play lo-fi hip hop on youtube
what have I been searching
show my youtube search history
what was that react thing I searched
clear my search history
```

---

## Workspaces

```
create a dev workspace
add chrome to dev workspace
save what I have open as morning workspace
list my workspaces
show my dev workspace
load my dev workspace
remove spotify from dev workspace
rename dev workspace to focus
delete the morning workspace
```

---

## Quick URLs

```
remember my dev server is localhost:3000
save github.com as my github
open my dev server
what urls do I have saved
forget my dev server url
```

---

## Personality & Tone

```
call me Boss from now on
call me Reshal
change my title to Boss
be more concise from now on
```
Expected: confirms change, applies immediately in next response. Verify with `what do you know about me`.
