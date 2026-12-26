"""
Loose sentences: "nah chill can go too", "bring that back", "not that one, the other".

Memory keeps facts about the conversation (kept in RAM only, gone when NOVA quits):
what was listed, what was done and how to undo it. The brain gets one small job: turn
the loose sentence into complete commands with those facts. Code then checks that every
name in them is real, and NOVA asks when something does not fit. The complete commands
go through the normal rules and safety questions like any other.
"""

import json
import logging
import re
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Callable, Optional

from core import protocol_manager, workspace_manager
from core.llm_manager import _FALSE_CLAIM

logger = logging.getLogger(__name__)

POINT_BACK_S = 10 * 60      # "that one" can mean something this old, not older
TURNS = 6

_POINTS = re.compile(
    r"\b(?:it|its|that|that's|this|those|these|them|they|there|ones?|others?|both|same|again|once\s+more|instead|another|back|undo|revert|"
    r"first|second|third|fourth|last|everything|previous|before|either|neither|too|also|as\s+well|"
    r"oops|mistake|wrong|meant|actually|nah|nope|wait|hang\s+on|hold\s+on|still|never\s*mind)\b", re.I)
_QUESTION = re.compile(r"^(?:what|who|why|how|when|where|which|is|are|do|does|did|can|could|would|will|should)\b", re.I)
_ORDER = re.compile(r"^(?:open|close|launch|start|run|load|delete|remove|search|google|play|set|show|list|find|create|make|move|"
                    r"rename|save|add|take|lock|mute|unmute|minimi[sz]e|copy|read|write|turn|remember|forget|tell|research)\b", re.I)
_ROUTINE = re.compile(r"\b(delete|remove|restore|load|run|show|open)\s+(?:the\s+)?(.+?)\s+(workspace|protocol)\b", re.I)
# Words a complete command may use without anyone having said them
_PLAIN = set("""a an the my and to of in on for from with at by is are was what who when where which how do does did it
open close launch start run load delete remove restore show list set volume percent search google youtube play mute unmute
workspace workspaces protocol protocols app apps file folder website web screen computer browser up down lock create make move rename save
minimize everything take screenshot copy read find tell me about louder quieter turn off sound music video images many""".split())

SYSTEM = """You complete loose sentences for NOVA, a voice assistant on a Linux laptop.
The user speaks casually and points back at things. Using the FACTS, say what they mean as complete commands that make sense without the conversation.

Command forms:
  open <app>   close <app>   set volume to <number>
  load the <name> workspace   show the <name> workspace   delete the <name> workspace   restore the <name> workspace
  run the <name> protocol     show the <name> protocol     delete the <name> protocol     restore the <name> protocol
  open the <name> folder   open the <name> folder in vs code
  search for <words>   search youtube for <words>   or any other short complete sentence

"kind" is one of:
- "command": they want something done. One entry in "commands" per thing.
- "question": a question about the world or about NOVA itself. "commands" holds the one complete question.
- "about_us": a question the FACTS answer (what was done, what is saved, what is in it), or a remark such as thanks. "commands" is empty, "reply" is the short, true answer for the user, addressed as Sir.
- "unclear": two or more different things fit equally well, or nothing in the FACTS fits. "reply" is one short question that names the choices.

Rules:
- "meaning": first one short sentence: what does the user want, and which thing in the FACTS do they point at?
- Saying a saved workspace or protocol is no longer wanted = delete it.
- Regret or wanting something back = the undo command of the last matching action, exactly as written in the FACTS.
- A correction that names another thing = the last action with that thing, nothing added.
- "same", "too" with a new thing = only that action on the new thing. What is already done is not repeated.
- "again" alone = the "again" command of the last action, exactly as written in the FACTS.
- Count "first", "second", "last" in the order of the last list shown, or of the actions when no list fits.
- "that one" and "the other one" mean what the FACTS say they mean.
- Do only what they ask for. Never add a step. Use names exactly as they appear in the FACTS or in the sentence."""

