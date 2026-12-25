# NOVA for Linux: design (branch `nova-linux-browser`, based on `claude/nova-linux-advanced-1766200000`)

Everything Linux-only lives in `linux/`. The Windows code in the repo root (`core/`, `system_control/`, `hud/`, `main.py`) is untouched and is reference only.

| Path | What it is |
|---|---|
| `linux/main.py` | Text-mode entry point (keyboard REPL in place of voice until the voice pipeline is ported) |
| `linux/core/` | The Windows brain, ported: commander, llm_manager (local-first), memory, protocols, workspaces, context |
| `linux/system_control/` | Linux versions of the Windows modules, same function names (apps, browser, files, volume, clipboard, screen, web) |
| `linux/config/` | `config.yaml` for Linux, `settings.py`, `api_keys.py` (free Gemini key only), `secrets.yaml` (gitignored) |
| `linux/data/` | Learned locations, apps, protocols, URLs, workspaces, migrated from Windows |
| `linux/nova_linux/` | New Linux-only core from the first milestone: router, risk engine, close-guard, agent loop, undo journal, browser hand-off |
| `linux/bin/nova-brain` | Starts the local brain (llama-server) |
| `linux/bench/` | `tooltest.py` (model tool picking), `capabilities.py` (routing), `live_system.py` (real actions) |
| `linux/tools/migrate_windows_data.py` | One-off conversion of the Windows data files to Linux paths |

Run the unit tests from the repo root with `pytest linux`.

Target machine: Fedora, GNOME on Wayland, AMD RX 6500 (4 GB, Vulkan/RADV, no ROCm), `/` and `/home` are separate btrfs subvolumes (`root`, `home`) on one NVMe partition.

## Who provides what

| Layer | Used as-is | NOVA's own |
|---|---|---|
| Wake word | openWakeWord (needs a custom "nova" model trained) | capture ring buffer, wake-to-listen state machine |
| End of speech | Silero VAD | padding/trim rules, max length |
| STT | whisper.cpp + Vulkan | server wrapper, vocabulary prompt, post-correction, WER benchmark |
| Desktop | computer-use-linux (AT-SPI MCP) | agent loop, risk engine, close-guard, step limit |
| Own tools | wpctl, wl-clipboard, gio | volume, files, apps from `.desktop` entries (media/MPRIS not yet) |
| Browser | Playwright MCP, browser-use | hand-off rules, injection limits |
| Brain | Qwen3.5 4B on llama.cpp (Vulkan); Gemini free tier as capped fallback | ported commander: regex patterns, then the LLM for anything loose |
| Undo | btrfs | undo journal |
| Voice out | Piper | overlay UI |

## Done in this milestone (pure logic, tested, no desktop needed)

- `router/`: pattern tier + pluggable tier chain (a failing tier is skipped).
- `risk.py`: default-deny; paths resolved through `..` and symlinks; home-only; protected dirs.
- `closeguard.py`: detects save/discard dialogs and unsaved-title markers on an accessibility tree.
- `agent/loop.py`: plan, one step, observe; risk check first; step limit; stops on block, decline, repeated failure or an unsaved-work prompt.
- `undo/journal.py`: command builders for snapshot + per-path reflink restore, and inverse commands.

## Decisions driven by GNOME + Wayland

- **Overlay (floating pill):** GNOME does not support layer-shell, and a native Wayland client cannot place itself or stay on top. Plan (2026-12-22): first run the existing PyQt pill under XWayland (`QT_QPA_PLATFORM=xcb`), where it can still position itself and request always-on-top. If that is not good enough, fall back to a small GNOME Shell extension (top-bar indicator + popup) talking D-Bus to NOVA. Not started: it comes after all capability tests pass.
- **Hotkey:** a GNOME custom keybinding (gsettings) runs `nova-ctl toggle`, which calls NOVA over D-Bus. No global key grabbing.
- **Input:** prefer AT-SPI actions (no injection needed). For raw clicks/keys use the RemoteDesktop portal (libei) with a stored restore token; ydotool is the fallback and needs uinput access. To be verified on the machine.
- **Screenshots:** xdg-desktop-portal Screenshot, only for apps with no accessibility tree.
- **Accessibility:** Chromium/Electron expose a tree only with accessibility enabled (e.g. `--force-renderer-accessibility`). To be verified per app.

## Decisions driven by btrfs

