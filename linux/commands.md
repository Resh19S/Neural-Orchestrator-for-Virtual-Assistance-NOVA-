# NOVA commands (Linux)

Run everything from the project folder:

```
cd /mnt/windows/projects/NOVA/.claude/worktrees/nova-linux
```

## Every day

**1. Start the brain** (first terminal tab, leave it open)

```
NOVA_BRAIN_DEVICE=Vulkan0 NOVA_BRAIN_MEM=6G linux/bin/nova-brain
```

- Ready when it says the server is listening.
- Keep `NOVA_BRAIN_DEVICE=Vulkan0`: it runs on the Vega. Without it the brain uses the RX 6500, which can overheat and switch the laptop off.
- Uses about 5.5 GB of RAM. The first question can time out after a minute; ask again.

**2. Start NOVA** (second tab)

```
python3 linux/main.py
```

Without the brain, simple commands still work (open, close, volume, protocols, app history).

**3. Stop**

| What | How |
|---|---|
| NOVA | type `quit`, or Ctrl+C on an empty line |
| Brain | Ctrl+C in its tab, or `pkill llama-server` |

Stop the brain before playing a game.

## Is the brain running?

```
curl http://127.0.0.1:8090/health
```

`{"status":"ok"}` means yes. NOVA also shows it at the top right.

## Other ways to start NOVA

| Command | What it does |
|---|---|
| `python3 linux/main.py "open discord"` | runs one command and exits |
| `NOVA_HUD=0 python3 linux/main.py` | simple prompt instead of the orb |
| `NOVA_MOTION=0 python3 linux/main.py` | simple prompt, no animation |

The orb needs a window of at least 80 x 24. From 104 columns wide, the sides also show graphs, disks, open apps, workspaces and protocols.

## Keys inside NOVA

| Key | Does |
|---|---|
| Up / Down | earlier commands of this session |
| PgUp / PgDn | scroll the conversation |
| Ctrl+C | say no, stop waiting for an answer, clear the line, or quit |
| Esc | say no to a question |
| Ctrl+U / Ctrl+W | delete to the start of the line / delete a word |

## Things to say

| Say | NOVA does |
|---|---|
| `open discord and vscode`, `close opera` | apps |
| `make it louder`, `set volume to 40` | volume |
| `what was open last night at 11pm` | app history |
| `how's my laptop doing` | battery, heat, memory, disk |
| `list my protocols`, `run work` | protocols |
| `add a protocol to open discord and sober called gaming` | new protocol |
| `list my workspaces`, `load dev`, `delete chill workspace` | workspaces |
| `also chill` | repeats the last action on something else |
| `nah chill can go too` | loose sentences work after a list or an action; NOVA asks when several things fit |
| `wait, bring that back` | undoes the last action, also a deleted workspace or protocol, until you quit NOVA |
| `restore the chill workspace` | the same, by name |
| `what did you just do` | tells you what it really did |
| `never mind` | cancels a question |

## Get and send code

```
git push origin nova-linux-browser:claude/nova-linux-advanced-1766200000    # send
git pull origin claude/nova-linux-advanced-1766200000                       # get cloud work
```

## Tests

```
sudo dnf install python3-pytest       # once
(cd linux && python3 -m pytest -q)    # a few seconds, no brain needed
python3 linux/bench/capabilities.py   # 110 commands, needs the brain, opens nothing
```

Tests use a copy of NOVA's data, never the real one.

## When something is wrong

- **Log:** `linux/data/logs/nova.log` holds what NOVA did. What you type is not saved as such, but names and searches from commands can appear in it.
- **NOVA's saved data:** `linux/data/` (protocols, workspaces, habits, memories).
- **After a code change:** quit NOVA and start it again.