EXAMPLES = """Examples (other names than now):
Last list: workspaces: 1 movies, 2 study, 3 travel. Sentence: "nah travel can go, and that movies thing" -> command ["delete the travel workspace","delete the movies workspace"]
Done: closed firefox (undo: open firefox). Sentence: "why did you do that, reopen" -> command ["open firefox"]
Done: volume 40% to 90% (undo: set volume to 40). Sentence: "too loud" -> command ["set volume to 60"]
Done: opened gimp; opened blender. Sentence: "close the one for 3d" -> command ["close blender"]
Last list: protocols: 1 night, 2 sport, 3 party. Sentence: "remove that one" -> unclear, reply "Which one, Sir: night, sport or party?"
Conversation: user asked "how tall is everest". Sentence: "and k2" -> question ["how tall is k2"]
Done: deleted the study workspace. Sentence: "so it's deleted?" -> about_us, reply "Yes, Sir. The study workspace is deleted."
Saved: movies (vlc, youtube). Sentence: "and what does movies start" -> about_us, reply "VLC and YouTube, Sir." """

SCHEMA = {"type": "object", "additionalProperties": False, "required": ["meaning", "kind", "commands", "reply"], "properties": {
    "meaning": {"type": "string", "maxLength": 240},
    "kind": {"enum": ["command", "question", "about_us", "unclear"]},
    "commands": {"type": "array", "maxItems": 8, "items": {"type": "string", "maxLength": 200}},
    "reply": {"type": "string", "maxLength": 240}}}


@dataclass
class Done:
    """One thing NOVA did."""

    text: str
    undo: str = ""
    again: str = ""
    name: str = ""
    at: float = field(default_factory=time.monotonic)


@dataclass
class Meaning:
    """What a loose sentence stands for. kind: command | question | about_us | unclear"""

    kind: str
    commands: list[str] = field(default_factory=list)
    reply: str = ""


def _stores() -> dict[str, dict]:
    return {"workspace": workspace_manager._load(), "protocol": protocol_manager._load()}


def _contents(kind: str, value) -> str:
    """What a workspace or protocol holds, in a few words."""
    if kind == "workspace":
        return ", ".join(x for part in value.values() if isinstance(part, list) for x in part)
    return ", ".join(" ".join([s.get("action", "").lower().replace("_", " "), *map(str, (s.get("parameters") or {}).values())]).strip()
                     for s in value)