- Snapshot `/home` read-only into `/home/.nova-snapshots/<id>` before any CONFIRM-level file step. A snapshot is O(1).
- Undo = reflink-copy only the touched paths back (`cp -a --reflink=auto`), so unrelated later work is not rolled back.
- Snapshot failure aborts the risky step.
- Needs root: add a sudoers rule limited to `btrfs subvolume snapshot -r` (and `delete` for pruning under `.nova-snapshots`). Retention/pruning is not written yet.
- `/` is not snapshotted. System-level changes (dnf, services) are out of scope for now and would always need confirmation.
- Not covered by snapshots: browser actions, app state, GNOME settings. Those need their own inverse commands.

## Desktop control: computer-use-linux, checked on the target machine (2026-12-22)

Checked v0.7.73 (agent-sh/computer-use-linux, Rust, MIT) on the user's Fedora 44, GNOME Shell 50.6, Wayland, using its read-only `doctor` report.
Upstream validates it on GNOME 50.1 Wayland, so this desktop is its main target.

What it offers: AT-SPI trees with stable element handles, semantic click/set_value/perform_action, window listing and focus through its own GNOME Shell extension, portal-based input on Wayland, and a screenshot plus fresh tree after any action in the same call.

Multi-step: `run_batch` runs a fixed list of calls and `js` runs a script, but nothing plans or adapts to what it sees. So it is not forked or changed. NOVA's `AgentLoop` drives it over MCP: executor = one tool call, observer = `get_app_state` with a minimal tree. Its own docs say hosts must confirm submit/send/delete/purchase, which our risk engine does.

Blockers found on this machine (all setup, no code):

| Blocker | Fix |
|---|---|
| AT-SPI off (`toolkit-accessibility` false) | Done: accessibility enabled (2026-12-22) |
| No window listing (GNOME denies Introspect) | Extension `computer-use-linux@avifenesh.dev` installed and enabled; **needs one log out and in** |
| Screenshot unverified | first `get_app_state` will show a portal consent prompt |
| Pointer input | portal is the only route; `/dev/uinput` not writable, no ydotool |

Not yet measured: tree quality per app (Chromium/Electron need accessibility flags), action reliability.

## Browser: whole goals handed to browser-use

browser-use is itself an agent, so NOVA hands it one goal as one `browser_task` step and does not drive single clicks (`linux/nova_linux/browser/`).

- Before the hand-off, `browser/goal_risk.py` checks the goal text in plain code. Login or account access, payment or booking, sending or posting, account changes, form submission and downloads all need the user's yes. Read-only research runs without asking. The planner can add a confirmation but never remove one.
- The task sent to browser-use forbids every risky category the user did not approve, and tells it to stop with `NEEDS_PERMISSION: ...` if it needs one. NOVA then asks the user a second time and reruns with that permission (one rerun by default).
- Web text comes back wrapped as `<untrusted_web_result>` and capped, so later prompts treat it as data.
- `browser_use_adapter.py` is written from the README and not yet run against an installed browser-use.

## Local models: measured on the target laptop (2026-12-22)

Hardware: Ryzen 5 5600H, 14 GB RAM, RX 6500M 4 GB (Vulkan1), Vega iGPU borrowing up to 8 GB of system RAM (Vulkan0). Runtimes live in `~/.local/share/nova/`: llama.cpp b13605 Vulkan build, whisper.cpp v1.9.6 built with Vulkan in the `nova-build` toolbox.

Split that works: **Qwen3.5 4B on the RX 6500, Whisper on the Vega.** Running both at once slowed neither.

| Brain: Qwen3.5 4B Q4_K_M (2.7 GB) | RX 6500 | Vega | CPU (6 threads) |
|---|---|---|---|
| Reading the prompt (tokens/s) | ~480 | 154 | 69 |
| Writing the reply (tokens/s) | ~31 | 11.6 | 11.8 |

Tool picking, 20 NOVA commands (`linux/bench/tooltest.py`, run against llama-server with `--jinja`):

| Mode | Correct | Median | Worst |
|---|---|---|---|
| Thinking off | 15/20 strict, about 18 counting acceptable replies | 1.2 s | 1.9 s (5 s first call) |
| Thinking on | 18/20 strict, all acceptable | 3.2 s | 16.9 s |

