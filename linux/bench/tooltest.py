"""Ask a llama-server model to pick NOVA tools for real commands; score and time it."""
import json, sys, time, urllib.request

URL = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8090/v1/chat/completions"
THINK = "--think" in sys.argv

def tool(name, desc, **params):
    return {"type": "function", "function": {"name": name, "description": desc, "parameters": {
        "type": "object", "properties": {k: {"type": t} for k, t in params.items()}, "required": list(params)}}}

TOOLS = [
    tool("open_app", "Open a desktop application by name", app="string"),
    tool("close_app", "Close a running application", app="string"),
    tool("open_folder", "Open a folder in the file manager. Use ~/ paths.", path="string"),
    tool("create_folder", "Create a folder. Use ~/ paths.", path="string"),
    tool("create_file", "Create an empty file. Use ~/ paths.", path="string"),
    tool("delete", "Delete a file or folder. Use ~/ paths.", path="string"),
    tool("move_file", "Move a file. Use ~/ paths.", src="string", dst="string"),
    tool("web_search", "Search the web for live or current information and bring back the answer", query="string"),
    tool("browser_task", "Do an interactive task on a website (book, buy, fill forms, log in, post)", goal="string"),
    tool("volume_set", "Set system volume 0-100", level="integer"),
    tool("media", "Control media playback", command="string"),
    tool("read_screen", "Read and describe what is on the screen"),
    tool("lock_screen", "Lock the computer"),
    tool("answer", "Answer from general knowledge or chat; no action needed", text="string"),
]
SYSTEM = ("You are NOVA, a voice desktop assistant on Fedora Linux. Pick the right tool(s) for the user's "
          "command. Commands come from speech recognition and may have small mistakes. For multi-step goals "
          "you are given the steps already done: return ONLY the next step, or no tool call if the goal is complete.")

# (prompt, history, expected list of (tool, param substring or None)); [] means: no tool call expected
CASES = [
    ("open firefox", None, [("open_app", "firefox")]),
    ("open fire fox", None, [("open_app", "fire")]),
    ("can you pull up the nova folder in my projects", None, [("open_folder", "nova")]),
    ("set the volume to forty", None, [("volume_set", "40")]),
    ("skip this song", None, [("media", "next")]),
    ("what's the price of the RTX 5060 in India right now", None, [("web_search", "5060")]),
    ("book me a table for two at a restaurant nearby tonight", None, [("browser_task", "table")]),
    ("make a folder called receipts in documents", None, [("create_folder", "receipts")]),
    ("delete the old screenshots folder on my desktop", None, [("delete", "screenshots")]),
    ("close spotify", None, [("close_app", "spotify")]),
    ("what's on my screen", None, [("read_screen", None)]),
    ("who wrote the origin of species", None, [("answer", None)]),
    ("lock my computer", None, [("lock_screen", None)]),
    ("move report.pdf from downloads to documents", None, [("move_file", "report")]),
    ("im done gaming for today, open vs code and the nova folder", None, [("open_app", "code"), ("open_folder", "nova")]),
    ("whats the weather in pune today", None, [("web_search", "pune")]),
    ("thanks nova that's all", None, [("answer", None)]),
    ("create a folder test in documents and put notes.txt in it",
     ["create_folder ~/Documents/test -> ok"], [("create_file", "notes")]),
    ("create a folder test in documents and put notes.txt in it",
     ["create_folder ~/Documents/test -> ok", "create_file ~/Documents/test/notes.txt -> ok"], []),
    ("open the downloads folder, then search for fedora 44 release notes",
     ["open_folder ~/Downloads -> ok"], [("web_search", "fedora")]),
]

def ask(prompt, history):
    msgs = [{"role": "system", "content": SYSTEM}]
    user = prompt if not history else f"Goal: {prompt}\nSteps done so far:\n" + "\n".join(history) + "\nWhat is the next step?"
    msgs.append({"role": "user", "content": user})
    body = {"messages": msgs, "tools": TOOLS, "temperature": 0.1, "max_tokens": 1024 if THINK else 256,
            "chat_template_kwargs": {"enable_thinking": THINK}}
    req = urllib.request.Request(URL, json.dumps(body).encode(), {"Content-Type": "application/json"})
    t = time.time()
    r = json.load(urllib.request.urlopen(req, timeout=300))
    dt = time.time() - t
    m = r["choices"][0]["message"]
    calls = [(c["function"]["name"], c["function"]["arguments"]) for c in m.get("tool_calls") or []]
    return calls, dt, r.get("timings", {})

def ok(calls, expected):
    if not expected:
        return not calls
    names = [c[0] for c in calls]
    for name, sub in expected:
        if name not in names:
            return False
        args = next(a for n, a in calls if n == name)
        if sub and sub.lower() not in str(args).lower():
            return False
    return True

score, times = 0, []
for prompt, hist, exp in CASES:
    calls, dt, tm = ask(prompt, hist)
    good = ok(calls, exp)
    score += good; times.append(dt)
    print(f"{'PASS' if good else 'FAIL'} {dt:5.2f}s  {prompt[:55]:55} -> {calls}")
times.sort()
print(f"\nscore {score}/{len(CASES)}  median {times[len(times)//2]:.2f}s  worst {times[-1]:.2f}s")