class Memory:
    """Facts about this conversation. Nothing is written to disk."""

    def __init__(self):
        self.turns: deque = deque(maxlen=TURNS)     # (said, answered, time)
        self.done: deque = deque(maxlen=12)
        self.shown: tuple[str, list[str], float] = ("", [], 0.0)
        self.removed: dict[tuple[str, str], object] = {}

    # ── Writing ─────────────────────────────────────────────────────────────
    def watch(self, action: str, params: dict, run: Callable[[], object]):
        """Run one action and remember what it changed."""
        before = _stores()
        result = run()
        after = _stores()
        ok = getattr(result, "success", False)
        for kind in before:
            for name in before[kind].keys() - after[kind].keys():
                self.removed[(kind, name)] = before[kind][name]
                self.done.append(Done(f"deleted the {name} {kind}", f"restore the {name} {kind}"))
            for name in after[kind].keys() - before[kind].keys():
                self.done.append(Done(f"saved the {name} {kind}", f"delete the {name} {kind}"))
        if ok:
            self._note(action, params, str(getattr(result, "message", "")))
        return result

    def _note(self, action: str, params: dict, message: str) -> None:
        name = str(params.get("app") or params.get("name") or params.get("path") or params.get("query") or "").strip()
        if action in ("OPEN_APP", "OPEN_URL_SHORTCUT") and name:
            self.done.append(Done(f"opened {name}", f"close {name}", name=name))
        elif action == "CLOSE_APP" and name:
            self.done.append(Done(f"closed {name}", f"open {name}", name=name))
        elif action == "SET_VOLUME":
            m = re.search(r"(\d+)% → (\d+)%", message)
            if m:
                old, new = int(m[1]), int(m[2])
                self.done.append(Done(f"changed the volume from {old}% to {new}%", f"set volume to {old}",
                                      f"set volume to {max(0, min(100, 2 * new - old))}"))
        elif action == "WORKSPACE_LOAD":
            self.done.append(Done(f"loaded the {name} workspace"))
        elif action == "EXECUTE_PROTOCOL":
            self.done.append(Done(f"ran the {name} protocol"))
        elif action in ("SEARCH_GOOGLE", "OPEN_YOUTUBE") and name:
            self.done.append(Done(f"searched {'youtube' if action == 'OPEN_YOUTUBE' else 'the web'} for {name}"))
        elif action in ("OPEN_FOLDER", "OPEN_IN_VSCODE") and name:
            self.done.append(Done(f"opened the {name} folder" + (" in vs code" if action == "OPEN_IN_VSCODE" else "")))
        elif action in ("DELETE", "MOVE_FILE", "CREATE_FILE", "WRITE_FILE", "CREATE_FOLDER", "OPEN_FILE"):
            self.done.append(Done(message[:120]))
        if action == "LIST_PROTOCOLS" or (action in ("WORKSPACE_OP", "MEMORY_OP") and str(params.get("op", "")).startswith(("list", "show all"))):
            kind = "protocol" if action != "WORKSPACE_OP" and params.get("store", "protocols") == "protocols" else \
                "workspace" if action == "WORKSPACE_OP" else ""
            if kind:
                self.shown = (kind, sorted(_stores()[kind]), time.monotonic())

    def turn(self, said: str, answered: str) -> None:
        """One exchange is over."""
        self.turns.append((said, answered, time.monotonic()))

    # ── Reading ─────────────────────────────────────────────────────────────
    def recent(self) -> list[Done]:
        """Actions that words like "that" can still mean."""
        return [d for d in self.done if time.monotonic() - d.at < POINT_BACK_S]

    def listed(self) -> tuple[str, list[str]]:
        """The last list shown, without what has been deleted since."""
        kind, names, at = self.shown
        if not kind or time.monotonic() - at > POINT_BACK_S:
            return "", []
        return kind, [n for n in names if n in _stores()[kind]]

    def pointers(self) -> tuple[str, str]:
        """What "that one" and "the other one" mean when nothing else is said; "" = several fit."""
        kind, names = self.listed()
        used = list(dict.fromkeys(d.name for d in reversed(self.recent()) if d.name))
        newest = max((d.at for d in self.recent() if d.name), default=0.0)
        if names and self.shown[2] > newest:
            return (names[0] if len(names) == 1 else ""), ""
        return (used[0] if used else ""), (used[1] if len(used) == 2 else "")

    def facts(self) -> str:
        """Everything the brain needs, as short lines."""
        lines = []
        for kind, store in _stores().items():
            items = "; ".join(f"{n} ({_contents(kind, v)[:70]})" for n, v in sorted(store.items()))
            lines.append(f"Saved {kind}s now ({len(store)}): {items or 'none'}")
        kind, names = self.listed()
        if names:
            lines.append(f"Last list shown: {kind}s: " + ", ".join(f"{i} {n}" for i, n in enumerate(names, 1)))
        done = self.recent()
        lines.append("Done by NOVA, oldest first: " + ("; ".join(
            f"{i}. {d.text}" + (f" (undo: {d.undo})" if d.undo else "") + (f" (again: {d.again})" if d.again else "")
            for i, d in enumerate(done, 1)) or "nothing yet"))
        that, other = self.pointers()
        lines.append(f'"that one" = {that or "unclear"}; "the other one" = {other or "unclear"}')
        if self.turns:
            lines.append("Conversation, oldest first:")
            for said, answered, _ in self.turns:
                lines.append(f'  User: "{said}"  NOVA: "{" ".join(answered.split())[:220]}"')
        return "\n".join(lines)

    def restore(self, kind: str, name: str) -> bool:
        """Put a workspace or protocol deleted in this session back."""
        value = self.removed.pop((kind, name), None)
        if value is None:
            return False
        if kind == "protocol":
            return protocol_manager.save(name, value)
        data = workspace_manager._load()
        data[name] = value
        workspace_manager._save(data)
        return True

    def names(self) -> set[str]:
        """Saved names and things just used."""
        return {n for s in _stores().values() for n in s} | {n for _, n in self.removed} | \
            {re.sub(r"^(?:opened|closed)\s+", "", d.text).lower() for d in self.recent() if re.match(r"(?:opened|closed)\s", d.text)}


def is_loose(said: str, memory: Memory, clear: bool) -> bool:
    """Does this sentence lean on the conversation? clear = the exact rules already understand it."""
    t = said.strip().rstrip("?.!")
    if not memory.turns or time.monotonic() - memory.turns[-1][2] > POINT_BACK_S:
        return False
    if _POINTS.search(t):
        return True
    if clear:
        return False
    if any(re.search(rf"\b{re.escape(n)}\b", t, re.I) for n in memory.names()):
        return True
    return len(t.split()) <= 6 and not _QUESTION.match(t) and not _ORDER.match(t)


