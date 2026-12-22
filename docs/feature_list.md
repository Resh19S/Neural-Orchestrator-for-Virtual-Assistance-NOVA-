# NOVA — Feature List

> **Linux port:** every feature below except the HUD, voice input/output and the proactive activity monitor is ported to Fedora Linux in `linux/` and covered by `linux/bench/capabilities.py`. On Linux, search, news and research read page text instead of screenshots, and screen reading uses the local Qwen model. See `linux/DESIGN.md`.

---

## App Control

| Feature | Command | Output |
|---|---|---|
| Open app | `"open chrome"` / `"launch spotify"` / `"start discord"` | Opens the named application |
| Close app | `"close chrome"` / `"quit spotify"` / `"kill discord"` | Closes / terminates the named application |
| Open in VS Code | `"open nova in vscode"` / `"open internship in vs code"` | Opens folder or file in VS Code editor |

---

## File & Folder Management

| Feature | Command | Output |
|---|---|---|
| Open folder | `"open nova folder"` / `"go to downloads"` / `"show my projects"` | Opens folder in Windows Explorer |
| Find folder | `"where is my internship folder"` / `"find the games folder"` | Searches filesystem, asks to open if found |
| Create folder | `"create folder Notes on desktop"` / `"make a new folder called temp"` | Creates folder at specified or inferred path |
| Create file | `"create a file called readme.txt"` / `"make a new text file named todo"` | Creates file at specified path |
| Delete | `"delete the old folder"` / `"remove that file"` | Deletes file or folder (confirms before destructive ops) |
| Move file | `"move the file to downloads"` / `"move internship to desktop"` | Moves file or folder to destination |
| Open file | `"open the readme file"` / `"open notes.txt"` | Opens file with default system application |
| List files | `"list files in downloads"` / `"show what's in my projects folder"` | Lists directory contents in HUD |

---

## Browser & Search

| Feature | Command | Output |
|---|---|---|
| Google search | `"search for python tutorials"` / `"google ducati v4"` | Opens Google search results in browser |
| YouTube | `"play lo-fi music"` / `"youtube cats videos"` / `"open youtube"` | Opens YouTube with search query or homepage |
| Image search | `"search images of sunset"` / `"show me pictures of ducati v4"` | Opens Google Images for query |
| Open URL shortcut | `"open github"` / `"go to perplexity"` / `"open my dev server"` | Opens saved URL shortcut in browser |
| Save URL | `"save github.com as my github"` / `"remember localhost:3000 as dev server"` | Saves named URL to quick_urls.json |
| List URLs | `"what urls do I have saved"` / `"list my shortcuts"` | Lists all saved URL shortcuts |
| Delete URL | `"forget my dev server url"` / `"delete the notion shortcut"` | Removes URL from saved shortcuts |

---

## Screen & Vision

| Feature | Command | Output |
|---|---|---|
| Read screen | `"whats on my screen"` / `"read my screen"` / `"use vision"` | Takes screenshot, sends to Gemini vision, speaks what it sees |
| Screenshot | `"take a screenshot"` / `"screenshot"` | Captures and saves a screenshot |

---

## System Control

| Feature | Command | Output |
|---|---|---|
| Set volume | `"set volume to 50"` / `"volume 70"` | Sets system volume to specified level (0–100) |
| Lock screen | `"lock the computer"` / `"lock screen"` | Locks Windows immediately |
| Shutdown | `"shut down"` / `"power off the pc"` | Shuts down Windows (confirms first) |
| Restart | `"restart the computer"` / `"reboot"` | Restarts Windows (confirms first) |
| Minimize all | `"minimize all windows"` / `"show the desktop"` | Minimizes all open windows |

---

## Clipboard

| Feature | Command | Output |
|---|---|---|
| Read clipboard | `"read my clipboard"` / `"what's in my clipboard"` | Speaks current clipboard contents |
| Write clipboard | `"copy hello world to clipboard"` | Writes specified text to clipboard |
| Paste clipboard | `"paste clipboard"` | Pastes clipboard contents into active window |
| Clear clipboard | `"clear my clipboard"` | Empties the clipboard |

---

## Knowledge & Research

| Feature | Command | Output |
|---|---|---|
| Answer question | `"whats the fastest ducati"` / `"how does JWT work"` | Gemini answers from training knowledge, spoken via TTS |
| Research topic | `"research quantum computing"` / `"look into Michael Dunlop Ducati"` | Multi-source web research, compiled report saved to ~/research/ |
| Read news | `"tell me the tech news"` / `"what's happening in AI"` / `"latest headlines"` | Scrapes and summarises live news headlines by topic |
| Read webpage | `"read that page"` / `"summarise what's on screen"` | Fetches and summarises webpage content via Gemini |

---

## Protocols (Named Action Chains)

| Feature | Command | Output |
|---|---|---|
| Run protocol | `"run work protocol"` / `"execute morning protocol"` / `"activate rest mode"` | Runs all steps in the named protocol in sequence |
| Save protocol | `"save that as a protocol called focus"` | Saves last executed actions as a named reusable protocol |
| List protocols | `"list my protocols"` / `"what protocols do I have"` | Lists all saved protocol names |

**Saved protocols:**
| Name | Steps |
|---|---|
| `work` | Open projects in VS Code → search Perplexity → open YouTube |
| `rest` | Open games folder → open Steam |
| `morning` | Open Chrome → open NOVA in VS Code → set volume to 40 |
| `focus` | Minimize all → set volume to 30 |
| `dev` | Open NOVA in VS Code → open Chrome → open Discord |
| `research mode` | Open Chrome → minimize all → set volume to 20 |
| `shutdown routine` | Screenshot → lock screen |

---

## Workspaces (Window Snapshots)