With thinking off it misses two-action commands (does only the first) and calls `answer` instead of stopping when a plan is finished. Plan: thinking off for single commands, on for multi-step planning. Use enums in tool schemas (it said `skip` for `next`) and map lowercase `~/documents` to the real XDG folders in code.

| Whisper on the Vega, 11 s clip | Encode | Total |
|---|---|---|
| large-v3-turbo Q8_0, full 30 s window | 2.5 s | 3.5 s |
| large-v3-turbo Q8_0, `-ac 600` | 0.9 s | 1.6 s (includes 0.65 s model load) |
| large-v3 Q5_0, full window | 2.9 s | 5.3 s |
| large-v3-turbo Q8_0 on CPU | 8.5 s | 9.6 s |

All transcripts were exact. Not yet tested: Indian-accented recordings of the user, which decide turbo vs large-v3.

## Speech-to-text

Accuracy for Indian-accented English comes first. Measured choice: large-v3-turbo Q8_0 on the Vega with `-ac 600` (table above); large-v3 Q5_0 stays as the fallback if turbo mishears the user. To decide with a WER benchmark on the user's own recordings. `config.yaml` defaults to large-v3-turbo.

## Port of the Windows brain (2026-12-23)

The Windows NOVA brain was copied into `linux/` from the latest Windows working copy and its Windows calls swapped for Linux ones. Same public functions, so `commander.py` changed only where it called Windows directly.