def understand(said: str, memory: Memory, ask_brain: Callable[[str, str, dict], Optional[str]],
               known: Callable[[str], bool], wrong: str = "") -> Optional[Meaning]:
    """Complete commands for a loose sentence, checked against what exists. None = no brain.
    wrong: a first answer that failed the check; the brain gets one more try."""
    user = f'FACTS:\n{memory.facts()}\n\nSentence: "{said}"'
    if wrong:
        user += f'\nNot possible, that does not exist or is not what they said: {wrong}. Answer again.'
    for _ in range(2):
        raw = ask_brain(f"{SYSTEM}\n\n{EXAMPLES}", user, SCHEMA)     # the fixed part stays cached
        if raw is None:
            return None
        try:
            d = json.loads(raw)
            break
        except ValueError:
            logger.warning("⚠️  understanding: unusable reply")
    else:
        return None
    logger.debug(f"meaning: {d}")
    m = Meaning(d["kind"], [c.strip().rstrip(".") for c in d["commands"] if c.strip()], d["reply"].strip())
    if m.kind in ("command", "question") and not m.commands:
        m.kind = "unclear"
    if m.kind == "question" and any(_strange(c, said, memory) for c in m.commands):
        return None     # it answered another question than the one asked; the normal way sees the conversation too
    if m.kind == "command":
        m.commands = [_right_undo(c, memory) for c in m.commands]
        m.commands = _not_kept(_only_new(m.commands, said, memory), said)
        m.commands = _meant_deletes(m.commands, said)
        if not m.commands:
            return Meaning("unclear", reply=_which(memory))
        problem = next((p for c in m.commands if (p := check(c, said, memory, known))), "")
        if problem and not wrong:
            again = understand(said, memory, ask_brain, known, "; ".join(m.commands))
            if again:
                return again
        if problem:
            return Meaning("unclear", reply=problem)
        m.commands = list(dict.fromkeys(m.commands))
    if m.kind == "unclear" and "?" not in m.reply:
        m.reply = _which(memory)
    if m.kind == "about_us" and (not m.reply or (not memory.recent() and _FALSE_CLAIM.search(m.reply))):
        m.reply = "I haven't done anything yet, Sir."
    return m


def _right_undo(command: str, memory: Memory) -> str:
    """"restore/delete the opera workspace" when opera is an app that was just closed/opened: that action's undo."""
    m = _ROUTINE.search(command)
    if not m or m[1].lower() not in ("restore", "delete", "remove"):
        return command
    if (m[3].lower(), m[2].lower()) in memory.removed or m[2].lower() in _stores()[m[3].lower()]:
        return command
    return next((d.undo for d in reversed(memory.recent()) if d.undo and d.name.lower() == m[2].lower()), command)


_KEEP = re.compile(r"\b(?:leave|keep|not|except|but)\s+(?:the\s+)?(\w[\w-]*)", re.I)


def _not_kept(commands: list[str], said: str) -> list[str]:
    """Drop closing or deleting what the user told NOVA to leave: "leave discord, the other can close"."""
    keep = {w.lower() for w in _KEEP.findall(said)}
    left = [c for c in commands if not (re.match(r"(?:close|delete|remove)\b", c, re.I) and keep & set(c.lower().split()[1:]))]
    return left or commands


def _meant_deletes(commands: list[str], said: str) -> list[str]:
    """Deleting is never an extra: a name the user did not say counts only alone, or with "both", "all", "them"."""
    def guessed(command: str) -> bool:
        m = re.match(r"(?:delete|remove)\s+(?:the\s+)?(.+?)(?:\s+(?:workspace|protocol))?$", command, re.I)
        return bool(m) and not re.search(rf"\b{re.escape(m[1])}\b", said, re.I)
    if len(commands) == 1 or re.search(r"\b(?:all|both|every\w*|them|those|these|two|three|four|five|others|rest)\b", said, re.I):
        return commands
    return [c for c in commands if not guessed(c)]


def names_a_saved_thing(said: str, memory: Memory) -> bool:
    """"research has to go": the sentence is about the saved thing, not an order that starts with the same word."""
    names = "|".join(re.escape(n) for s in _stores().values() for n in s)
    return bool(memory.turns and names and re.match(
        rf"^(?:(?:yeah|yes|ok|okay|so|and|well|nah|no|the|my)[\s,]+)*(?:{names})\s+(?:has|have|can|could|is|isn't|was|should|must|needs|goes)\b",
        said.strip(), re.I))


