# NOVA for Linux: design (branch `claude/nova-linux-advanced-1766200000`)

Fresh package `nova_linux/`. The Windows code in `core/`, `system_control/`, `hud/` is untouched and is reference only.

Target machine: Fedora, GNOME on Wayland, AMD RX 6500 (4 GB, Vulkan/RADV, no ROCm), `/` and `/home` are separate btrfs subvolumes (`root`, `home`) on one NVMe partition.

## Who provides what

| Layer | Used as-is | NOVA's own |
|---|---|---|
| Wake word | openWakeWord (needs a custom "nova" model trained) | capture ring buffer, wake-to-listen state machine |
| End of speech | Silero VAD | padding/trim rules, max length |
| STT | whisper.cpp + Vulkan | server wrapper, vocabulary prompt, post-correction, WER benchmark |
| Desktop | computer-use-linux (AT-SPI MCP) | agent loop, risk engine, close-guard, step limit |
| Own tools | none | volume, media (MPRIS), files, apps from `.desktop` entries |
| Browser | Playwright MCP, browser-use | hand-off rules, injection limits |
| Brain | MiniLM embeddings | pattern -> semantic -> LLM router |
| Undo | btrfs | undo journal |
| Voice out | Piper | overlay UI |

## Done in this milestone (pure logic, tested, no desktop needed)

- `router/`: pattern tier + pluggable tier chain (a failing tier is skipped).
- `risk.py`: default-deny; paths resolved through `..` and symlinks; home-only; protected dirs.
- `closeguard.py`: detects save/discard dialogs and unsaved-title markers on an accessibility tree.
- `agent/loop.py`: plan, one step, observe; risk check first; step limit; stops on block, decline, repeated failure or an unsaved-work prompt.
- `undo/journal.py`: command builders for snapshot + per-path reflink restore, and inverse commands.

## Decisions driven by GNOME + Wayland

- **Overlay:** GNOME does not support layer-shell, and a Wayland client cannot place itself or stay on top. Use a small GNOME Shell extension (top-bar indicator + confirmation popup) talking D-Bus to NOVA. The old PyQt pill is not ported.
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

## Speech-to-text

Accuracy for Indian-accented English comes first. Default candidate: large-v3 at Q8_0 (about 1.7 GB), forced `language=en`, beam search, vocabulary prompt. The model is chosen by a benchmark on the user's own recordings (WER and exact-command match), not by public numbers. Not yet measured: latency on the RX 6500.

## Next

1. Spike: build whisper.cpp with `GGML_VULKAN` on Fedora (needs Vulkan headers and glslc) and time the candidates.
2. Spike: evaluate computer-use-linux on GNOME/Wayland (tree quality, actions, input path).
3. STT benchmark harness + recording script.
4. openWakeWord "nova" model, Silero VAD, audio state machine.
5. GNOME Shell extension + D-Bus service.
6. Own tools (wpctl, playerctl/MPRIS, files, `.desktop` launcher).
7. MiniLM tier, LLM tier, planner; Playwright MCP / browser-use hand-off.