| Feature | Command | Output |
|---|---|---|
| Load workspace | `"load my dev workspace"` / `"open chill setup"` | Opens all apps, folders, and URLs in the saved workspace |
| Save workspace | `"save current state as dev"` / `"create a workspace called gaming"` | Snapshots current open apps/folders/URLs as a named workspace |
| List workspaces | `"list workspaces"` / `"what workspaces do I have"` | Lists all saved workspace names |

**Saved workspaces:** dev, internship, gaming, research, chill

---

## Memory & Learning

| Feature | Command | Output |
|---|---|---|
| Remember fact | `"remember that I prefer Opera over Chrome"` | Saves to session_memory.json, injected into every future LLM prompt |
| Remember preference | `"from now on always use brief answers"` / `"I prefer dark themes"` | Saved as preference type, persists across all sessions |
| Forget memory | `"forget the Opera preference"` / `"forget that"` | Fuzzy-matches and deletes from session memory |
| List memories | `"what do you remember about me"` / `"list all memories"` | Shows all saved persistent memories sorted by relevance score |
| Learn app path | When NOVA can't find an app, it asks for the path and saves it | Saved to learned_apps.json, never asks again |
| Learn folder path | When NOVA can't find a folder, it asks for the path and saves it | Saved to learned_locations.json, never asks again |
| Learn URL | `"save github.com as my github"` | Saved to quick_urls.json with optional tags |

---

## Context & Awareness

| Feature | Command / Trigger | Output |
|---|---|---|
| Context graph | Auto — triggered by opening folders, running protocols, starting research | Tracks active project focus, current mode, pending threads — injected into LLM |
| Intent extraction | Auto — fires when command contains a short noise preamble | Strips `"I'll be working on Nova today,"` prefix, saves it as context, routes clean command |
| Rich parse | Auto — fires on long conversational inputs (>50 chars) with transitional markers | Gemini extracts intents + context notes + proactive suggestion from natural speech |
| Pronoun resolution | `"open it"` / `"search that"` / `"research on it"` | Resolves to last opened path or last discussed subject automatically |
| Auto location update | `"just a heads up I moved internship to desktop, open it"` | Updates learned_locations.json and opens from new path in one command |

---

## Proactive Intelligence (Activity Monitor)

| Feature | Trigger | Output |
|---|---|---|
| Study detection | Active window = Wikipedia / tutorial / docs / educational YouTube | `"Studying X, Sir? Want me to research it in the background?"` |
| Gaming detection | Active window = Steam / game site / gameplay YouTube | `"Noticed you're looking at X. Want me to open the games folder?"` |
| News detection | Active window = BBC / TechCrunch / Reuters / Hacker News | `"Following X, Sir? Want me to pull a live briefing?"` |
| Coding detection | Active window = VS Code / GitHub / Stack Overflow | `"Working on X, Sir? Want me to open it in VS Code?"` |
| URL domain fallback | Browser title has no keywords but URL is on a known domain | Classifies by domain (bbc.com → news, github.com → coding) |
| Context graph update | Any confirmed detection | Updates active_focus in context_graph.json silently regardless of DND |

**HUD controls:**
- Eye icon — enables/disables the activity monitor
- Moon icon — DND: silences suggestions without stopping detection
- Both states persist across restarts via hud_prefs.json

---

## Conversation & Modes

| Feature | Command | Output |
|---|---|---|
| Conversational mode | `"switch to convo mode"` | Every input goes to Gemini as plain conversation, no command routing |
| Search mode | `"search mode"` | Every input triggers a Google search |
| Research mode | `"research mode"` | Every input triggers deep research pipeline |
| Auto mode | `"auto mode"` / `"back to normal"` | Returns to normal regex → fuzzy → LLM routing |
| End session | `"thanks bye"` / `"stop listening"` / `"go to sleep"` | NOVA returns to standby / wake-word listening |

---

## Profile & Personality

| Feature | Command | Output |
|---|---|---|
| Change title | `"call me Boss"` / `"stop calling me Sir"` | Changes how NOVA addresses you, persists in config.yaml |
| Set preference | `"be more concise"` / `"always use technical language"` | Saved to user profile preferences, injected into every LLM response |
| View profile | `"what do you know about me"` | Shows saved name, title, role, preferences |

---

## Search History

| Feature | Command | Output |
|---|---|---|
| View history | `"what have I been searching"` / `"show my search history"` | Lists recent Google / YouTube / image searches |
| Filter by type | `"show my youtube history"` / `"recent google searches"` | Filters history by search type |
| Find past search | `"what was that nodejs thing I searched"` | Searches history by keyword |
| Clear history | `"clear my search history"` | Wipes search_history.json |

---

## Startup Intelligence

| Feature | Trigger | Output |
|---|---|---|
| Startup suggestion | On first greeting, if consistent startup pattern detected across 3+ sessions | `"Want me to set up your usual workspace? That's VS Code, Chrome, Discord."` |
| Time-aware greeting | On wake activation | `"Good morning Sir"` / `"Good evening Sir"` / `"You're up late, Sir"` |

---

## Fuzzy Command Matching

Any command variant, typo, or paraphrase is matched intelligently — no exact phrasing required.

| You say | NOVA understands |
|---|---|
| `"serach for pytorch"` | SEARCH_GOOGLE — pytorch |
| `"tke a screenshot"` | SCREENSHOT |
| `"whats on my screen"` (no apostrophe) | READ_SCREEN |
| `"reed my screen"` | READ_SCREEN |
| `"clos chrome"` | Fallback to LLM (too ambiguous) |
| `"lok up machine learning"` | SEARCH_GOOGLE |

Powered by `sentence-transformers all-MiniLM-L6-v2` (~90MB, ~5ms per query).