| Windows | Linux |
|---|---|
| Gemini (prepaid key) for every LLM call | Local Qwen3.5 4B via llama-server; Gemini **free-tier key only** as a fallback, capped at 40 calls/day (`data/cloud_usage.json`). The prepaid key is never read. |
| Gemini vision | Qwen3.5 vision projector (mmproj), images sent at 1024 px max (12 s, same accuracy as 1344 px) |
| `.exe` registry, Start-menu search | `.desktop` entries (system, user, Flatpak); aliases: chrome = default browser, notepad = Text Editor, explorer = Files, terminal = Ptyxis |
| explorer.exe / notepad.exe | `gio open` |
| pycaw volume | `wpctl` |
| pyperclip, Ctrl+V via pyautogui | `wl-copy` / `wl-paste`, Ctrl+V via computer-use-linux |
| win32gui windows, UIAutomation URL | computer-use-linux `list_windows`, `focused_window`, `get_app_state` (AT-SPI) |
| Screenshot via PIL ImageGrab | computer-use-linux `screenshot` (needs the GNOME extension) |
| Browser screenshots + vision for search, news, research | Text pipeline: Bing HTML results, page text, RSS feeds, Wikipedia API, summarised by Qwen. Faster and works without screen capture. |
| `C:\` paths, drive letters | Home + `/mnt/windows`; spoken `C:/...` is mapped to `/mnt/windows/...` |
| Forbidden: `C:\Windows`, Program Files | `/etc`, `/usr`, `/boot`, `/var`, `/proc`, `/sys`, `/dev`, `/root`, `/bin`, `/lib*`, `/opt`, Windows system folders, plus `~/.ssh`, `~/.gnupg`, keyrings, NOVA's own config |

Not ported yet: wake word, Whisper capture, TTS (voice pipeline), the HUD.

The brain server runs in its own systemd scope capped at 3 GB (`NOVA_BRAIN_MEM`), so if RAM runs out only the brain is killed. **Root cause of the out-of-memory kills (2026-12-23):** llama-server keeps saved prompt states in system RAM, up to 8 GB by default (`--cache-ram`). It filled RAM and took VS Code down, then hit the 3 GB cap. `nova-brain` now passes `--cache-ram 768` (`NOVA_BRAIN_CACHE_MB`); the brain's real memory then levels off at ~1.6 GB over 500+ requests.

### Typo tolerance (`core/spell.py`)

Hurried typing ("opin oper") and Whisper slips must not cost an LLM call. The existing first-verb fixer already turned "opin" into "open"; names were the gap ("oper", "discrod", "mornign", and "stem" even opened System Monitor). Two local layers, ~1 ms:

1. **Name snapping** in `_dispatch`: the target of OPEN_APP, CLOSE_APP, OPEN_URL_SHORTCUT, OPEN_FOLDER, FIND_FOLDER, OPEN_IN_VSCODE, LIST_FILES, EXECUTE_PROTOCOL and WORKSPACE_LOAD is matched against everything NOVA knows of that kind (installed apps and aliases, XDG folders and learned locations, protocols, workspaces, saved URLs). Exact names pass through; otherwise the unique closest name within 1 edit (2 for 8+ letters, adjacent swaps count as one) wins. Ties prefer the same first letter, then a real dictionary word (a learned misspelling "downlaods" loses to "downloads").
2. **Whole-command retry**: if no regex matches, misspelled command words are fixed ("set volme to 30") and the regex layer is tried once more before the LLM. Real English words (`/usr/share/dict/words`) are never changed, so "older" does not become "folder".

The open-anything resolver also gained a known-folder step, so "open nova" opens the folder instead of offering nova.com.

### Casual speech, edge cases and follow-ups (`core/casual.py`, 2026-12-24)

Loose speech is handled locally before routing, ~0 ms:

- **Fillers** are stripped around a command: "uh yo open discord rn", "can you like open my nova folder real quick".
- **Vague volume**: louder/quieter ±10, "a bit" ±5, "really/way/a lot" ±25, "too loud"/"my ears" down, "I can't hear anything" +20, "all the way up" 100, mute/unmute. `SET_VOLUME` takes `level`, `delta` or `mute`. Questions ("how loud is a jet engine"), "play loud music" and multi-step sentences are left alone.
- **Bare verbs** ("open", "play") ask back ("Open what, Sir?"); the next short reply completes the command.
- **Refusals and honest limits**: "close everything" and "delete everything in X" are refused; Wi-Fi, Bluetooth, brightness, reminders, alarms and timers say they are not supported yet. "delete /etc" is refused as protected before any confirmation, and a missing path is reported instead of confirmed.
- **Dropped names**: when the 4B brain picks the right action but leaves the name empty, it is recovered from the words ("my nova folder" → nova, "the folder I was working in" → current focus project, "lod my dve workspace" → dev).
- **Conversation history**: `Commander.handle()` (process + record the turn) is now what front ends call. Before this the Linux port recorded no history, so "close it", "and what about france" and "close the second one" could not work. A leading "and" no longer counts as a second action.

Bugs fixed on the way: "delete X" and "remove X" were treated as "forget a memory" (now only "forget X" or "delete the note about X"); the first-word verb fixer turned "how" into "show".

### App history (`core/app_history.py`, 2026-12-25)

Source: the systemd user journal, read on demand (about 0.2 s, cached 5 s). No copy is kept.

- **Units.** `app-gnome-<id>-N.scope` (GNOME Shell launch, names the launcher), `app-flatpak-<id>-N.scope` (the Flatpak itself), `app-<id>-N.scope`, `dbus-:1.x-<id>@N.service` (Files, Terminal). Only ids with a visible `.desktop` entry count. Units of one app that overlap or sit within 60 s merge into one session.
- **Ends.** "Stopped" or "Consumed ..." ends a unit. Small helpers leave no end record: in the current boot they are checked against `systemctl --user list-units`, in a cleanly closed boot they count as zero length. After a crash or power loss the app ends at the boot's last log line.
- **NOVA's own launches** now run in `app-nova-<id>-N.scope` (`desktop_entries._in_own_unit`), so they are logged and do not die with NOVA.
- **Time phrases.** A day starts at 5 AM, so 2 AM still belongs to the evening before. "Last night" is 6 PM to 5 AM. "Before the restart" means the apps still open when the previous boot ended.
- **Routing.** Single requests are matched locally with no brain call. In compound requests the brain returns UNKNOWN or the raw phrase for this part; `rescue_intent` re-reads the user's own words.

### Habits, health and the safety gate (2026-12-25)

- `core/habits.py` groups launches at most 20 minutes apart, then looks for app sets that recur within ±90 minutes on at least 4 of the last 7 days. Answers are kept in `data/habits.json` (gitignored). An existing protocol is never overwritten.
- `core/health.py` reads `/sys` and psutil. `Watcher` checks every 10 s and notifies once per half hour per problem (disk: once a day).
- `core/safety.py` runs in `_dispatch`, so protocols, habits and plans pass it too. It closed three gaps: create, write and move could overwrite silently; WRITE_FILE skipped path validation; delete was permanent (now `gio trash`). **Not tested for real yet:** `gio trash`, especially on the NTFS drive, and the desktop notification.

### GPU overheating (2026-12-23)

The laptop powered off at 23:20 with `amdgpu 0000:03:00.0: GPU over temperature range (SW CTF)`: the RX 6500M reached its critical temperature while the routing test ran ~100 brain calls back to back, and the driver shut the system down. NOVA never ran a shutdown command. Measured afterwards: under a brain burst the junction goes from ~70 °C to 100-101 °C (critical 100, emergency 105) within seconds; idle VRAM sits at ~74 °C. The same test on the Vega iGPU (`NOVA_BRAIN_DEVICE=Vulkan0 NOVA_BRAIN_MEM=6G`) peaked at ~81 °C on every sensor, at roughly 2-3× slower answers.

`core/thermal.py` now holds each brain request while any GPU sensor is within 15 °C of its limit (up to 90 s, then NOVA says the card is too hot). This prevents sustained overheating but cannot stop the spike inside a single request; that needs a lower power cap on the card (root) or the brain on the Vega. Undecided.

### Test results (2026-12-23)

| Test | Result |
|---|---|
| Unit tests (`pytest linux`) | 72/72 |
| Routing, 71 spoken commands across every feature incl. 16 typo'd ones, real Qwen, nothing executed (`bench/capabilities.py`) | 71/71 (first run 45/55 before fixes) |
| Routing after the casual-speech and edge-case work: 102 cases incl. 23 casual/edge and 9 multi-turn, brain on the Vega (2026-12-24) | 102/102 (100/102 in the full run; the 2 misses were fixed and rechecked singly) |
| Unit tests, 2026-12-25 (app history, habits, health, safety added) | 129/129 |
| Routing incl. 8 app-history cases, brain on the Vega (2026-12-25) | 109/110. The miss was a 60 s timeout on the first, cold brain call. Run before the health, habit and safety code was added. |
| Live actions (`bench/live_system.py`): files, safety refusals, volume, clipboard, app lookup, web, news, NOVA end to end, vision | 34/36. The 2 failures (window list, screenshot) need the log out and in. |

Timings with a free GPU: create a folder 2-19 s (first command warms the cache), question 5.5 s, news briefing 4.5 s, reading a screenshot 13 s; regex-matched commands are instant.

Routing bugs fixed during testing (most likely exist on Windows too): "move X to Y" was stored as a memory note, "delete the folder X" went to the memory forget handler, underscores were turned into spaces, "switch to research mode" started research, "save site.com as name" was saved as a note, "open resume.pdf" had no file search, and WRITE_FILE / SET_MODE / END_SESSION were missing from the intent prompt. Mode switching now works without the HUD.

### Known issues

- **Games slow the brain down.** A game renders on the same RX 6500, so the brain drops from ~480 to ~64 tokens/s (Roblox measured) and calls can time out. Ordinary apps (browser, VS Code, Discord) do not affect it. Regex commands still work instantly. Proposed fix, not built: a game mode that moves the brain to the Vega iGPU while a game uses the RX 6500. NOVA now says "my brain is running too slowly" instead of "not running" when it times out.
- If the brain starts while a game holds VRAM, part of the model stays in system RAM until the brain is restarted.
- The free Gemini fallback returns an HTTP error; the configured model name (`gemini-3.5-flash`) is probably wrong.
- Answers to small talk sometimes mention the user's projects (the 4B model leans on the memory block).
- Windows-era entries in the context graph still mention `C:\` paths.
- **RX 6500M overheats under sustained brain load** (see above). Power cap or Vega brain: undecided.
- NOVA has no record of which apps you used when ("the app that was open last night"). GNOME's user journal has every app's start and stop times and could provide it.

## Next

Done: whisper.cpp Vulkan build and timings, computer-use-linux setup (log out and in still pending), own tools (volume, files, `.desktop` launcher), Windows brain port, browser-use hand-off logic.

1. Log out and in; verify window list, screenshots, minimise-all, live screen reading.
2. Floating pill (PyQt under XWayland, Shell extension as fallback).
3. Game mode (brain on the Vega while a game uses the RX 6500), if wanted.
4. Voice pipeline: whisper server, Silero VAD, openWakeWord "nova" model, Piper TTS, barge-in with PipeWire echo-cancel.
5. STT benchmark on the user's recordings (turbo vs large-v3).
6. Route commander actions through the `nova_linux` risk engine and agent loop; run browser-use for real.
7. Media control (playerctl/MPRIS is not installed yet).