def report(said: str, memory: Memory) -> str:
    """"what did you just do" from the record, never from the brain's imagination. "" = not that question."""
    if not re.match(r"^(?:so\s+|and\s+)?what(?:\s+(?:did|have)|'ve|'d)\s+you\s+(?:just\s+)?(?:do|done|change[d]?)"
                    r"(?:\s+(?:so\s+far|just\s+now|now|there|exactly))*[\s?.!]*$", said.strip(), re.I):
        return ""
    done = [d.text for d in memory.recent()]
    if not done:
        return "I haven't done anything in the last ten minutes, Sir."
    done = done if re.search(r"so\s+far|have", said, re.I) else done[-1:]
    return f"I {', then '.join(done)}, Sir."


def _only_new(commands: list[str], said: str, memory: Memory) -> list[str]:
    """Drop what NOVA already did and the user did not mention: "same with vs code" opens only that."""
    if len(commands) < 2 or re.search(r"\bagain\b", said, re.I):
        return commands
    did = {f"{'open' if d.text.startswith('opened') else 'close'} {d.name}".lower() for d in memory.recent() if d.name}
    left = [c for c in commands if c.lower() not in did or c.split(" ", 1)[1].lower() in said.lower()]
    return left or commands


def _which(memory: Memory) -> str:
    """A question that names the choices, when the brain gave none."""
    kind, names = memory.listed()
    if names:
        return f"Which {kind} do you mean, Sir: {', '.join(names[:-1])} or {names[-1]}?" if len(names) > 1 else f"Do you mean {names[0]}, Sir?"
    return "What do you mean exactly, Sir?"


def check(command: str, said: str, memory: Memory, known: Callable[[str], bool]) -> str:
    """"" when every name in the command is real, else a question for the user."""
    if re.search(r"\b(?:the\s+)?other\s+one\b", said, re.I) and not memory.pointers()[1]:
        return _which(memory)       # several are left, so any choice would be a guess
    thing = _ROUTINE.search(command)
    if thing and thing[1].lower() != "restore" and not memory.pointers()[0] and re.fullmatch(
            r"(?:\w+\s+){1,3}(?:that|this)(?:\s+(?:one|thing))?", re.sub(r"[^\w\s]", "", said.strip().lower())):
        last = " ".join(memory.turns[-1][:2]) if memory.turns else ""
        if len([n for n in _stores()[thing[3].lower()] if re.search(rf"\b{re.escape(n)}\b", last, re.I)]) != 1:
            return _which(memory)   # "scrap that thing" after a list of five
    m = _ROUTINE.search(command)
    if m:
        verb, name, kind = m[1].lower(), m[2].lower(), m[3].lower()
        exists = (kind, name) in memory.removed if verb == "restore" else name in _stores()[kind]
        if exists:
            return ""
        other = "protocol" if kind == "workspace" else "workspace"
        if verb != "restore" and name in _stores()[other]:
            return f"There is no {name} {kind}, Sir. Do you mean the {name} {other}?"
        return _which(memory) if not re.search(rf"\b{re.escape(name)}\b", said, re.I) else f"I don't know a {kind} called {name}, Sir. Which one do you mean?"
    app = re.match(r"(?:open|close|launch)\s+(.+)$", command, re.I)
    if app and known(app[1]):
        return ""
    return _which(memory) if _strange(command, said, memory) else ""


def _strange(command: str, said: str, memory: Memory) -> list[str]:
    """Words nobody said and no fact holds: the brain made them up or took them from an example."""
    ground = f"{said} {memory.facts()}".lower()
    return [w for w in re.findall(r"[a-z][\w.'-]+", command.lower()) if w not in _PLAIN and w not in ground]


def simple_pointer(said: str, memory: Memory) -> str:
    """"close it" right after "open opera" -> "close opera", without the brain. "" = not that simple."""
    m = re.match(r"^(?:(?:actually|ok|okay|now|and|please|then)[\s,]+)*(open|close|shut|quit)\s+(?:it|that)(?:\s+(?:down|up))?"
                 r"(\s+again)?(?:\s+please)?[.!]*$", said.strip(), re.I)
    last = memory.recent()[-1:] if m else []
    if not last or not last[0].name or memory.shown[2] > last[0].at:
        return ""
    return f"{'open' if m[1].lower() == 'open' else 'close'} {last[0].name}"


def two_meanings(said: str, topic: str) -> str:
    """"delete dev" when a protocol and a workspace have that name and nothing says which."""
    m = re.match(r"^(?:delete|remove|get\s+rid\s+of)\s+(?:the\s+|my\s+)?([\w' -]+?)[.!]*$", said.strip(), re.I)
    if not m or topic in ("workspace", "protocol"):
        return ""
    name = m[1].lower()
    return f"The {name} protocol or the {name} workspace, Sir?" if all(name in s for s in _stores().values()) else ""
