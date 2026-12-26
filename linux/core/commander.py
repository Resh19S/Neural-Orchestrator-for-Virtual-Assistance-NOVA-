"""
Commander
Central command routing hub. Parses user speech into structured actions
and dispatches to the correct system_control module.

Pipeline:
  1. Try local regex patterns (~80% of common commands, no API needed)
  2. Fall back to Gemini LLM for complex/ambiguous commands
  3. Dispatch matched intent to system_control
  4. Handle confirmations for destructive actions (delete, shutdown, restart)
"""

import re
import logging
from dataclasses import dataclass, field
from typing import Optional, Callable

from core.llm_manager import LLMManager
from core.context_manager import ContextManager
from core.behavior_tracker import BehaviorTracker, format_suggestion_prompt
from core import location_memory
from core.input_preprocessor import preprocess
import system_control.apps as apps
import system_control.browser as browser
import system_control.clipboard as clipboard_ctrl
import system_control.file_manager as file_manager
import system_control.windows_control as windows_control
import system_control.news_sources as news_sources
import system_control.web_reader as web_reader
import core.protocol_manager as protocol_manager
from core import followup, understanding
import core.app_memory as app_memory
import core.memory_manager as memory_manager
import core.search_history as search_history
import core.workspace_manager as workspace_manager
import core.quick_urls as quick_urls
from core.paths import DATA

logger = logging.getLogger(__name__)


@dataclass
class CommandResult:
    """Result of processing a voice command."""
    success: bool
    message: str               # Always printed to terminal
    needs_speech: bool = False # True = TTS should speak speech_text
    speech_text: str = ""      # Text to speak aloud (info responses)
    end_session: bool = False  # True = continuous session should end, return to standby


# Confirmation callback type: called with prompt text, returns True if user confirmed
ConfirmCallback = Callable[[str], bool]


class Commander:
    """Routes voice commands to appropriate system_control modules."""

    def __init__(
        self,
        llm: LLMManager,
        context: ContextManager,
        confirm_callback: Optional[ConfirmCallback] = None,
        hud=None,
    ):
        """
        Args:
            llm: LLMManager instance for Gemini fallback.
            context: ContextManager for conversation history.
            confirm_callback: Called for destructive actions. If None, destructive
                              actions are blocked with a message.
            hud: Optional HUDBridge instance for reading forced_mode.
        """
        self.llm = llm
        self.context = context
        self.confirm_callback = confirm_callback
        self._hud = hud
        self._patterns = _build_patterns()
        self._forced_mode = _load_forced_mode()
        self.tracker = BehaviorTracker()
        # Register globally so _save_extracted_context can dispatch structured context actions
        import core.commander as _self_mod
        _self_mod._active_commander = self
        self._pending_suggestions: list[dict] = []  # awaiting yes/no confirmation
        self._pending_path_learn: Optional[tuple[str, str]] = None  # (folder name, action: "explorer"|"vscode")
        self._last_intents: list[dict] = []  # last dispatched intent sequence (for protocol saving)
        self._pending_app_learn: Optional[str] = None  # app name NOVA asked about
        self._last_search_query: str = ""  # last Google/image search query for READ_SCREEN context
        self._last_search_time: float = 0.0  # timestamp of last search (for staleness check)
        self._last_folder_context: str = ""  # last opened/created folder for relative file ops
        # After a proactive search: {"name": str, "found": str, "action": "explorer"|"vscode"}
        self._pending_search_result: Optional[dict] = None
        # Waiting for user to supply a value for a memory edit, e.g. step content
        # {"store": str, "op": str, "target": str, "prompt": str, "extra": dict}
        self._pending_memory_edit: Optional[dict] = None
        self._last_research_path: str = ""  # path of most recently completed research file
        self._pending_overwrite_url: Optional[tuple[str, str]] = None  # (name, new_url) awaiting confirm
        self._pending_app_url_choice: Optional[tuple[str, str]] = None  # (app_name, fallback_url) — yes=open url, no=ask for path
        self._pending_rich_suggestion: Optional[dict] = None  # intent dict awaiting yes/no from rich_parse suggestion
        self._last_web_answer: tuple[str, str] = ("", "")  # (query, spoken answer) from the last web search
        self._pending_habit: Optional[dict] = None  # habit offer awaiting yes/no (core/habits.py)
        self._pending_verb: Optional[str] = None  # "open" said alone — next reply names the object
        self._thread = followup.Thread()  # what "also ..." refers to
        self.memory = understanding.Memory()  # facts of this conversation, in RAM only
        self._completing = False  # running commands that a loose sentence was turned into
        self._understood = ""  # the current command after clean-up
        self._pending_protocol: Optional[dict] = None  # new protocol waiting for its name or its steps
        self._protocol_stack: list[str] = []  # protocols running now (one may run another, never itself)

    def handle(self, command_text: str) -> CommandResult:
        """
        process() plus conversation history: what was said and what NOVA did
        is recorded, so the next turn can refer back to it ("and what about
        france", "open it", "close that too"). Front ends call this.
        """
        self._understood = ""
        result = self.process(command_text)
        self._thread.note(self._understood, f"{result.message} {result.speech_text or ''}")
        self.memory.turn(command_text, result.speech_text or result.message)
        try:
            if result.needs_speech and result.speech_text:
                self.context.add_command(command_text, "ANSWER", result.speech_text)
            else:
                self.context.add_command(command_text, "success" if result.success else "failed",
                                         result.message)
        except Exception as e:
            logger.debug(f"history not recorded: {e}")
        return result

    def process(self, command_text: str) -> CommandResult:
        """
        Main entry point. Always returns a CommandResult — never raises.

        Args:
            command_text: Transcribed speech from Whisper.

        Returns:
            CommandResult with success status, terminal message, and optional TTS.
        """
        if not command_text or not command_text.strip():
            return CommandResult(False, "Empty command", False)

        # Pre-process: strip politeness, resolve pronouns, normalize separators
        text = preprocess(command_text.strip(), self.context)
        text = _LEAD_IN.sub("", text) or text      # "also delete chill" is "delete chill"
        if not (self._pending_protocol or self._pending_verb or self._pending_memory_edit):
            carried = self._thread.carry(re.sub(r"[?]+$", "", command_text), _is_known_name)
            if carried:
                logger.info("↪️  continued the last order")
                text = carried
        self._understood = text

        # ── Nevermind — cancel any pending state immediately ──────────────────
        if re.match(
            r"^(nvm|nevermind|never\s+mind|forget\s+it|cancel(\s+that)?|abort|stop\s+that)[\W]*$",
            text, re.IGNORECASE
        ):
            self._pending_suggestions    = []
            self._pending_path_learn     = None
            self._pending_app_learn      = None
            self._pending_search_result  = None
            self._pending_memory_edit    = None
            self._pending_overwrite_url  = None
            self._pending_app_url_choice = None
            self._pending_rich_suggestion = None
            self._pending_verb = None
            self._pending_habit = None
            self._pending_protocol = None
            return CommandResult(True, "Cancelled", True, "Got it, never mind.")

        # ── Pending URL overwrite confirmation ───────────────────────────────────
        if self._pending_overwrite_url:
            name, new_url = self._pending_overwrite_url
            lower = text.lower().strip()
            confirmed = any(w in lower for w in ["yes", "yeah", "yep", "sure", "do it", "overwrite", "replace"])
            declined  = any(w in lower for w in ["no", "nope", "nah", "skip", "don't", "cancel", "keep"])
            if confirmed:
                self._pending_overwrite_url = None
                quick_urls.save_url(name, new_url)
                msg = f"Updated '{name}' to {new_url}."
                return CommandResult(True, msg, True, msg)
            elif declined:
                self._pending_overwrite_url = None
                msg = f"Kept the existing URL for '{name}'."
                return CommandResult(True, msg, True, msg)
            return CommandResult(True, "Awaiting confirmation", True,
                f"Say 'yes' to overwrite, or 'no' to keep the existing URL for '{name}'.")

        # ── Habit offer: yes/no, or anything else to ignore it ────────────────
        if self._pending_habit:
            offer, self._pending_habit = self._pending_habit, None
            answer = self._answer_habit(offer, text)
            if answer is not None:
                return answer
            if _PURE_GREETING.match(text):      # "hi" is no answer: the offer stays open
                self._pending_habit = offer

        # ── New protocol: the user is giving its name or what it should do ────
        if self._pending_protocol:
            req, self._pending_protocol = self._pending_protocol, None
            answer = self._answer_protocol(req, text)
            if answer is not None:
                return answer

        # ── Pending suggestion: user said yes/no to startup suggestion ────────
        if self._pending_suggestions:
            lower = text.lower().strip()
            confirmed = any(w in lower for w in ["yes", "yeah", "yep", "sure", "do it", "go ahead"])
            declined  = any(w in lower for w in ["no", "nope", "nah", "skip", "don't", "cancel"])
            if confirmed or declined:
                suggestions = self._pending_suggestions
                self._pending_suggestions = []
                if confirmed:
                    results = []
                    for step in suggestions:
                        r = self._dispatch(step, text)
                        results.append(r)
                    apps_run = format_suggestion_prompt(suggestions)
                    return CommandResult(True, f"Ran startup routine: {apps_run}", True, f"Done. {apps_run} ready.")
                else:
                    return CommandResult(True, "Startup suggestion declined", True, "Sure, just let me know what you need.")

        # ── Pending path learning: user is responding with a path ────────────
        if self._pending_path_learn:
            folder_name, learn_action = self._pending_path_learn
            # Check for location hint before clearing state: "it should be in X folder"
            # User gave a parent folder to narrow the search — re-search under that hint.
            # Pattern: captures the folder name between "in/inside/within/under" and
            # optional "folder/directory" or end of trailing noise ("it must be there", etc.)
            _hint_match = re.search(
                r"\b(?:it(?:'s|\s+is)?(?:\s+(?:maybe|probably|likely))?|should\s+be|try|check|look|search(?:\s+this)?)?"
                r"\s*(?:in|inside|under|within|at)\s+(?:the\s+)?([A-Za-z0-9_ \\/:.-]+?)"
                r"\s*(?:folder|directory|drive)?"
                r"(?:\s+(?:it|there|somewhere|maybe|perhaps|must\s+be|might\s+be).*)?\s*[.!?]?\s*$",
                text, re.IGNORECASE,
            )
            if _hint_match and not re.match(r'^(?:[a-zA-Z]:[/\\]|/|~/)', text.strip()):
                hint_name = _hint_match.group(1).strip()
                remembered = location_memory.lookup(hint_name)
                search_root = remembered or None
                if search_root is None:
                    # Try common drive roots matching the hint name
                    from pathlib import Path as _PathH
                    for base in (_PathH("/mnt/windows"), _PathH.home()):
                        candidate = file_manager._match_child(base, hint_name.lower())
                        if candidate:
                            search_root = str(candidate)
                            break
                if search_root:
                    from pathlib import Path as _PathR
                    from system_control.file_manager import _find_in as _fi
                    _raw = _fi(folder_name.lower(), _PathR(search_root))
                    found = _raw
                    if found:
                        import subprocess as _sp2
                        from pathlib import Path as _Path2
                        location_memory.remember(folder_name, str(found))
                        self._pending_path_learn = None
                        if learn_action == "vscode":
                            apps.open_in_vscode(str(found))
                        else:
                            file_manager.open_folder(str(found))
                        return CommandResult(True, f"Found via hint: {found}", True,
                            f"Found it in {hint_name} — {file_manager.get_path_display(str(found))}. I've saved it to memory.")
                self._pending_path_learn = None
                return CommandResult(False, f"Not found under hint: {hint_name}", True,
                    f"I looked in {hint_name} but couldn't find {folder_name}. Can you give me the full path?")

            self._pending_path_learn = None
            parsed = location_memory.parse_user_path(text)
            if parsed:
                path = parsed
                import subprocess
                from pathlib import Path as _Path
                if _Path(path).exists():
                    location_memory.remember(folder_name, path)
                    if learn_action == "vscode":
                        apps.open_in_vscode(path)
                    else:
                        file_manager.open_folder(path)
                    return CommandResult(True, f"Opened + learned: {path}", True, f"Got it. Opened and I'll remember that for next time.")
                else:
                    return CommandResult(False, f"Path not found: {path}", True, f"That path doesn't seem to exist. Try again?")
            else:
                return CommandResult(False, "Couldn't parse path", True, "I didn't quite catch that path. Can you type it like ~/folder/subfolder?")

        # ── Pending app/url choice: user said yes (open URL) or no (give path) ──
        if self._pending_app_url_choice:
            app_name, fallback_url = self._pending_app_url_choice
            self._pending_app_url_choice = None
            lower = text.lower().strip()
            yes = any(w in lower for w in ["yes", "yeah", "yep", "sure", "open", "browser", "url", "website"])
            no  = any(w in lower for w in ["no", "nope", "nah", "path", "local", "exe", "install"])
            if yes:
                browser.open_url(fallback_url)
                app_memory.remember(app_name, f"url:{fallback_url}")
                return CommandResult(True, f"Opened {app_name} in browser", True,
                                     f"Opening {app_name} in the browser, Sir. Saved for next time.")
            elif no:
                self._pending_app_learn = app_name
                return CommandResult(True, f"Waiting for path: {app_name}", True,
                                     f"Sure, what's the full path to the program? I'll save it.")
            else:
                # Treat the response as a path directly
                self._pending_app_learn = app_name
                parsed = app_memory.parse_user_exe_path(text)
                if parsed:
                    from pathlib import Path as _Path
                    import subprocess as _sp
                    if _Path(parsed).exists():
                        app_memory.remember(app_name, parsed)
                        _sp.Popen([parsed])
                        return CommandResult(True, f"Learned + launched: {parsed}", True,
                                             f"Got it, Sir. Launching {app_name} and saving the path.")
                self._pending_app_learn = app_name
                return CommandResult(False, "Didn't catch that", True,
                                     f"Say 'yes' to open in browser or give me the full path to the program.")

        # ── Pending rich suggestion: user said yes/no to NOVA's proactive offer ──
        if self._pending_rich_suggestion:
            intent = self._pending_rich_suggestion
            self._pending_rich_suggestion = None
            lower = text.lower().strip()
            yes = any(w in lower for w in ["yes", "yeah", "yep", "sure", "do it", "go ahead",
                                            "run it", "open it", "execute", "absolutely"])
            no  = any(w in lower for w in ["no", "nope", "nah", "skip", "don't", "cancel",
                                            "not now", "nevermind", "nvm"])
            if yes:
                result = self._dispatch(intent, text)
                return CommandResult(result.success, f"Rich suggestion executed: {result.message}",
                                     result.needs_speech, result.speech_text)
            elif no:
                return CommandResult(True, "Suggestion declined", True, "Got it, Sir.")
            else:
                # Treat as a new command — put suggestion back and process normally
                self._pending_rich_suggestion = intent
                # Fall through to normal processing

        # ── Pending app learning: user is responding with an exe path ────────
        if self._pending_app_learn:
            app_name = self._pending_app_learn
            self._pending_app_learn = None
            parsed = app_memory.parse_user_exe_path(text)
            if parsed:
                from pathlib import Path as _Path
                if _Path(parsed).exists():
                    import subprocess
                    app_memory.remember(app_name, parsed)
                    subprocess.Popen([parsed])
                    return CommandResult(True, f"Learned + launched: {parsed}", True, f"Got it. Launching {app_name} and I'll remember that for next time.")
                else:
                    return CommandResult(False, f"Path not found: {parsed}", True, f"That path doesn't seem to exist, Sir. Give me the full path, like ~/Apps/game.AppImage")
            else:
                return CommandResult(False, "Couldn't parse exe path", True, "I didn't catch that. Give me the full path, like ~/Apps/game.AppImage")

        # ── Research follow-up: user said yes/no to "want me to open it?" ──────
        if self._last_research_path:
            lower = text.lower().strip()
            wants_open = any(w in lower for w in ["yes", "yeah", "yep", "sure", "open", "show", "go ahead"])
            declines   = any(w in lower for w in ["no", "nope", "nah", "skip", "don't", "cancel", "nevermind", "nvm"])
            if wants_open or declines:
                path = self._last_research_path
                self._last_research_path = ""
                if wants_open:
                    import subprocess as _sp
                    file_manager.open_file(path)
                    return CommandResult(True, f"Opened research: {path}", True, "Opening it now.")
                return CommandResult(True, "Research not opened", True, "Sure, it'll be there whenever you need it.")

        # ── Pending search result: user is responding yes/no to "found it, open?" ──
        if self._pending_search_result:
            sr = self._pending_search_result
            lower = text.lower().strip()

            # Follow-up questions: "did you find it", "where is it", "what did you find"
            is_status_question = re.search(
                r'\b(find|found|where|what\s+did|did\s+you|located?|result)\b', lower
            )
            if is_status_question:
                display = file_manager.get_path_display(sr["found"])
                return CommandResult(True, f"Search result: {sr['found']}", True,
                    f"Yes, I found {sr['name']} at {display}.")

            wants_vscode = bool(re.search(r'\b(vscode|vs\s*code|code)\b', lower))
            confirmed = wants_vscode or any(w in lower for w in ["yes", "yeah", "yep", "sure", "do it", "open", "go ahead"])
            declined  = any(w in lower for w in ["no", "nope", "nah", "skip", "don't", "cancel", "nevermind"])

            if confirmed or declined:
                result = self._pending_search_result
                self._pending_search_result = None
                if confirmed:
                    if wants_vscode:
                        result["action"] = "vscode"
                    location_memory.remember(result["name"], result["found"])
                    if result["action"] == "vscode":
                        apps.open_in_vscode(result["found"])
                    else:
                        import subprocess
                        file_manager.open_folder(result["found"])
                        self._last_folder_context = result["found"]
                    display = file_manager.get_path_display(result["found"])
                    return CommandResult(True, f"Opened: {result['found']}", True,
                        f"Done. I've also saved that to memory so I won't need to search next time.")
                else:
                    self._pending_search_result = None
                    return CommandResult(True, "Search result declined", True, "Alright, no action taken.")
            # Unrecognised response — re-prompt
            display = file_manager.get_path_display(sr["found"])
            return CommandResult(True, "Awaiting confirmation", True,
                f"Just to confirm — I found {sr['name']} at {display}. Should I open it?")

        # ── Pending memory edit: user is supplying a value for an edit op ────────
        if self._pending_memory_edit:
            pme = self._pending_memory_edit
            self._pending_memory_edit = None

            result_str = memory_manager.handle(
                store=pme["store"],
                op=pme["op"],
                target=pme["target"],
                value=text,
                extra=pme.get("extra", {}),
            )
            return CommandResult(True, result_str, True, result_str)

        # ── Greeting detection — check for startup suggestion ─────────────────
        if re.match(
            r"^(hi|hey|hello|good\s+(morning|evening|afternoon|night)|"
            r"what'?s\s+up|howdy|yo|nova)\b",
            text, re.IGNORECASE
        ):
            offer = self._habit_offer()
            if offer:
                return CommandResult(True, "Habit offer", True, f"Hello, Sir. {offer}")
            suggestions = self.tracker.get_startup_suggestion()
            if suggestions:
                self._pending_suggestions = suggestions
                apps_str = format_suggestion_prompt(suggestions)
                speech = f"Hey. Based on your recent sessions, want me to set up your usual workspace? That's {apps_str}."
                return CommandResult(True, "Startup suggestion offered", True, speech)
            # A plain "hi" needs no brain: a 4B model invents small talk (holidays, old projects)
            if _PURE_GREETING.match(text):
                speech = f"{_day_greeting()}, Sir. What can I do for you?"
                return CommandResult(True, "Greeting", True, speech)
            # More than a greeting ("hey how are you") — answer briefly
            speech = self.llm.generate_response(text, "", length_hint="brief")
            return CommandResult(True, "Greeting", True, speech)

        # "open it" / "open that" — open the last found/opened item
        # This fires when pronoun resolution in preprocess() didn't substitute
        # (e.g. no prior context entry with a path), so we handle it here directly.
        if re.match(r"^(?:open|show|launch)\s+(?:it|that|this|the\s+(?:folder|file|one|result))[\s,]*"
                    r"(?:in\s+(?:vs\s*code|vscode|code))?\s*$", text, re.IGNORECASE):
            wants_vscode = bool(re.search(r'\b(?:vscode|vs\s*code|code)\b', text, re.IGNORECASE))
            # Try _pending_search_result first
            if self._pending_search_result:
                if wants_vscode:
                    self._pending_search_result["action"] = "vscode"
                # Treat as a "yes" confirmation
                return self.process("yes")
            # Try last folder context
            if self._last_folder_context:
                if wants_vscode:
                    success = apps.open_in_vscode(self._last_folder_context)
                    if success:
                        return CommandResult(True, f"Opened in VS Code: {self._last_folder_context}",
                                             True, f"Opened in VS Code.")
                else:
                    import subprocess
                    file_manager.open_folder(self._last_folder_context)
                    return CommandResult(True, f"Opened: {self._last_folder_context}", True, "Done.")
            return CommandResult(False, "Nothing to open", True,
                                 "I'm not sure what to open — try specifying the folder name.")

        # "copy that" — copies NOVA's most recent spoken answer to clipboard
        if re.match(r"^copy\s+that[\W]*$", text, re.IGNORECASE):
            recent = self.context.get_recent(3)
            last_answer = next((e for e in reversed(recent) if e.action == "ANSWER"), None)
            if last_answer:
                success = clipboard_ctrl.write_clipboard(last_answer.result_message)
                msg = "Copied last answer to clipboard." if success else "Couldn't copy."
                return CommandResult(success, msg, True, msg)
            return CommandResult(False, "No recent answer to copy", True, "I haven't answered anything yet.")

        # ── Casual speech: bare verbs, vague volume, unsupported features ────
        # "open" → "Open what?"; the next short reply ("discord") completes it.
        if self._pending_verb:
            verb, self._pending_verb = self._pending_verb, None
            words = text.split()
            if 0 < len(words) <= 5 and not _try_local_match(text, self._patterns) \
                    and not re.match(r"^(?:no|nope|nothing|cancel|never\s*mind|what|who|why|how|when|where|"
                                     r"is|are|do|does|can|could|tell|open|close|launch|start|run|play|search|"
                                     r"find|delete|remove|show|create|make|set|turn)\b", text, re.I):
                text = f"{verb} {text}"
                logger.info(f"✨ completed '{verb}' → '{text}'")
        from core import app_history, casual, health, protocol_request
        pre_intent = None
        topic = self._thread.topic
        back = re.match(r"^(?:restore|bring\s+back)\s+(?:the\s+|my\s+)?(.+?)\s+(workspace|protocol)$", text, re.IGNORECASE)
        if back:
            name, kind = back.group(1).lower(), back.group(2).lower()
            ok = self.memory.restore(kind, name)
            msg = f"The {name} {kind} is back." if ok else f"I can't bring {name} back, Sir. I only keep what was deleted since I started."
            return CommandResult(ok, msg, True, msg)
        # "open the nova folder in files" = open the nova folder
        text = re.sub(r"^(open|show)\s+(?:the\s+|my\s+)?([\w./~ -]+?)(?:\s+folder)?\s+in\s+(?:the\s+)?(?:files|file\s+manager|nautilus)$",
                      r"open \2 folder", text, flags=re.IGNORECASE)
        told = understanding.report(command_text, self.memory)
        if told:
            return CommandResult(True, told, True, told)
        if not self._completing and understanding.names_a_saved_thing(command_text, self.memory):
            result = self._complete_and_run(command_text)
            if result is not None:
                return result
        choice = understanding.two_meanings(text, topic)
        if choice:
            return CommandResult(True, choice, True, choice)
        several = _delete_several(text, topic)
        if several:
            results = [self.process(one) for one in several]
            self._understood = text
            said = " ".join(r.speech_text or r.message for r in results)
            return CommandResult(all(r.success for r in results), said, True, said)
        new_protocol = protocol_request.parse(text)
        casual_hit = {"action": "SAVE_PROTOCOL", "parameters": {"name": new_protocol["name"]}, "needs_response": False,
                      "response_text": ""} if new_protocol else _named_routine(text, topic) or _delete_routine(text, topic) or casual.route(text)
        if casual_hit is None and len(app_history.clauses(text)) == 1:
            # "what was open last night", "open the app I was using yesterday"
            history = app_history.parse_query(text)
            topic = None if history else health.parse_query(text)
            if topic:
                casual_hit = {"action": "SYSTEM_HEALTH", "parameters": {"topic": topic},
                              "needs_response": False, "response_text": ""}
            if history:
                casual_hit = {"action": "APP_HISTORY", "parameters": history,
                              "needs_response": False, "response_text": ""}
        if casual_hit is not None:
            if "reply" in casual_hit:
                self._pending_verb = casual_hit.get("ask_verb")
                return CommandResult(True, casual_hit["reply"], True, casual_hit["reply"])
            pre_intent = casual_hit

        # ── Loose sentence: complete it from the conversation, then run that ──
        simple = "" if pre_intent or self._completing else understanding.simple_pointer(command_text, self.memory)
        if simple:
            self._completing = True
            try:
                return self.process(simple)
            finally:
                self._completing = False
        if pre_intent is None and not self._completing:
            clear = not _needs_gemini(text) and _try_local_match(text, self._patterns) is not None
            if understanding.is_loose(command_text, self.memory, clear):
                result = self._complete_and_run(command_text)
                if result is not None:
                    return result

        # ── Stage 0: Rich parse — runs FIRST for long conversational inputs.
        # Bypasses regex and fuzzy entirely. These layers are designed for short
        # commands and will misfire on loose natural sentences.
        # Condition: >40 chars AND contains transitional/contextual markers.
        # Short/clean commands (open chrome, search X, run protocol) never match.
        # A leading "and" ("and what about france") continues the last turn; it is
        # not a second action, so only an "and" after the first word counts.
        has_conjunction = bool(re.search(r'\S\s+and\b', text, re.IGNORECASE))

        if pre_intent is None and _is_rich_command(text):
            logger.debug(f"Rich parse triggered: '{text[:60]}'")
            context_str = self.context.get_context_string()
            rich = self.llm.rich_parse(text, context_str)
            if rich:
                result = self._handle_rich_parse(rich, text)
                if result is not None:
                    return result
            # rich_parse returned nothing actionable — fall through to normal routing

        # ── Stage 1: Local regex patterns — fast, zero API cost.
        # Only runs when the command is short and unambiguous (no pronouns, no context
        # clauses, no narrative words). Everything else goes straight to Gemini which
        # handles natural language, pronouns, and follow-ups correctly.
        local_intent = pre_intent
        if local_intent is None and not has_conjunction and not _needs_gemini(text):
            local_intent = _try_local_match(text, self._patterns)
            if local_intent is None:
                # Hurried typing / Whisper slips: fix command words, retry the rules
                from core import spell
                fixed_text = spell.fix_words(text)
                if fixed_text != text:
                    local_intent = _try_local_match(fixed_text, self._patterns)
                    if local_intent is not None:
                        logger.info(f"🔤 typo-fixed command: '{text}' → '{fixed_text}'")
                        text = fixed_text
            if local_intent is not None and local_intent.get("action") == "ANSWER":
                local_intent = None  # let LLM fill via two-pass get_intents()

        # ── Stage 2: Gemini — handles everything regex can't or shouldn't.
        # Uses rich context (last subject, last NOVA response) so pronouns and
        # follow-ups are resolved by the LLM, not by fragile Python heuristics.
        if local_intent is None:
            # Forced mode override (HUD settings)
            forced = (self._hud.forced_mode if self._hud else self._forced_mode)
            if forced == "convo":
                context_str = self.context.get_rich_context()
                response = self.llm.generate_response(text, context_str)
                return CommandResult(True, f"Answer: {response}", True, response)
            elif forced == "search":
                return self._do_search_google(text)
            elif forced == "research":
                return self._do_research(text)

            # Conversational follow-up shortcut — saves one API call.
            # Only fires for short follow-ups when last turn was ANSWER.
            if not has_conjunction and not _ORDER.match(text) and _is_conversational_followup(text, self.context):
                logger.debug(f"Conversational follow-up — skipping intent parse")
                context_str = self.context.get_rich_context()
                response = self.llm.generate_response(text, context_str)
                return CommandResult(True, f"Answer: {response}", True, response)

            logger.debug(f"Sending to Gemini with rich context: '{text}'")
            context_str = self.context.get_rich_context()
            intents = self.llm.get_intents(text, context_str)
            if _ORDER.match(text) and all(i.get("action") == "ANSWER" for i in intents):
                # An order the brain only talked about: nothing happened, so say exactly that
                msg = f"I haven't done anything, Sir. I didn't understand what '{text}' refers to. Try naming it in full."
                return CommandResult(False, msg, True, msg)
        else:
            intents = [local_intent]

        # 3. Dispatch each intent in sequence; stop on first failure
        # Track the intent sequence for protocol saving (exclude meta-actions)
        _saveable = [
            i for i in intents
            if i.get("action") not in ("ANSWER", "UNKNOWN", "END_SESSION", "PLAN",
                                       "READ_SCREEN", "READ_NEWS", "SAVE_PROTOCOL",
                                       "LIST_PROTOCOLS")
        ]
        if _saveable:
            self._last_intents = _saveable

        results = []
        for intent in intents:
            r = self._dispatch(intent, text)
            results.append(r)
            if r.success:
                action = intent.get("action", "")
                params = intent.get("parameters", {})
                if action not in ("ANSWER", "UNKNOWN", "END_SESSION", "PLAN", "READ_SCREEN", "READ_NEWS",
                                  "EXECUTE_PROTOCOL", "SAVE_PROTOCOL", "LIST_PROTOCOLS", "CLEAR_STARTUP",
                                  "RESEARCH", "WRITE_FILE", "SESSION_MEMORY", "APP_HISTORY", "SYSTEM_HEALTH"):
                    self.tracker.record(action, params)
            if not r.success:
                break

        # 4. Aggregate into a single CommandResult
        final = results[-1]
        final.success = all(r.success for r in results)
        final.end_session = any(r.end_session for r in results)
        return final

    def _complete_and_run(self, said: str) -> Optional[CommandResult]:
        """A sentence that leans on the conversation. None = route it the normal way."""
        meaning = understanding.understand(said, self.memory, self.llm.next_step, _is_known_name)
        if meaning is None:
            return None
        if meaning.kind == "unclear":
            return CommandResult(True, meaning.reply, True, meaning.reply)
        if meaning.kind == "about_us":
            return CommandResult(True, f"Answer: {meaning.reply}", True, meaning.reply)
        closing = [c for c in meaning.commands if re.match(r"(?:close|move)\b", c, re.IGNORECASE)]
        if closing:     # guessed from the conversation, and it could lose something
            question = " and ".join(closing)
            if not self._ask_confirmation(question[:1].upper() + question[1:] + "?"):
                return CommandResult(True, "Okay, I left it as it was.", True, "Okay, I left it as it was.")
        self._completing = True
        try:
            results = []
            for command in meaning.commands:
                results.append(self.process(command))
                if not results[-1].success:
                    break
        finally:
            self._completing = False
        self._understood = meaning.commands[-1]
        if len(results) == 1:
            return results[0]
        told = " ".join(f"{(r.speech_text or r.message).rstrip('.')}." for r in results)
        return CommandResult(all(r.success for r in results), told, True, told)

    def _dispatch(self, intent: dict, original_text: str) -> CommandResult:
        """Run one intent and remember what it did, so "undo that" has something to undo."""
        params = _fix_entity_typos(intent.get("action", ""), intent.get("parameters") or {})
        return self.memory.watch(intent.get("action", ""), params, lambda: self._perform(intent, original_text))

    def _perform(self, intent: dict, original_text: str) -> CommandResult:
        """
        Route intent to the correct system_control function.
        Wraps every call so failures return CommandResult instead of raising.
        """
        from core import app_history
        intent = app_history.rescue_intent(intent, original_text)
        action = intent.get("action", "UNKNOWN")
        params = intent.get("parameters", {})
        needs_response = intent.get("needs_response", False)
        response_text = intent.get("response_text", "")

        logger.debug(f"Dispatching action: {action}, params: {params}")
        params = _salvage_params(action, params, original_text)
        params = _fix_entity_typos(action, params)
        if action in ("DELETE", "CREATE_FOLDER", "CREATE_FILE", "OPEN_FILE", "WRITE_FILE") and params.get("path"):
            params = {**params, "path": _place_path(params["path"])}

        from core import safety
        verdict = safety.check(action, params)
        if verdict:
            kind, message = verdict
            if kind == "block":
                logger.warning(f"⚠️  blocked {action}: {message}")
                return CommandResult(False, f"Blocked: {message}", True, message)
            if not self._ask_confirmation(message):
                return CommandResult(False, f"Cancelled: {message}", True, "Okay, I left it as it was.")

        try:
            if action == "OPEN_APP":
                return self._do_open_app(params.get("app", ""))

            elif action == "CLOSE_APP":
                return self._do_close_app(params.get("app", ""))

            elif action == "SEARCH_GOOGLE":
                return self._do_search_google(params.get("query", ""))

            elif action == "OPEN_YOUTUBE":
                return self._do_open_youtube(params.get("query", ""))

            elif action == "OPEN_URL":
                return self._do_open_url(params.get("url", ""))

            elif action == "OPEN_URL_SEARCH":
                return self._do_open_url_search(params.get("url", ""), params.get("query", ""))

            elif action == "CREATE_FOLDER":
                return self._do_create_folder(params.get("path", ""), params.get("parent", ""))

            elif action == "CREATE_FILE":
                return self._do_create_file(params.get("path", ""))

            elif action == "WRITE_FILE":
                return self._do_write_file(
                    params.get("path", ""),
                    params.get("content", ""),
                )

            elif action == "DELETE":
                return self._do_delete(params.get("path", ""))

            elif action == "MOVE_FILE":
                return self._do_move_file(params.get("src", ""), params.get("dst", ""))

            elif action == "OPEN_FILE":
                return self._do_open_file(params.get("path", ""))

            elif action == "FIND_FOLDER":
                return self._do_find_folder(params.get("name", ""))

            elif action == "OPEN_FOLDER":
                return self._do_open_folder(params.get("path", ""))

            elif action == "OPEN_IN_VSCODE":
                return self._do_open_in_vscode(params.get("path", ""))

            elif action == "SEARCH_IMAGES":
                return self._do_search_images(params.get("query", ""))

            elif action == "LIST_FILES":
                _show_all = bool(params.get("show_all", False)) or \
                            bool(re.search(r'\ball\b', original_text, re.IGNORECASE))
                return self._do_list_files(
                    params.get("directory", ""), params.get("pattern", "*"),
                    show_all=_show_all,
                )

            elif action == "SCREENSHOT":
                return self._do_screenshot()

            elif action == "SET_VOLUME":
                return self._do_set_volume(params.get("level"), params.get("delta"), params.get("mute"))

            elif action == "LOCK":
                return self._do_lock()

            elif action == "SHUTDOWN":
                return self._do_shutdown()

            elif action == "RESTART":
                return self._do_restart()

            elif action == "MINIMIZE_ALL":
                return self._do_minimize_all()

            elif action == "CLIPBOARD_READ":
                return self._do_clipboard_read()

            elif action == "CLIPBOARD_WRITE":
                return self._do_clipboard_write(params.get("text", ""))

            elif action == "CLIPBOARD_SEARCH":
                return self._do_clipboard_search()

            elif action == "CLIPBOARD_PASTE":
                return self._do_clipboard_paste(params.get("app", ""))

            elif action == "CLIPBOARD_CLEAR":
                return self._do_clipboard_clear()

            elif action == "READ_SCREEN":
                return self._do_read_screen(
                    params.get("question", "What do you see on the screen?"),
                    topic=params.get("topic", ""),
                )

            elif action == "READ_NEWS":
                return self._do_read_news(params.get("topic", "world"))

            elif action == "EXECUTE_PROTOCOL":
                return self._do_execute_protocol(params.get("name", ""))

            elif action == "SAVE_PROTOCOL":
                from core import protocol_request
                asked = protocol_request.parse(original_text)
                return self._create_protocol(asked or {"name": params.get("name", ""), "body": "", "refers": bool(
                    re.search(r"\b(?:save|that|this|it|just|did)\b", original_text, re.IGNORECASE))})

            elif action == "LIST_PROTOCOLS":
                return self._do_list_protocols()

            elif action == "CLEAR_STARTUP":
                return self._do_clear_startup()

            elif action == "MEMORY_OP":
                return self._do_memory_op(
                    store=params.get("store", ""),
                    op=params.get("op", "list"),
                    target=params.get("target", ""),
                    value=params.get("value", ""),
                    extra=params.get("extra", {}),
                )

            elif action == "SESSION_MEMORY":
                return self._do_session_memory(
                    op=params.get("op", "save"),
                    content=params.get("content", ""),
                )

            elif action == "WORKSPACE_LOAD":
                return self._do_workspace_load(params.get("name", ""))

            elif action == "WORKSPACE_SAVE":
                return self._do_workspace_save(
                    params.get("name", ""),
                    snapshot=params.get("snapshot", False),
                )

            elif action == "WORKSPACE_OP":
                return self._do_workspace_op(
                    op=params.get("op", "list"),
                    name=params.get("name", ""),
                    item_type=params.get("item_type", ""),
                    item=params.get("item", ""),
                    value=params.get("value", ""),
                )

            elif action == "SAVE_URL":
                return self._do_save_url(params.get("name", ""), params.get("url", ""))

            elif action == "OPEN_URL_SHORTCUT":
                return self._do_open_url_shortcut(params.get("name", ""))

            elif action == "URL_OP":
                return self._do_url_op(
                    op=params.get("op", "list"),
                    name=params.get("name", ""),
                    value=params.get("value", ""),
                )

            elif action == "SEARCH_HISTORY_QUERY":
                return self._do_search_history_query(
                    keyword=params.get("keyword", ""),
                    search_type=params.get("search_type", ""),
                )

            elif action == "SYSTEM_HEALTH":
                from core import health
                msg = health.report(params.get("topic") or "all")
                return CommandResult(True, msg, True, msg)

            elif action == "APP_HISTORY":
                return self._do_app_history(params, original_text)

            elif action == "PERSONALITY_CHANGE":
                return self._do_personality_change(
                    field=params.get("field", ""),
                    value=params.get("value", ""),
                )

            elif action == "PLAN":
                return self._do_agentic_plan(params.get("goal", original_text))

            elif action == "RESEARCH":
                topic = params.get("topic", original_text).strip()
                return self._do_research(topic)

            elif action == "END_SESSION":
                return CommandResult(True, "Session ended by user", end_session=True)

            elif action == "ANSWER":
                if not response_text:
                    # Plan steps may return ANSWER with empty response_text — fill it now
                    context_str = self.context.get_context_string()
                    length_hint = intent.get("length_hint", "auto")
                    response_text = self.llm.generate_response(original_text, context_str, length_hint=length_hint)
                # Heuristic: check if the user's input contained a save-worthy statement
                from core.session_memory import async_detect_and_save
                async_detect_and_save(original_text, response_text)
                return CommandResult(True, f"Answer: {response_text}", True, response_text)

            elif action == "SET_MODE":
                return self._do_set_mode(params.get("mode", "auto"))

            else:  # UNKNOWN
                msg = response_text or "I didn't understand that command."
                return CommandResult(False, f"Unknown: '{original_text}'", True, msg)

        except Exception as e:
            logger.error(f"Dispatch error for action {action}: {e}")
            return CommandResult(False, f"Error executing {action}: {e}", False)

    # ── Action handlers ──────────────────────────────────────────────────────

    def _do_open_app(self, app_name: str) -> CommandResult:
        if not app_name:
            return CommandResult(False, "No app name provided", True, "Which app should I open?")
        # Delegate to the unified smart resolver
        return self._do_open_url_shortcut(app_name)

    def _do_close_app(self, app_name: str) -> CommandResult:
        if not app_name:
            return CommandResult(False, "No app name provided", True, "Which app should I close?")
        success = apps.close_app(app_name)
        if success:
            return CommandResult(True, f"Closed {app_name}")
        return CommandResult(False, f"Could not close '{app_name}'", True, f"Couldn't close {app_name}.")

    def _do_search_google(self, query: str) -> CommandResult:
        query = query.strip()
        if not query:
            return CommandResult(False, "No search query", True, "What should I search for?")
        success = browser.search_google(query)
        search_history.record(query, "google")
        self._last_search_query = query
        import time as _t; self._last_search_time = _t.time()
        answer = self._web_answer(query)
        if answer:
            return CommandResult(True, f"Searched: '{query}'", True, answer)
        if success:
            return CommandResult(True, f"Searching Google: '{query}'", True, "Searching now. Say 'what's on my screen' if you want me to read the results.")
        return CommandResult(False, "Browser search failed", True, "Couldn't open the browser.")

    def _web_answer(self, query: str) -> str:
        """Search the web as text and summarise the top results (the browser is only for the user)."""
        if self._last_web_answer[0] == query and self._last_web_answer[1]:
            return self._last_web_answer[1]
        results = web_reader.web_search(query, limit=6)
        if not results:
            return ""
        block = "\n".join(f"- {r.title}: {r.snippet} ({r.url})" for r in results)
        answer = self.llm.summarise_web(query, block)
        self._last_web_answer = (query, answer)
        return answer

    def _do_open_youtube(self, query: str) -> CommandResult:
        """Open YouTube; with a query, play the first matching video."""
        if not query:
            if browser.open_youtube(None):
                return CommandResult(True, "Opening YouTube")
            return CommandResult(False, "YouTube failed to open", True, "Couldn't open YouTube.")
        search_history.record(query, "youtube")
        video = _first_youtube_video(query)
        if video and browser.open_url(video):
            return CommandResult(True, f"Playing YouTube: '{query}' ({video})", True, f"Playing {query} on YouTube.")
        if browser.open_youtube(query):
            return CommandResult(True, f"YouTube search: '{query}'", True, f"Here are the YouTube results for {query}.")
        return CommandResult(False, "YouTube failed to open", True, "Couldn't open YouTube.")

    def _do_open_url_search(self, url: str, query: str) -> CommandResult:
        """Open a website and search it for a query using known search URL patterns."""
        from urllib.parse import urlencode, quote_plus

        # Normalize URL — strip scheme for matching
        host = url.lower().replace("https://", "").replace("http://", "").rstrip("/")

        # Known site search patterns
        SEARCH_PATTERNS: dict[str, str] = {
            "github.com":    "https://github.com/search?q={query}",
            "reddit.com":    "https://www.reddit.com/search/?q={query}",
            "youtube.com":   "https://www.youtube.com/results?search_query={query}",
            "twitter.com":   "https://twitter.com/search?q={query}",
            "x.com":         "https://x.com/search?q={query}",
            "stackoverflow.com": "https://stackoverflow.com/search?q={query}",
            "amazon.com":    "https://www.amazon.com/s?k={query}",
            "wikipedia.org": "https://en.wikipedia.org/w/index.php?search={query}",
            "linkedin.com":  "https://www.linkedin.com/search/results/all/?keywords={query}",
        }

        # Check for a known pattern match
        search_url = None
        for site, pattern in SEARCH_PATTERNS.items():
            if host == site or host.endswith("." + site) or host.startswith(site.split(".")[0]):
                search_url = pattern.format(query=quote_plus(query))
                break

        # Fallback: try Google's site: search
        if not search_url:
            search_url = f"https://www.google.com/search?q=site:{host}+{quote_plus(query)}"

        success = browser.open_url(search_url)
        if success:
            search_history.record(search_url, "url")
            return CommandResult(True, f"Searching {host} for: {query}", True,
                                 f"Searching {host} for {query}.")
        return CommandResult(False, f"Failed to open {url}", True, "Couldn't open that site.")

    def _do_open_url(self, url: str) -> CommandResult:
        if not url:
            return CommandResult(False, "No URL provided", True, "What URL should I open?")
        # Check quick_urls for a named shortcut first
        match = quick_urls.fuzzy_lookup(url)
        if match:
            _name, resolved_url = match
            url = resolved_url
        success = browser.open_url(url)
        if success:
            search_history.record(url, "url")
            return CommandResult(True, f"Opened URL: {url}")
        return CommandResult(False, f"Failed to open URL: {url}", True, "Couldn't open that URL.")

    def _do_create_folder(self, path: str, parent: str = "") -> CommandResult:
        if not path:
            return CommandResult(False, "No folder path", True, "Where should I create the folder?")
        from pathlib import Path as _Path
        # Resolve explicit parent ("create folder X in Y")
        if parent:
            parent_resolved = location_memory.lookup(parent) or str(file_manager.find_folder(parent) or "")
            if parent_resolved:
                path = str(_Path(parent_resolved) / path)
            else:
                return CommandResult(False, f"Parent folder not found: '{parent}'", True,
                                     f"I couldn't find the '{parent}' folder to create inside it.")
        # If path has no directory component and we have a folder context, create inside it
        elif self._last_folder_context and not _Path(path).is_absolute() and "/" not in path and "\\" not in path:
            path = str(_Path(self._last_folder_context) / path)
        success = file_manager.create_folder(path)
        if success:
            self._last_folder_context = path
            from pathlib import Path as _Path
            folder_name = _Path(path).name
            location_memory.remember(folder_name, path)
            return CommandResult(True, f"Created folder: {path}", True, f"Folder created at {path}")
        return CommandResult(False, f"Failed to create folder: {path}", True, f"Couldn't create folder at {path}.")

    def _do_create_file(self, path: str) -> CommandResult:
        if not path:
            return CommandResult(False, "No file path", True, "What should I name the file?")
        from pathlib import Path as _Path
        # If path has no directory component and we have a folder context, create inside it
        if self._last_folder_context and not _Path(path).is_absolute() and "/" not in path and "\\" not in path:
            path = str(_Path(self._last_folder_context) / path)
        success = file_manager.create_file(path)
        if success:
            return CommandResult(True, f"Created file: {path}", True, f"File created at {path}")
        return CommandResult(False, f"Failed to create file: {path}", True, f"Couldn't create file at {path}.")

    def _do_delete(self, path: str) -> CommandResult:
        if not path:
            return CommandResult(False, "No path to delete", True, "What should I delete?")

        try:
            resolved = file_manager._validate_path(path)
        except PermissionError:
            return CommandResult(False, f"Refused: {path} is protected", True,
                                 "That's a protected system location, Sir. I won't delete it.")
        except ValueError:
            return CommandResult(False, "No path to delete", True, "What should I delete?")
        if not resolved.exists():
            return CommandResult(False, f"Not found: {path}", True, f"I can't find {path}, Sir.")
        display = file_manager.get_path_display(path)
        confirmed = self._ask_confirmation(f"Delete {display}?")
        if not confirmed:
            return CommandResult(False, f"Deletion cancelled: {display}", True, "Deletion cancelled.")

        success = file_manager.delete_file_or_folder(path)
        if success:
            return CommandResult(True, f"Deleted: {display} (it's in the Trash)")
        return CommandResult(False, f"Failed to delete: {display}", True, f"Couldn't delete {path}.")

    def _do_move_file(self, src: str, dst: str) -> CommandResult:
        if not src or not dst:
            return CommandResult(False, "Missing source or destination", True, "I need both a source and destination path.")
        success = file_manager.move_file(src, dst)
        src_d = file_manager.get_path_display(src)
        dst_d = file_manager.get_path_display(dst)
        if success:
            # If the source folder was in memory, update its path to the new location
            _auto_update_location_after_move(src, dst)
            return CommandResult(True, f"Moved: {src_d} → {dst_d}")
        return CommandResult(False, f"Failed to move file", True, "Couldn't move that file.")

    def _do_open_file(self, path: str) -> CommandResult:
        if not path:
            return CommandResult(False, "No file path", True, "Which file should I open?")
        success = file_manager.open_file(path)
        display = file_manager.get_path_display(path)
        if success:
            return CommandResult(True, f"Opened file: {display}")
        return CommandResult(False, f"File not found: {display}", True, f"Couldn't find {path}.")

    def _do_find_folder(self, name: str) -> CommandResult:
        """
        Proactive search: locate a folder and ask what to do with it.
        Used when the user asks "do you know where my X is" without
        specifying an action like open or vscode.
        """
        if not name:
            return CommandResult(False, "No folder name", True, "What folder are you looking for?")

        # Check memory first
        remembered = location_memory.lookup(name)
        if remembered:
            from pathlib import Path as _Path
            if _Path(remembered).exists():
                display = file_manager.get_path_display(remembered)
                self._pending_search_result = {"name": name, "found": remembered, "action": "explorer"}
                return CommandResult(True, f"Found in memory: {remembered}", True,
                    f"Yes, I know where {name} is — {display}. Want me to open it?")
            else:
                location_memory.forget(name)

        # Not in memory — search the filesystem
        found = file_manager.find_folder(name)
        if found:
            display = file_manager.get_path_display(str(found))
            self._pending_search_result = {"name": name, "found": str(found), "action": "explorer"}
            location_memory.remember(name, str(found))
            return CommandResult(True, f"Found: {found}", True,
                f"Found it — {name} is at {display}. I've added it to memory. Want me to open it?")

        # Nothing found — ask for help
        self._pending_path_learn = (name, "explorer")
        return CommandResult(False, f"Not found: '{name}'", True,
            f"I searched but couldn't find {name}. Do you know roughly where it could be?")

    def _do_open_folder(self, path: str) -> CommandResult:
        import re
        import subprocess
        if not path:
            return CommandResult(False, "No folder path", True, "Which folder should I open?")

        # 1. Check learned locations first — instant, no search needed
        remembered = location_memory.lookup(path)
        if remembered:
            from pathlib import Path as _Path
            if _Path(remembered).exists():
                file_manager.open_folder(remembered)
                self._last_folder_context = remembered
                from core import context_graph as _cg
                _cg.update_focus(_cg.infer_focus_from_path(remembered) or path, remembered)
                return CommandResult(True, f"Opened folder: {remembered}")
            else:
                location_memory.forget(path)

        # 2. Known location aliases and absolute paths — try directly
        path_lower = path.strip().lower()
        is_absolute = re.match(r'^[a-zA-Z]:[/\\]', path) or path.startswith(("/", "\\", "~"))
        is_alias = path_lower in ("desktop", "documents", "downloads", "pictures", "music", "videos", "home",
                                  "windows", "c drive", "windows drive")

        if is_absolute or is_alias:
            success = file_manager.open_folder(path)
            if success:
                display = file_manager.get_path_display(path)
                self._last_folder_context = str(file_manager._resolve_location_alias(path))
                return CommandResult(True, f"Opened folder: {display}")

        # 3. Search the filesystem — report what was found and confirm before opening
        logger.debug(f"Searching filesystem for folder: '{path}'")
        found = file_manager.find_folder(path)
        if found:
            display = file_manager.get_path_display(str(found))
            self._pending_search_result = {"name": path, "found": str(found), "action": "explorer"}
            return CommandResult(True, f"Found folder: {found}", True,
                f"Found it — it's in {display}. Should I open it?")

        # 4. Nothing found — ask the user
        self._pending_path_learn = (path, "explorer")
        return CommandResult(
            False, f"Folder not found: '{path}'",
            True, f"I couldn't find {path} anywhere. Can you tell me the full path?"
        )

    def _do_open_in_vscode(self, path: str) -> CommandResult:
        if not path:
            return CommandResult(False, "No path provided", True, "Which folder or file should I open in VS Code?")

        from pathlib import Path as _Path
        import re as _re

        def _resolve(name: str) -> str | None:
            """Try learned memory, then aliases, then filesystem search."""
            remembered = location_memory.lookup(name)
            if remembered and _Path(remembered).exists():
                return remembered
            is_absolute = _re.match(r'^[a-zA-Z]:[/\\]', name) or name.startswith(("/", "\\"))
            is_alias = name.strip().lower() in ("desktop", "documents", "downloads", "pictures", "music", "videos", "home")
            if is_absolute or is_alias:
                return name
            found = file_manager.find_folder(name)
            if found:
                location_memory.remember(name, str(found))
                return str(found)
            return None

        resolved = _resolve(path)

        # If not found by exact name, also try without trailing noise words ("folder", "directory")
        stripped = _re.sub(r'\s+(folder|directory|project|dir)\s*$', '', path, flags=_re.IGNORECASE).strip()
        if resolved is None and stripped != path:
            resolved = _resolve(stripped)

        if resolved is None:
            # Search the filesystem before giving up
            logger.debug(f"Searching filesystem for vscode target: '{path}'")
            found = file_manager.find_folder(path)
            if not found and stripped != path:
                found = file_manager.find_folder(stripped)
            if found:
                display = file_manager.get_path_display(str(found))
                self._pending_search_result = {"name": path, "found": str(found), "action": "vscode"}
                return CommandResult(True, f"Found folder: {found}", True,
                    f"Found it — it's at {display}. Should I open it in VS Code?")
            # Still nothing — ask the user
            self._pending_path_learn = (path, "vscode")
            return CommandResult(
                False, f"Folder not found: '{path}'",
                True, f"I couldn't find {path} anywhere. What's the full path?"
            )

        success = apps.open_in_vscode(resolved)
        if success:
            display = file_manager.get_path_display(resolved)
            from core import context_graph as _cg
            _cg.update_focus(_cg.infer_focus_from_path(resolved) or path, resolved)
            return CommandResult(True, f"Opened in VS Code: {display}", True, f"Opened {path} in VS Code.")
        return CommandResult(False, f"Failed to open VS Code for: {resolved}", True, "Couldn't open VS Code.")

    def _do_search_images(self, query: str) -> CommandResult:
        if not query:
            return CommandResult(False, "No search query", True, "What should I search images for?")
        success = browser.search_images(query)
        if success:
            search_history.record(query, "images")
            return CommandResult(True, f"Searching images: '{query}'", True, f"Opening Google Images for {query}.")
        return CommandResult(False, "Image search failed", True, "Couldn't open the browser.")

    def _do_list_files(self, directory: str, pattern: str, show_all: bool = False) -> CommandResult:
        if not directory:
            directory = "."

        # Resolve location memory before passing to file_manager
        # Strip trailing "folder/directory" noise word before lookup
        clean = re.sub(r'\s+(?:folder|directory|dir)$', '', directory, flags=re.IGNORECASE).strip()
        resolved_dir = location_memory.lookup(clean) or location_memory.lookup(directory) or directory

        from pathlib import Path as _Path
        items = file_manager.list_files(resolved_dir, pattern)
        if items:
            display = file_manager.get_path_display(resolved_dir)
            file_items  = [p for p in items if _Path(p).is_file()]
            folder_items = [p for p in items if _Path(p).is_dir()]
            names = [p.split("\\")[-1].split("/")[-1] for p in items]
            if show_all:
                summary = ", ".join(names)
            else:
                summary = ", ".join(names[:5])
                if len(items) > 5:
                    summary += f" and {len(items) - 5} more"
            # Label accurately
            if file_items and not folder_items:
                label = f"{len(file_items)} file{'s' if len(file_items) != 1 else ''}"
            elif folder_items and not file_items:
                label = f"{len(folder_items)} folder{'s' if len(folder_items) != 1 else ''}"
            else:
                label = f"{len(items)} items ({len(file_items)} files, {len(folder_items)} folders)"
            return CommandResult(
                True,
                f"Found {label} in {display}: {summary}",
                True,
                f"Found {label} in {resolved_dir}. {summary}",
            )
        return CommandResult(False, f"No items found in '{directory}'", True, "Nothing found in that folder.")

    def _do_screenshot(self) -> CommandResult:
        path = windows_control.take_screenshot()
        if path:
            filename = path.split("/")[-1]
            return CommandResult(True, f"Screenshot saved: {filename}", True, f"Screenshot saved. Say 'open it' to view it.")
        return CommandResult(False, "Screenshot failed", True, "Couldn't take a screenshot.")

    def _do_set_volume(self, level=None, delta=None, mute=None) -> CommandResult:
        """Absolute level, relative change (delta) or mute toggle."""
        if mute is not None:
            ok = windows_control.set_mute(bool(mute))
            msg = ("Muted." if mute else "Sound back on.") if ok else "Couldn't change mute."
            return CommandResult(ok, msg, not ok, msg if not ok else "")
        current = windows_control.get_volume()
        try:
            if delta is not None:
                level = (current if current is not None else 50) + int(delta)
            else:
                level = int(level)
        except (ValueError, TypeError):
            return CommandResult(False, "No volume level", True, "What volume should I set, Sir?")
        level = max(0, min(100, level))
        if delta is not None and current == level:
            edge = "full" if level == 100 else "zero"
            return CommandResult(True, f"Volume already at {edge}", True, f"It's already at {edge} volume, Sir.")
        if windows_control.set_volume(level):
            arrow = "" if current is None else f" ({current}% → {level}%)"
            return CommandResult(True, f"Volume set to {level}%{arrow}")
        return CommandResult(False, "Volume change failed", True, "Couldn't change the volume.")

    def _do_lock(self) -> CommandResult:
        success = windows_control.lock_computer()
        if success:
            return CommandResult(True, "Computer locked")
        return CommandResult(False, "Lock failed", True, "Couldn't lock the computer.")

    def _do_shutdown(self) -> CommandResult:
        confirmed = self._ask_confirmation("Shut down the computer?")
        if not confirmed:
            return CommandResult(False, "Shutdown cancelled", True, "Shutdown cancelled.")
        success = windows_control.shutdown()
        if success:
            return CommandResult(True, "Shutdown in 1 minute (say 'cancel shutdown' or run 'shutdown -c')")
        return CommandResult(False, "Shutdown failed", True, "Couldn't initiate shutdown.")

    def _do_restart(self) -> CommandResult:
        confirmed = self._ask_confirmation("Restart the computer?")
        if not confirmed:
            return CommandResult(False, "Restart cancelled", True, "Restart cancelled.")
        success = windows_control.restart()
        if success:
            return CommandResult(True, "Restart in 1 minute (say 'cancel shutdown' or run 'shutdown -c')")
        return CommandResult(False, "Restart failed", True, "Couldn't initiate restart.")

    def _do_minimize_all(self) -> CommandResult:
        success = windows_control.minimize_all()
        if success:
            return CommandResult(True, "Minimized all windows")
        return CommandResult(False, "Minimize failed", True, "Couldn't minimize windows.")

    def _do_clipboard_read(self) -> CommandResult:
        text = clipboard_ctrl.read_clipboard()
        if not text:
            return CommandResult(False, "Clipboard is empty", True, "Your clipboard is empty.")
        preview = text[:100] + ("..." if len(text) > 100 else "")
        return CommandResult(True, f"Clipboard: {preview}", True, f"Your clipboard contains: {preview}")

    def _do_clipboard_write(self, text: str) -> CommandResult:
        if not text:
            return CommandResult(False, "Nothing to copy", True, "What should I copy?")
        success = clipboard_ctrl.write_clipboard(text)
        if success:
            return CommandResult(True, f"Copied to clipboard: {text[:60]}")
        return CommandResult(False, "Clipboard write failed", True, "Couldn't copy that.")

    def _do_clipboard_search(self) -> CommandResult:
        text = clipboard_ctrl.read_clipboard()
        if not text:
            return CommandResult(False, "Clipboard empty — nothing to search", True, "Your clipboard is empty.")
        query = text.strip()[:200]
        success = browser.search_google(query)
        if success:
            return CommandResult(True, f"Searching clipboard contents: '{query[:60]}'")
        return CommandResult(False, "Search failed", True, "Couldn't open the browser.")

    def _do_clipboard_paste(self, app_name: str) -> CommandResult:
        success = clipboard_ctrl.paste_to_window(app_name)
        if success:
            msg = f"Pasted into {app_name}" if app_name else "Pasted"
            return CommandResult(True, msg)
        return CommandResult(False, "Paste failed", True, "Couldn't paste.")

    def _do_clipboard_clear(self) -> CommandResult:
        success = clipboard_ctrl.clear_clipboard()
        if success:
            return CommandResult(True, "Clipboard cleared")
        return CommandResult(False, "Clipboard clear failed", True, "Couldn't clear the clipboard.")

    def _do_read_screen(self, question: str, topic: str = "") -> CommandResult:
        import time as _time
        # Only use last search query as context if it happened within 3 minutes
        # and the user didn't explicitly ask about the current screen (no topic given)
        recent_search = ""
        if not topic and self._last_search_query:
            age = _time.time() - self._last_search_time
            if age < 180:
                recent_search = self._last_search_query

        effective_topic = topic or recent_search

        # Reading search results: the same results as text are faster and more reliable than vision.
        if effective_topic:
            answer = self._web_answer(effective_topic)
            if answer:
                return CommandResult(True, f"Results read for: {effective_topic}", True, answer)

        answer = self.llm.read_screen(question, topic=effective_topic)
        if not answer:
            return CommandResult(False, "Screen capture unavailable", True,
                                 "I can't see the screen yet. Log out and back in once so GNOME loads my screen access.")
        return CommandResult(True, f"Screen read: {question[:50]}", True, answer)

    def _do_read_news(self, topic: str) -> CommandResult:
        import time as _time
        if not topic:
            topic = "world"

        _url, name = news_sources.resolve_news_source(topic)
        items = web_reader.news(topic, limit=8)
        if not items:
            return CommandResult(False, "No headlines fetched", True, "I couldn't reach the news feeds right now.")
        block = "\n".join(f"- {i.title}: {i.snippet}" for i in items)
        summary = self.llm.generate_response(
            f"Give me a spoken {name} news briefing: the 3 most important stories in 3 sentences.",
            "", length_hint="full", web_results=block)
        return CommandResult(True, f"News briefing: {name} ({len(items)} headlines)", True, summary)

    def _do_execute_protocol(self, name: str) -> CommandResult:
        if not name:
            self._pending_verb = "run"      # the next reply names it
            return CommandResult(False, "No protocol name given", True, "Which protocol should I run?")

        steps = protocol_manager.get(name)
        if steps is None:
            available = protocol_manager.list_protocols()
            hint = f"Available: {', '.join(available)}." if available else "You have no protocols saved yet."
            return CommandResult(False, f"Protocol not found: '{name}'", True, f"I don't have a protocol called {name}. {hint}")

        if name in self._protocol_stack:
            return CommandResult(False, f"Protocol '{name}' runs itself", True, f"The {name} protocol runs itself, so I stopped.")
        if not steps:
            return CommandResult(False, f"Protocol '{name}' is empty", True, f"The {name} protocol has no steps yet.")
        logger.info(f"Executing protocol '{name}' ({len(steps)} steps)")
        self._protocol_stack.append(name)
        try:
            return self._run_protocol_steps(name, steps)
        finally:
            self._protocol_stack.pop()

    def _run_protocol_steps(self, name: str, steps: list[dict]) -> CommandResult:
        for i, step in enumerate(steps, start=1):
            intent = {
                "action": step.get("action", "UNKNOWN"),
                "parameters": step.get("parameters", {}),
                "needs_response": False,
                "response_text": "",
            }
            result = self._dispatch(intent, name)
            if not result.success:
                return CommandResult(False, f"Protocol '{name}' failed at step {i}", True,
                                     f"Protocol {name} hit a problem at step {i}.")

        from core import context_graph as _cg
        _cg.update_mode(name)
        return CommandResult(True, f"Protocol executed: {name}", True, f"Protocol {name} complete.")

    def _create_protocol(self, req: dict) -> CommandResult:
        """
        Save a new protocol from {"name", "body", "refers"} (core/protocol_request.py).
        Asks for whatever is missing instead of guessing it.
        """
        from core import protocol_request, spell
        name, body = req["name"], req["body"]
        intents = req.get("intents") or []
        if not intents and body:
            intents = [{**i, "parameters": _fix_entity_typos(i["action"], i.get("parameters") or {})}
                       for i in protocol_request.build_steps(
                           body, lambda t: _try_local_match(t, self._patterns), self.llm.get_intents,
                           lambda a: bool(a) and apps.resolve(spell.fix_name(("app",), a)) is not None)]
            if not intents:
                self._pending_protocol = {**req, "body": ""}
                msg = f"I couldn't turn '{body}' into steps. What exactly should it do?"
                return CommandResult(False, msg, True, msg)
        elif not intents and req["refers"]:
            intents = self._last_intents
            if not intents:
                return CommandResult(False, "Nothing to save", True,
                                     "I don't have a recent command to save as a protocol. Tell me what it should do instead.")
        if not name:
            self._pending_protocol = {**req, "intents": intents}
            return CommandResult(True, "Awaiting protocol name", True, "What should I call the new protocol?")
        if not intents:
            self._pending_protocol = req
            return CommandResult(True, f"Awaiting steps for '{name}'", True,
                                 f"What should the {name} protocol do? For example: open discord and set volume to 40.")

        steps = protocol_manager.steps_from_intents(intents)
        if any(s["action"] == "EXECUTE_PROTOCOL" and s["parameters"].get("name") == name for s in steps):
            msg = f"The {name} protocol can't run itself. Tell me what it should do."
            self._pending_protocol = {"name": name, "body": "", "refers": False}
            return CommandResult(False, msg, True, msg)
        does = protocol_request.describe(steps)
        if protocol_manager.get(name) and not self._ask_confirmation(f"Replace your {name} protocol with: {does}?"):
            return CommandResult(False, f"Kept protocol '{name}'", True, f"Okay, I kept the {name} protocol as it was.")
        if not protocol_manager.save(name, steps):
            return CommandResult(False, f"Couldn't save protocol '{name}'", True, "There was a problem saving the protocol.")
        return CommandResult(True, f"Protocol saved: '{name}' ({does})", True, f"Got it. The {name} protocol will: {does}.")

    def _answer_protocol(self, req: dict, text: str) -> Optional[CommandResult]:
        """Reply to "what should I call it" / "what should it do". None if it is about something else."""
        from core import protocol_request
        again = protocol_request.parse(text)
        if again:
            return self._create_protocol(again)
        if re.match(r"^(?:what|who|why|how|when|where|list|delete|quit|exit)\b", text, re.IGNORECASE):
            return None
        if not req["name"]:
            name = protocol_request.name_only(text)
            return self._create_protocol({**req, "name": name}) if name else None
        body = re.sub(r"^(?:it\s+(?:should|will|must)|to|make\s+it)\s+", "", text, flags=re.IGNORECASE)
        return self._create_protocol({**req, "body": protocol_request._plain(body)})

    def _do_list_protocols(self) -> CommandResult:
        names = protocol_manager.list_protocols()
        if not names:
            return CommandResult(True, "No protocols saved", True, "You don't have any protocols saved yet.")
        listed = ", ".join(names)
        return CommandResult(True, f"Protocols: {listed}", True, f"Your protocols are: {listed}.")

    def _do_clear_startup(self) -> CommandResult:
        self.tracker.clear_startup_history()
        self._pending_suggestions = []
        return CommandResult(True, "Startup history cleared", True,
            "Done. I've wiped the startup routine. I'll learn a new one as you use NOVA.")

    def _handle_rich_parse(self, rich: dict, original_text: str) -> CommandResult:
        """
        Process the result of llm.rich_parse():
          - Execute extracted intents
          - Save context notes to session_memory + context_graph
          - Surface proactive suggestion as a pending yes/no
        """
        from core.session_memory import remember as _remember
        from core import context_graph as _cg

        # Save context notes async
        notes = rich.get("context_notes", [])
        if notes:
            import threading as _t
            def _save_notes():
                for note in notes:
                    if note and len(note) > 4:
                        _remember(note, memory_type="context")
                        hint = _cg.infer_focus_from_path(note)
                        if hint:
                            _cg.update_focus(hint)
            _t.Thread(target=_save_notes, daemon=True, name="rich-ctx-save").start()
            logger.debug(f"Rich parse: saved {len(notes)} context notes")

        # Execute intents
        intents = rich.get("intents", [])
        if not intents:
            # No explicit command — just context + possible suggestion
            pass
        else:
            results = []
            for intent in intents:
                action = intent.get("action", "UNKNOWN")
                if action not in ("UNKNOWN", "ANSWER"):
                    r = self._dispatch(intent, original_text)
                    results.append(r)
            if not results and not rich.get("suggestion"):
                # Fell through completely — let normal pipeline handle it
                return None  # caller will fall through to get_intents

        # Surface suggestion as a pending yes/no
        suggestion = rich.get("suggestion")
        if suggestion and suggestion.get("text") and suggestion.get("action"):
            sug_text = suggestion["text"]
            sug_action = suggestion["action"]
            sug_params = suggestion.get("params", {})

            # Store as a one-shot pending suggestion
            self._pending_rich_suggestion = {
                "action": sug_action,
                "parameters": sug_params,
                "needs_response": False,
                "response_text": "",
            }

            # Build combined response
            if intents and results:
                executed = ", ".join(i.get("action", "") for i in intents)
                speech = f"{sug_text}"
                msg = f"Rich parse: executed [{executed}], suggestion pending"
            else:
                speech = sug_text
                msg = f"Rich parse: suggestion pending — {sug_action}"

            logger.info(f"Rich parse suggestion: {sug_action} — '{sug_text[:60]}'")
            return CommandResult(True, msg, True, speech)

        # Intents executed, no suggestion
        if intents and results:
            last = results[-1]
            return CommandResult(last.success, f"Rich parse: {last.message}", last.needs_speech, last.speech_text)

        # Nothing actionable — fall through to normal pipeline
        return None

    def _do_session_memory(self, op: str, content: str) -> CommandResult:
        """Handle explicit cross-session memory commands."""
        from core import session_memory as sm
        op = op.lower().strip()

        if op in ("save", "remember", "add"):
            if not content:
                return CommandResult(False, "Nothing to remember", True, "What would you like me to remember, Sir?")
            mem_type = "preference" if any(
                w in content.lower() for w in ("prefer", "like", "always", "never", "want")
            ) else "fact"
            sm.remember(content, memory_type=mem_type)
            return CommandResult(True, f"Memory saved: {content[:60]}", True, f"Got it, Sir. I'll remember that.")

        elif op in ("forget", "delete", "remove"):
            if not content:
                return CommandResult(False, "Nothing specified to forget", True, "What should I forget, Sir?")
            removed = sm.forget_by_content(content)
            if removed:
                return CommandResult(True, f"Forgot {removed} memory entries matching '{content}'", True,
                                     f"Done. I've forgotten that, Sir.")
            return CommandResult(False, f"No memory found matching '{content}'", True,
                                 f"I don't have anything saved about '{content}', Sir.")

        elif op in ("list", "show", "what do you know", "what do you remember"):
            entries = sm.list_all()
            if not entries:
                return CommandResult(True, "No memories saved", True, "I don't have any persistent memories saved yet, Sir.")
            lines = [f"[{e['type']}] {e['content']}" for e in entries[:10]]
            summary = " | ".join(lines)
            spoken = f"I have {len(entries)} memories saved. The most relevant: {lines[0]}." if lines else "No memories yet."
            return CommandResult(True, f"Memories ({len(entries)}): {summary}", True, spoken)

        elif op in ("clear", "wipe", "reset all"):
            import os
            try:
                os.remove(sm._DATA_PATH)
            except Exception:
                pass
            return CommandResult(True, "All session memories cleared", True, "Done. I've wiped all persistent memories, Sir.")

        return CommandResult(False, f"Unknown memory op: {op}", True, "I didn't understand that memory command, Sir.")

    def _do_memory_op(self, store: str, op: str, target: str,
                      value: str = "", extra: dict = None) -> CommandResult:
        """
        Handle all MEMORY_OP intents — list/delete/edit/add across every store.

        For ops that need a second turn (e.g. "add step to X" without the step
        content), sets _pending_memory_edit and asks the user to provide the value.
        """
        extra = extra or {}
        op_norm = " ".join(op.lower().strip().split())
        store_norm = " ".join(store.lower().strip().split())

        # "add a new protocol" / "create protocol" with no name — ask for name first
        if store_norm in ("protocols", "protocol") and op_norm in ("add", "create", "new", "make") and not target:
            return self._create_protocol({"name": "", "body": "", "refers": False})

        # Ops that need a value but none was given — enter pending state
        needs_value_ops = {"add", "add step", "add a step", "rename",
                           "set", "update", "edit", "change", "add preference", "add pref"}
        if op_norm in needs_value_ops and not value:
            if self._pending_memory_edit:
                # Abandon the previous pending edit so the user isn't silently misrouted
                prev = self._pending_memory_edit
                logger.warning(f"Commander: abandoning pending_memory_edit ({prev['op']} on {prev['store']}) for new request")
                self._pending_memory_edit = None
                abandoned_msg = f"Heads up — I was still waiting on a value for '{prev['op']}' on {prev['store']}. Skipping that. "
            else:
                abandoned_msg = ""
            prompts = {
                "add step":    f"What step should I add to the '{target}' protocol? (e.g. OPEN_APP app=spotify)",
                "add a step":  f"What step should I add to the '{target}' protocol? (e.g. OPEN_APP app=spotify)",
                "add":         f"What should I add to {store} '{target}'?" if target else f"What should I add to {store}?",
                "rename":      f"What should I rename '{target}' to?",
                "set":         f"What should I set {target} to?",
                "update":      f"What's the new value for '{target}'?",
                "edit":        f"What should I change '{target}' to?",
                "change":      f"What should I change '{target}' to?",
                "add preference": "What preference should I add?",
                "add pref":       "What preference should I add?",
            }
            prompt = abandoned_msg + prompts.get(op_norm, f"What value should I use for this {op}?")
            self._pending_memory_edit = {"store": store, "op": op, "target": target, "extra": extra}
            return CommandResult(True, f"Awaiting value for {op} on {store}", True, prompt)

        # Route search-history clears/queries through dedicated handler
        if store in ("search", "search history", "searches"):
            if op in ("clear", "delete", "wipe"):
                search_history.clear()
                return CommandResult(True, "Search history cleared.", True, "Search history cleared.")
            return self._do_search_history_query(keyword=target, search_type=value)

        result_str = memory_manager.handle(store=store, op=op, target=target,
                                           value=value, extra=extra)
        return CommandResult(True, result_str, True, result_str)

    # ── Workspace handlers ────────────────────────────────────────────────────

    def _do_workspace_load(self, name: str) -> CommandResult:
        if not name:
            self._pending_verb = "load"     # the next reply names it
            return CommandResult(False, "No workspace name", True, "Which workspace should I load?")
        ok, msg = workspace_manager.launch_workspace(name)
        if not ok:
            return CommandResult(False, msg, True, msg)
        ws = workspace_manager.get_workspace(name)
        if not ws:
            return CommandResult(False, f"Workspace '{name}' is empty", True, f"Workspace '{name}' exists but has nothing in it.")

        opened = []
        for app in ws.get("apps", []):
            apps.open_app(app)
            opened.append(app)
        for folder in ws.get("folders", []):
            resolved = _resolve_folder_name(folder)
            if resolved and file_manager.open_folder(resolved):
                opened.append(folder)
        for url in ws.get("urls", []):
            match = quick_urls.fuzzy_lookup(url) if "." not in url else None
            browser.open_url(match[1] if match else url)
            opened.append(url)
        for path in ws.get("vscode", []):
            resolved = _resolve_folder_name(path)
            if resolved and apps.open_in_vscode(resolved):
                opened.append(f"vscode:{path}")

        label = ", ".join(opened) if opened else "nothing"
        speech = f"Workspace '{name}' loaded. Opened: {label}."
        return CommandResult(True, speech, True, speech)

    def _do_workspace_save(self, name: str, snapshot: bool = False) -> CommandResult:
        if not name:
            return CommandResult(False, "No workspace name", True, "What should I call this workspace?")
        if snapshot:
            ws = workspace_manager.snapshot_current(name)
            workspace_manager.save_workspace(
                name,
                apps=ws.get("apps", []),
                folders=ws.get("folders", []),
                urls=ws.get("urls", []),
                vscode=ws.get("vscode", []),
            )
            parts = []
            if ws.get("apps"):    parts.append(f"apps: {', '.join(ws['apps'])}")
            if ws.get("folders"): parts.append(f"folders: {', '.join(ws['folders'])}")
            if ws.get("urls"):    parts.append(f"pages: {', '.join(ws['urls'][:3])}")
            summary = "; ".join(parts) if parts else "nothing detected"
            speech = f"Saved current state as workspace '{name}'. Captured: {summary}."
        else:
            workspace_manager.save_workspace(name)
            speech = f"Created empty workspace '{name}'. Say 'add chrome to {name} workspace' to populate it."
        return CommandResult(True, speech, True, speech)

    def _do_workspace_op(self, op: str, name: str, item_type: str = "",
                         item: str = "", value: str = "") -> CommandResult:
        op = op.lower().strip()
        if op in ("list", "show all"):
            msg = workspace_manager.list_workspaces()
        elif op in ("show", "describe", "what's in"):
            msg = workspace_manager.show_workspace(name)
        elif op in ("delete", "remove"):
            msg = workspace_manager.delete_workspace(name)
        elif op == "rename":
            msg = workspace_manager.rename_workspace(name, value)
        elif op in ("add", "add item"):
            msg = workspace_manager.add_to_workspace(name, item_type or "app", item)
        elif op in ("remove item", "remove from"):
            msg = workspace_manager.remove_from_workspace(name, item_type or "app", item)
        else:
            msg = f"I don't know how to '{op}' a workspace."
        return CommandResult(True, msg, True, msg)

    # ── Quick URL handlers ────────────────────────────────────────────────────

    def _do_save_url(self, name: str, url: str) -> CommandResult:
        if not name or not url:
            return CommandResult(False, "Need both a name and a URL", True,
                                 "Tell me both a name and the URL. Like: 'save my dev server as localhost:3000'")
        existing = quick_urls.get_url(name)
        if existing:
            msg = f"I already have '{name}' saved as {existing}. Say 'yes' to overwrite with {url}, or 'no' to keep it."
            self._pending_overwrite_url = (name, url)
            return CommandResult(True, msg, True, msg)
        msg = quick_urls.save_url(name, url)
        return CommandResult(True, msg, True, msg)

    def _do_open_url_shortcut(self, name: str) -> CommandResult:
        """
        Smart resolver — tries in this order:
          1. learned_apps.json (previously discovered desktop app)
          2. APP_REGISTRY whitelist (known desktop apps)
          3. Filesystem search (find_app_exe — discovers new desktop apps)
          4. quick_urls.json (saved URL shortcuts)
          5. Built-in web service map (known services without a saved shortcut)
          6. Ask the user
        """
        if not name:
            return CommandResult(False, "No URL name", True, "Which saved URL should I open?")

        # Guard: if name is a full sentence, it was misrouted — reject immediately
        if len(name) > 60:
            logger.warning(f"_do_open_url_shortcut: name too long ({len(name)} chars) — likely misrouted full sentence")
            return CommandResult(False, f"Couldn't parse app/URL from: '{name[:40]}...'",
                                 True, "I didn't quite catch what to open, Sir. Could you be more specific?")

        # 1. Learned path (previously saved — app exe, shell: URI, or url:)
        learned_path = app_memory.lookup(name)
        if learned_path:
            from pathlib import Path as _Path
            import subprocess as _sp
            if learned_path.startswith("url:"):
                # Saved as a web URL from a previous web-fallback resolution
                url = learned_path[4:]
                browser.open_url(url)
                return CommandResult(True, f"Opened {name}: {url}", True, f"Opening {name}.")
            if learned_path.startswith("desktop:"):
                from system_control import desktop_entries as _de
                app = _de.all_apps().get(learned_path[8:])
                if app and _de.launch(app):
                    return CommandResult(True, f"Opened app: {name}", True, f"{name.capitalize()} opened.")
            if _Path(learned_path).exists():
                _sp.Popen([learned_path])
                return CommandResult(True, f"Opened app: {name}", True, f"{name.capitalize()} opened.")
            app_memory.forget(name)  # stale path — fall through

        # 2. APP_REGISTRY whitelist
        if apps.open_app(name):
            return CommandResult(True, f"Opened {name}", True, f"{name.capitalize()} opened.")

        # 3. Saved URL shortcut — check BEFORE filesystem search.
        #    "my github", "dev server", "localhost" are URLs not apps.
        #    Filesystem search is slow; URL lookup is instant.
        match = quick_urls.fuzzy_lookup(name)
        if match:
            _matched_name, url = match
            success = browser.open_url(url)
            search_history.record(url, "url")
            if success:
                return CommandResult(True, f"Opened {name}: {url}", True, f"Opening {name}.")

        # 3b. A known folder — "open nova", "open internship" (learned or XDG alias)
        place = location_memory.lookup(name) or (
            str(file_manager._LOCATION_ALIASES[name.lower()]) if name.lower() in file_manager._LOCATION_ALIASES else None)
        if place and file_manager.open_folder(place):
            self._last_folder_context = place
            return CommandResult(True, f"Opened folder: {place}", True, f"Opening {name}.")

        # 4. Filesystem search — discovers desktop/store apps not in whitelist.
        #    Only runs after URL lookup fails, so "my github" never reaches here.
        logger.info(f"Searching installed apps for: '{name}'")
        found_path = apps.find_app_exe(name)
        if found_path:
            from system_control import desktop_entries as _de
            try:
                app = _de.all_apps().get(found_path.removeprefix("desktop:"))
                if not (app and _de.launch(app)):
                    raise RuntimeError(f"launch failed for {found_path}")
                app_memory.remember(name, found_path)
                logger.info(f"Discovered and saved '{name}' → {found_path}")
                return CommandResult(
                    True, f"Opened {name}: {found_path}",
                    True, f"Found {name} and opened it, Sir. Saved for next time."
                )
            except Exception as e:
                logger.warning(f"Discovered exe launch failed: {e}")

        # 5. Built-in web service fallback — known services without a saved shortcut
        web_fallback = _WEB_SERVICE_MAP.get(" ".join(name.lower().split()))
        if web_fallback:
            success = browser.open_url(web_fallback)
            if success:
                # Save as a URL-type entry so next call skips the search entirely
                app_memory.remember(name, f"url:{web_fallback}")
                return CommandResult(
                    True, f"Opened {name} in browser: {web_fallback}",
                    True, f"No desktop app found for {name}, Sir. Opened the website instead."
                )

        # 6. Nothing found — offer browser search as fallback, or ask for path
        # Check if there's a plausible website for this name
        guessed_url = f"https://www.{name.lower().replace(' ', '')}.com"
        self._pending_app_url_choice = (name, guessed_url)
        return CommandResult(
            False, f"Couldn't find '{name}'",
            True, f"I couldn't find {name} as an installed app, Sir. "
                  f"Want me to open {name}.com in the browser, or do you have a local path?"
        )

    def _do_url_op(self, op: str, name: str = "", value: str = "") -> CommandResult:
        op = op.lower().strip()
        if op in ("list", "show", "all"):
            msg = quick_urls.list_urls()
        elif op in ("delete", "remove", "forget"):
            msg = quick_urls.delete_url(name)
        elif op in ("save", "add", "remember"):
            msg = quick_urls.save_url(name, value)
        else:
            msg = f"I don't know how to '{op}' a saved URL."
        return CommandResult(True, msg, True, msg)

    # ── Search history handler ────────────────────────────────────────────────

    def _do_search_history_query(self, keyword: str = "", search_type: str = "") -> CommandResult:
        if keyword == "__clear__":
            search_history.clear()
            msg = "Search history cleared."
        elif keyword:
            msg = search_history.find_by_keyword(keyword)
        else:
            msg = search_history.summarise_recent(10, search_type)
        return CommandResult(True, msg, True, msg)

    # ── Habits (learned routines) ─────────────────────────────────────────────

    def _habit_offer(self) -> str:
        """Text of a habit suggestion that fits right now, or "". Waits for yes/no."""
        from core import habits
        try:
            offer = habits.suggestion()
        except Exception as e:
            logger.warning(f"⚠️  habits unavailable: {e}")
            return ""
        if not offer:
            return ""
        habits.mark_offered(offer)
        self._pending_habit = offer
        return offer["text"]

    def _answer_habit(self, offer: dict, text: str) -> Optional[CommandResult]:
        """Reply to a habit offer. None if the user said something unrelated."""
        from core import habits
        yes = re.match(r"^(?:yes|yeah|yep|yup|sure|ok(?:ay)?|do\s+it|go\s+ahead|make\s+it|run\s+it)\b", text, re.IGNORECASE)
        no = re.match(r"^(?:no|nope|nah|not\s+now|skip|don'?t)\b", text, re.IGNORECASE)
        if not yes and not no:
            return None
        habits.answered(offer, bool(yes))
        if no:
            msg = "Okay, I'll drop it." if offer["kind"] == "create" else "Okay, not today."
            return CommandResult(True, msg, True, msg)
        if offer["kind"] == "run":
            return self._dispatch({"action": "EXECUTE_PROTOCOL", "parameters": {"name": offer["protocol"]}}, text)
        named = re.search(r"\b(?:call(?:ed)?|name(?:d)?)\s+(?:it\s+)?(.+?)[.!]*$", text, re.IGNORECASE)
        name = habits.accept(offer, named.group(1) if named else "")
        msg = (f"Done. I'll offer the {name} protocol around that time, or say 'run {name} protocol' whenever you like."
               if name else "I couldn't save that protocol, Sir.")
        return CommandResult(bool(name), msg, True, msg)

    def startup_message(self) -> str:
        """What NOVA says when it starts: greeting, any health problem, a habit offer."""
        from datetime import datetime
        from core import health
        hour = datetime.now().hour
        part = "morning" if 5 <= hour < 12 else "afternoon" if 12 <= hour < 17 else "evening"
        try:
            issues = [text for _, text in health.warnings(health.read())]
        except Exception as e:
            logger.warning(f"⚠️  health check failed: {e}")
            issues = []
        return " ".join([f"Good {part}, Sir.", *issues, self._habit_offer()]).strip()

    # ── App history (GNOME's journal) ─────────────────────────────────────────

    def _do_app_history(self, params: dict, original_text: str = "") -> CommandResult:
        """Answer questions about past apps, or reopen them ("the app from last night")."""
        from core import app_history as ah
        op, when, app = params.get("op", "list"), params.get("when", ""), params.get("app", "")
        if op != "open":
            msg = ah.answer(op, when, app)
            return CommandResult(True, msg, True, msg)

        data = ah.sessions()
        if when == "just closed":
            closed = [s for s in data if s.end is not None and s.seconds() >= ah.MIN_SESSION_S]
            found = [max(closed, key=lambda s: s.end)] if closed else []
        else:
            found = [s for s, _ in ah.select(when, data=data)]
        if not found:
            msg = ah.answer("list", when, data=data)
            return CommandResult(False, msg, True, msg)

        # Skip what is already running, and apps opened by another part of this command
        running = {s.app_id for s in data if s.end is None}
        others = " ".join(c for c in ah.clauses(original_text) if not ah.parse_query(c))
        if re.search(r"\b(?:vs\s*code|vscode)\b", others, re.IGNORECASE):
            running.add("com.microsoft.VSCode")
        missing = [s.app_id for s in found if s.app_id not in running]
        if not missing:
            msg = f"{ah._join([ah.label(s.app_id) for s in found[:4]])} {'is' if len(found) == 1 else 'are'} already open, Sir."
            return CommandResult(True, msg, True, msg)
        names = [ah.label(a) for a in missing[:6]]
        if len(missing) > 1 and not params.get("many"):
            self._pending_verb = "open"  # the next short reply ("discord") picks one
            msg = f"You had {ah._join(names)} open {when}. Which one, Sir?"
            return CommandResult(True, msg, True, msg)
        opened = [n for n, a in zip(names, missing) if apps.launch_id(a)]
        if not opened:
            return CommandResult(False, "Could not reopen", True, f"I couldn't open {ah._join(names)}, Sir.")
        return CommandResult(True, f"Opened {ah._join(opened)}")

    # ── Personality change handler ────────────────────────────────────────────

    def _do_personality_change(self, field: str, value: str) -> CommandResult:
        msg = memory_manager.apply_personality_change(field, value, llm=self.llm)
        return CommandResult(True, msg, True, msg)

    def _do_set_mode(self, mode: str) -> CommandResult:
        """Switch NOVA's routing mode via voice command."""
        valid = {"auto", "convo", "search", "research"}
        mode = mode.lower().strip()
        if mode not in valid:
            return CommandResult(False, f"Unknown mode: {mode}", True,
                f"Valid modes are: auto, convo, search, and research.")
        try:
            from hud.nova_hud import _load_hud_prefs, _save_hud_prefs, bus
            prefs = _load_hud_prefs()
            prefs["forced_mode"] = mode
            _save_hud_prefs(prefs)
            bus.mode_forced.emit(mode)
        except Exception:
            # HUD not running/ported yet — persist the mode directly
            import json as _json
            from pathlib import Path as _P
            f = DATA / "hud_prefs.json"
            try:
                prefs = _json.loads(f.read_text()) if f.exists() else {}
                prefs["forced_mode"] = mode
                f.write_text(_json.dumps(prefs, indent=2))
            except Exception as e:
                logger.warning(f"⚠️  Could not save mode: {e}")
        self._forced_mode = mode
        label = {"auto": "auto (smart routing)", "convo": "conversation", "search": "search", "research": "research"}[mode]
        msg = f"Switched to {label} mode."
        return CommandResult(True, msg, True, msg)

    def _do_write_file(self, path: str, content: str) -> CommandResult:
        """Write content to a file, creating parent directories as needed."""
        from pathlib import Path as _Path
        if not path:
            return CommandResult(False, "No file path", True, "What should I name the file?")
        try:
            p = _Path(path)
            # Resolve ~ and relative paths relative to user home
            if not p.is_absolute():
                p = _Path.home() / p
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(content, encoding="utf-8")
            display = file_manager.get_path_display(str(p))
            return CommandResult(True, str(p), True, f"Saved to {display}.")
        except Exception as e:
            logger.error(f"WRITE_FILE failed: {e}")
            return CommandResult(False, f"Write failed: {e}", True, "I couldn't write the file.")

    def _do_research(self, topic: str, depth: str = "standard") -> CommandResult:
        """
        Autonomous research, read as text (fast on a local model):
          1. the LLM plans 3 queries
          2. each query: web search, then read the best 1-2 result pages
          3. the LLM writes a report from the collected text
          4. saved to ~/research/<topic>.txt, with an offer to open it
        """
        from pathlib import Path as _Path
        if not topic:
            return CommandResult(False, "No topic", True, "What topic should I research?")

        from core import context_graph as _cg
        _thread_id = _cg.add_pending_thread(f"Research on: {topic}")
        logger.info(f"Research started: '{topic}'")
        plan = self.llm.plan_research(topic)
        collected: list[str] = []
        seen_urls: set[str] = set()
        for source in plan:
            query = source.get("query", topic)
            hint = source.get("source_hint", "results")
            results = web_reader.web_search(query, limit=6)
            if not results:
                continue
            collected.append(f"[Search results for: {query}]\n" +
                             "\n".join(f"- {r.title}: {r.snippet} ({r.url})" for r in results))
            picks = [r for r in results if "wikipedia.org" in r.url] if hint == "wikipedia" else []
            picks += [r for r in results if r not in picks]
            read = 0
            for r in picks:
                if read >= (0 if hint == "results" else 2) or r.url in seen_urls:
                    continue
                seen_urls.add(r.url)
                text = web_reader.fetch_text(r.url, max_chars=3000)
                if len(text) > 300:
                    collected.append(f"[Page: {r.title} — {r.url}]\n{text}")
                    read += 1

        if not collected:
            return CommandResult(False, "Research failed — no data captured", True,
                "I ran the searches but couldn't read any results. Try again in a moment.")

        report = self.llm.synthesise_research(topic, "\n\n".join(collected))
        safe_name = "".join(c if c.isalnum() or c in " _-" else "_" for c in topic).strip().replace(" ", "_")
        research_dir = _Path.home() / "research"
        research_dir.mkdir(exist_ok=True)
        out_path = research_dir / f"{safe_name}.txt"
        out_path.write_text(report, encoding="utf-8")

        display = file_manager.get_path_display(str(out_path))
        self._last_research_path = str(out_path)
        _cg.resolve_thread(_thread_id)
        title = (getattr(getattr(self.llm, "_user_profile", None), "title", None) or "sir")
        pages = len(seen_urls)
        speech = (f"Research complete, {title}. I read {pages} pages across {len(plan)} searches and saved "
                  f"the report to {display}. Want me to open it so you can review?")
        return CommandResult(True, str(out_path), True, speech)

    def _do_agentic_plan(self, goal: str) -> CommandResult:
        """
        Execute a multi-step agentic plan for the given goal.
        Asks LLM to decompose the goal into steps, then executes each one
        sequentially, feeding {prev_result} forward between steps.
        Max 6 steps; stops and surfaces failure immediately on any step error.
        """
        MAX_STEPS = 6
        context_str = self.context.get_context_string()
        steps = self.llm.create_plan(goal, context_str)

        if not steps or (len(steps) == 1 and steps[0]["action"] == "UNKNOWN"):
            return CommandResult(
                False, "Couldn't create a plan", True,
                "I couldn't figure out the steps for that."
            )

        logger.info(f"Agentic plan: {len(steps)} steps for goal: '{goal[:60]}'")
        prev_result_msg = ""

        for i, step in enumerate(steps[:MAX_STEPS], start=1):
            # Substitute {prev_result} and {clipboard} placeholders in parameters
            params = step.get("parameters", {})
            filled_params = {}
            for k, v in params.items():
                if isinstance(v, str):
                    v = v.replace("{prev_result}", prev_result_msg)
                    v = v.replace("{clipboard}", clipboard_ctrl.read_clipboard())
                filled_params[k] = v
            step = dict(step)
            step["parameters"] = filled_params

            logger.debug(f"Plan step {i}/{len(steps)}: {step['action']} {filled_params}")

            result = self._dispatch(step, goal)
            prev_result_msg = result.message

            if not result.success:
                msg = f"Plan failed at step {i} ({step['action']}): {result.message}"
                speech = f"I got stuck at step {i}. {result.speech_text or result.message}"
                return CommandResult(False, msg, True, speech)

        total = min(len(steps), MAX_STEPS)
        final_msg = f"Completed {total}-step plan: {goal[:60]}"
        # If the last step produced a verbal answer (e.g. READ_SCREEN or ANSWER), surface it.
        # Otherwise fall back to a brief confirmation.
        final_speech = result.speech_text if (result.needs_speech and result.speech_text) else "Done."
        return CommandResult(True, final_msg, True, final_speech)

    def _ask_confirmation(self, prompt: str) -> bool:
        """
        Request confirmation for a destructive action.
        Delegates to confirm_callback if set, otherwise blocks the action.
        """
        if self.confirm_callback is None:
            logger.warning(f"No confirm_callback set, blocking destructive action: {prompt}")
            return False
        return self.confirm_callback(prompt)


# ── Window focus helper ───────────────────────────────────────────────────────

def _focus_window_by_title(title_fragment: str) -> bool:
    """Bring the first window whose title contains title_fragment to the front (GNOME, via computer-use-linux)."""
    return windows_control.focus_window_by_title(title_fragment)


def _resolve_folder_name(name: str) -> str:
    """A saved folder name ("nova", "games") or a path -> an existing absolute path, or ""."""
    from pathlib import Path as _P
    candidate = location_memory.lookup(name) or file_manager.windows_to_linux(name)
    p = _P(candidate).expanduser()
    if p.is_absolute() and p.exists():
        return str(p)
    found = file_manager.find_folder(name)
    return str(found) if found else ""


def _first_youtube_video(query: str) -> str:
    """URL of the first video in YouTube's search results, or "" if it can't be read."""
    import urllib.parse as _up
    import requests as _rq
    try:
        r = _rq.get("https://www.youtube.com/results", params={"search_query": query}, timeout=8,
                    headers={"User-Agent": "Mozilla/5.0 (X11; Linux x86_64; rv:140.0) Gecko/20100101 Firefox/140.0",
                             "Accept-Language": "en-US,en;q=0.9"})
        m = re.search(r'"videoId":"([A-Za-z0-9_-]{11})"', r.text)
        return f"https://www.youtube.com/watch?v={m.group(1)}" if m else ""
    except Exception as e:
        logger.warning(f"⚠️  YouTube lookup failed: {e}")
        return ""


def _auto_update_location_after_move(src: str, dst: str) -> None:
    """
    After a successful MOVE_FILE, check if the moved item was in location_memory.
    If so, compute the new path and silently update memory.
    e.g. src="C:/projects/internship", dst="C:/Users/user/Desktop"
         → internship is now at C:/Users/user/Desktop/internship
    """
    from pathlib import Path as _Path
    try:
        src_path = _Path(src)
        dst_path = _Path(dst)
        folder_name = src_path.name
        # The item lands at dst/folder_name after a move into a directory
        new_path = dst_path / folder_name if dst_path.is_dir() else dst_path
        # Check every learned location to see if any matches the src
        data = location_memory._load()  # type: ignore[attr-defined]
        updated = False
        for key, stored_path in list(data.items()):
            if _Path(stored_path).resolve() == src_path.resolve():
                location_memory.remember(key, str(new_path))
                logger.info(f"Auto-updated memory: '{key}' → {new_path}")
                updated = True
        if not updated:
            # Also try matching by folder name alone
            key_guess = " ".join(folder_name.lower().split())
            if location_memory.lookup(key_guess):
                location_memory.remember(key_guess, str(new_path))
                logger.info(f"Auto-updated memory by name: '{key_guess}' → {new_path}")
    except Exception as e:
        logger.warning(f"Auto-update location after move failed: {e}")


# ── Local pattern matching ────────────────────────────────────────────────────

# Each entry: (compiled_regex, action, param_extractor_fn)
# param_extractor receives the re.Match object and returns a params dict
_PatternEntry = tuple

# Built-in web fallback — if no desktop app and no saved shortcut found,
# open the known website for these services automatically
_WEB_SERVICE_MAP: dict[str, str] = {
    "chatgpt":        "https://chat.openai.com",
    "claude":         "https://claude.ai",
    "gemini":         "https://gemini.google.com",
    "perplexity":     "https://www.perplexity.ai",
    "notion":         "https://www.notion.so",
    "github":         "https://github.com",
    "gmail":          "https://mail.google.com",
    "google drive":   "https://drive.google.com",
    "drive":          "https://drive.google.com",
    "youtube":        "https://www.youtube.com",
    "twitter":        "https://twitter.com",
    "x":              "https://twitter.com",
    "instagram":      "https://www.instagram.com",
    "reddit":         "https://www.reddit.com",
    "linkedin":       "https://www.linkedin.com",
    "spotify":        "https://open.spotify.com",
    "figma":          "https://www.figma.com",
    "vercel":         "https://vercel.com/dashboard",
    "netlify":        "https://app.netlify.com",
    "stackoverflow":  "https://stackoverflow.com",
    "google":         "https://www.google.com",
    "calendar":       "https://calendar.google.com",
    "google calendar":"https://calendar.google.com",
    "meet":           "https://meet.google.com",
    "google meet":    "https://meet.google.com",
    "whatsapp":       "https://web.whatsapp.com",
    "discord":        "https://discord.com/app",
    "twitch":         "https://www.twitch.tv",
}


# Which parameter of an action names something NOVA knows, and of what kind
_ENTITY_PARAMS = {
    "OPEN_APP": ("app", ("app",)),
    "CLOSE_APP": ("app", ("app",)),
    "OPEN_URL_SHORTCUT": ("name", ("app", "url", "place")),
    "OPEN_FOLDER": ("path", ("place",)),
    "FIND_FOLDER": ("name", ("place",)),
    "OPEN_IN_VSCODE": ("path", ("place",)),
    "LIST_FILES": ("directory", ("place",)),
    "EXECUTE_PROTOCOL": ("name", ("protocol",)),
    "WORKSPACE_LOAD": ("name", ("workspace",)),
}


def _fix_entity_typos(action: str, params: dict) -> dict:
    """Snap a misspelled app/folder/protocol/workspace name to a known one."""
    if action == "OPEN_YOUTUBE" and isinstance(params.get("query"), str):
        # "play lofi on youtbe" — drop a (misspelled) trailing "on youtube"
        m = re.search(r"\s+(?:on|in|from)\s+(\w+)\s*$", params["query"], re.IGNORECASE)
        if m:
            from core import spell
            if m.group(1).lower() == "youtube" or spell.closest(m.group(1), ["youtube"]):
                params = {**params, "query": params["query"][:m.start()].strip()}
    key = {"WORKSPACE_LOAD": "name", "WORKSPACE_OP": "name", "EXECUTE_PROTOCOL": "name", "CLOSE_APP": "app", "OPEN_APP": "app"}.get(action)
    if key and isinstance(params.get(key), str):    # "load the gaming workspace", "close the browser"
        params = {**params, key: re.sub(r"^(?:the|my)\s+(?=\S)", "", params[key].strip(), flags=re.IGNORECASE)}
    spec = _ENTITY_PARAMS.get(action)
    if not spec or not isinstance(params.get(spec[0]), str) or not params[spec[0]].strip():
        return params
    from core import spell
    try:
        fixed = spell.fix_name(spec[1], params[spec[0]])
    except Exception as e:
        logger.debug(f"typo fix skipped: {e}")
        return params
    return params if fixed == params[spec[0]] else {**params, spec[0]: fixed}


# Words that only join a command to the one before it
_LEAD_IN = re.compile(r"^(?:(?:and|also|then|next|now|plus|after\s+that|oh)[\s,]+)+(?=(?:delete|remove|erase|open|close|launch|"
                      r"start|run|load|move|rename|copy|save|add|create|make|set|play|show|list|find|search|take|lock|turn|mute|"
                      r"minimi[sz]e|get\s+rid)\b)", re.IGNORECASE)
# Orders to change something on this laptop. A chat reply to one of these is never a result.
_ORDER = re.compile(r"^(?:delete|remove|erase|get\s+rid\s+of|open|close|launch|move|rename|install|uninstall|kill|quit|"
                    r"save|add|clear|empty|lock|minimi[sz]e|(?:turn|switch|shut)\s+(?:\w+\s+)*(?:on|off|down))\b", re.IGNORECASE)

_PURE_GREETING = re.compile(r"^(?:hi+|hey+|hello+|yo|howdy|good\s+(?:morning|evening|afternoon))(?:\s+(?:there|nova|again))*[\s.!,]*$",
                            re.IGNORECASE)


def _day_greeting() -> str:
    """Good morning / afternoon / evening by the laptop's clock."""
    from datetime import datetime
    hour = datetime.now().hour
    return "Good morning" if 5 <= hour < 12 else "Good afternoon" if 12 <= hour < 17 else "Good evening"


def _is_known_name(name: str) -> bool:
    """An app, place, saved link, protocol or workspace NOVA knows (small typos allowed)."""
    from core import spell
    kinds = ("app", "place", "url", "protocol", "workspace")
    fixed = spell.fix_name(kinds, name).lower()
    return any(fixed in spell.vocab(k) for k in kinds) or apps.resolve(fixed) is not None


def _delete_several(text: str, topic: str) -> list[str]:
    """"delete chill and gaming" about workspaces or protocols → one order for each. [] otherwise."""
    m = re.match(r"^(?:delete|remove|get\s+rid\s+of)\s+(.+?)(?:\s+(protocol|workspace)s?)?[.!]*$", text, re.IGNORECASE)
    names = followup.names(m.group(1)) if m else []
    kind = (m.group(2) or topic).lower() if m else ""
    if len(names) < 2 or kind not in ("protocol", "workspace"):
        return []
    orders = [f"delete {re.sub(r' (?:protocol|workspace)s?$', '', n, flags=re.IGNORECASE)} {kind}" for n in names]
    return orders if all(_delete_routine(o, kind) for o in orders) else []


def _delete_routine(text: str, topic: str) -> Optional[dict]:
    """
    "delete the internship workspace", "delete workspace internship", or just "delete
    internship" after talking about workspaces. Without either hint the name may be a
    file or folder, so None. The safety gate asks before anything is deleted.
    """
    m = re.match(r"^(?:delete|remove|get\s+rid\s+of)\s+(?:my\s+|the\s+)*(?:(protocol|workspace)\s+(?:called\s+|named\s+)?)?"
                 r"(?:my\s+|the\s+)?([\w'\- ]+?)(?:\s+(protocol|workspace|one))?[.!]*$", text, re.IGNORECASE)
    if not m:
        return None
    from core import spell
    known = {"protocol": set(protocol_manager.list_protocols()), "workspace": set(workspace_manager._load())}
    kind = next((k.lower() for k in (m.group(1), m.group(3)) if k and k.lower() in known), "")
    explicit = bool(kind)
    kind = kind or topic
    if kind not in known:
        return None
    said = m.group(2).lower()
    name = said if said in known[kind] else spell.fix_name((kind,), said)
    if name not in known[kind] and not explicit:        # talked about protocols, but only a workspace has this name
        kind = "protocol" if kind == "workspace" else "workspace"
        name = said if said in known[kind] else spell.fix_name((kind,), said)
    if name not in known[kind]:
        return None
    action, params = ("WORKSPACE_OP", {"op": "delete", "name": name}) if kind == "workspace" else \
        ("MEMORY_OP", {"store": "protocols", "op": "delete", "target": name, "value": "", "extra": {}})
    return {"action": action, "parameters": params, "needs_response": False, "response_text": ""}


def _named_routine(text: str, topic: str) -> Optional[dict]:
    """
    "run work" → the saved protocol or workspace with that name. If both exist, the
    kind talked about last wins, then the verb: "run" a protocol, "load" a workspace.
    """
    m = re.match(r"^(run|activate|execute|do|start|launch|load)\s+(?:my\s+|the\s+)?([\w'\- ]+?)(?:\s+one)?[.!]*$", text, re.IGNORECASE)
    if not m:
        return None
    from core import spell
    verb, said = m.group(1).lower(), m.group(2).lower()
    protocols, workspaces = set(protocol_manager.list_protocols()), set(workspace_manager._load())
    name = said if said in protocols | workspaces else spell.fix_name(("protocol", "workspace"), said)
    kinds = [k for k, names in (("protocol", protocols), ("workspace", workspaces)) if name in names]
    if not kinds or (verb in ("start", "launch") and apps.resolve(name)):
        return None
    kind = kinds[0]
    if len(kinds) == 2:
        kind = topic if topic in kinds else ("workspace" if verb == "load" else "protocol")
    return {"action": "EXECUTE_PROTOCOL" if kind == "protocol" else "WORKSPACE_LOAD", "parameters": {"name": name},
            "needs_response": False, "response_text": ""}


_FOLDER_ACTIONS = {"OPEN_FOLDER": "path", "OPEN_IN_VSCODE": "path", "FIND_FOLDER": "name"}


def _salvage_params(action: str, params: dict, text: str) -> dict:
    """
    The small brain sometimes picks the right action but drops the name.
    Recover it from the user's words: "open my nova folder real quick" → "nova";
    "the folder I was working in" → the project NOVA last saw you working on.
    """
    t = text or ""
    named = {"WORKSPACE_LOAD": (r"\b(?:my\s+|the\s+)?([\w\-]+)\s+(?:workspace|setup)\b",
                                r"\b(?:workspace|setup)\s+([\w\-]+)"),
             "EXECUTE_PROTOCOL": (r"\b(?:my\s+|the\s+)?([\w\-]+)\s+protocol\b",
                                  r"\bprotocol\s+([\w\-]+)")}
    if action in named and not str(params.get("name", "")).strip():
        stop = ("my", "the", "a", "this", "that", "run", "load", "open", "start", "execute", "launch")
        words = [w for alt in named[action] for m in re.finditer(alt, t, re.I)
                 for w in m.groups() if w]
        word = next((w for w in words if w.lower() not in stop), None)
        if word:
            logger.info(f"🧩 '{action}' had no name; recovered '{word}' from the command")
            return {**params, "name": word}
        return params
    key = _FOLDER_ACTIONS.get(action)
    if not key or (isinstance(params.get(key), str) and params[key].strip()):
        return params
    if re.search(r"\b(?:was|been|were)\s+working\s+(?:in|on)\b|\b(?:last|recent|previous)\s+(?:folder|project)\b|"
                 r"\bmy\s+(?:current\s+)?project\b", t, re.I):
        try:
            from core import context_graph as _cg
            focus = _cg.get_current_focus()
            name = file_manager.windows_to_linux(focus.get("path", "")) or focus.get("project", "")
            from pathlib import Path as _P
            if name and not _P(name).exists():
                name = focus.get("project", "")
            if name:
                logger.info(f"🧩 '{action}' had no {key}; using current focus '{name}'")
                return {**params, key: name}
        except Exception as e:
            logger.debug(f"focus lookup failed: {e}")
    m = re.search(r"\b(?:my|the|our)\s+([\w\- ]{1,40}?)\s+(?:folder|directory|dir|project)\b", t, re.I) \
        or re.search(r"\b(?:open|show|find|locate)\s+([\w\-]{2,40})\s+(?:folder|directory)\b", t, re.I)
    if m and m.group(1).lower() not in ("the", "a", "that", "this", "which"):
        logger.info(f"🧩 '{action}' had no {key}; recovered '{m.group(1)}' from the command")
        return {**params, key: m.group(1).strip()}
    return params


def _place_path(path: str) -> str:
    """
    "old_stuff in downloads" → "<Downloads>/old_stuff", "reports on the desktop" →
    "<Desktop>/reports". Only rewrites when the tail is a known place (XDG alias or
    learned location); anything else is returned unchanged.
    """
    m = re.match(r"^(.+?)\s+(?:in|on|inside|within|under|at)\s+(?:the\s+|my\s+)?(.+?)(?:\s+folder)?$",
                 path.strip(), re.IGNORECASE)
    if not m or "/" in m.group(1):
        return path
    name, place = m.group(1).strip(), m.group(2).strip().lower()
    base = file_manager._LOCATION_ALIASES.get(place) or location_memory.lookup(place)
    from pathlib import Path as _P
    return str(_P(base) / name) if base else path


def _load_forced_mode() -> str:
    """Routing mode saved by SET_MODE (used when no HUD is attached)."""
    import json as _json
    from pathlib import Path as _P
    f = DATA / "hud_prefs.json"
    try:
        mode = _json.loads(f.read_text()).get("forced_mode", "auto") if f.exists() else "auto"
    except Exception:
        mode = "auto"
    return mode if mode in ("auto", "convo", "search", "research") else "auto"


def _build_patterns() -> list[_PatternEntry]:
    """Build and compile all local regex patterns at startup."""

    known_apps = (
        r"chrome|google chrome|notepad|calculator|calc|explorer|file explorer|"
        r"vs code|vscode|visual studio code|spotify|word|excel|powerpoint|paint|"
        r"cmd|command prompt|powershell|task manager|discord|steam|vlc|snipping tool|settings|whatsapp|whats app"
    )

    patterns = []

    def add(pattern: str, action: str, extractor):
        patterns.append((re.compile(pattern, re.IGNORECASE), action, extractor))

    # Mode switches first — "research"/"search" patterns below would swallow them
    add(
        r"^(?:switch\s+to|enable|set|turn\s+on|use|go\s+to|activate)\s+(?:the\s+)?"
        r"(auto|convo|conversation|search|research)\s+mode$",
        "SET_MODE",
        lambda m: {"mode": m.group(1).strip().replace("conversation", "convo")},
    )

    # Dismissal / end-session — MUST be first so "stop" doesn't get swallowed by CLOSE_APP
    add(
        r"^(okay\s+|ok\s+|no\s+)?(thanks|thank\s+you|bye|goodbye|cya|see\s+you|"
        r"that.?s\s+all|done|stop(\s+listening)?|go\s+to\s+sleep|"
        r"standby|sleep|goodnight)[\W]*$",
        "END_SESSION",
        lambda m: {},
    )

    # Open folder — aliases first (desktop/documents/etc), then any named folder
    # Must be before OPEN_APP and OPEN_URL_SHORTCUT so "open games folder" isn't swallowed
    add(
        r"(?:can\s+you\s+)?(?:open|show|go\s+to|navigate\s+to)\s+"
        r"(?:my\s+)?(desktop|documents|downloads|pictures|music|videos|home)"
        r"(?:\s+folder)?[\W]*$",
        "OPEN_FOLDER",
        lambda m: {"path": m.group(1).strip().lower()},
    )
    # Open any named folder — "open games folder", "can you open my games folder"
    add(
        r"(?:can\s+you\s+)?(?:open|show|go\s+to|navigate\s+to)\s+"
        r"(?:my\s+)?(.+?)\s+folder[\W]*$",
        "OPEN_FOLDER",
        lambda m: {"path": m.group(1).strip().lower()},
    )
    # Open app — "open chrome", "launch notepad", "start spotify"
    # \b word boundaries prevent "excel" matching inside "excelbot"
    add(
        rf"(?:open|launch|start|run)\s+\b({known_apps})\b",
        "OPEN_APP",
        lambda m: {"app": m.group(1).strip().lower()},
    )

    # Close app — "close chrome", "quit spotify", "exit notepad", "close files"
    add(
        rf"(?:close|quit|exit|kill|stop)\s+\b({known_apps})\b",
        "CLOSE_APP",
        lambda m: {"app": m.group(1).strip().lower()},
    )
    # Close any app by name — catches "close files", "close file explorer", "close docker"
    add(
        r"^(?:close|quit|exit|kill|stop)\s+(.+)$",
        "CLOSE_APP",
        lambda m: {"app": m.group(1).strip().lower()},
    )

    # Play on YouTube — "play could you be loved on youtube", "play some lo-fi"
    add(
        r"play\s+(.+?)\s+on\s+youtube",
        "OPEN_YOUTUBE",
        lambda m: {"query": m.group(1).strip()},
    )
    add(
        r"^play\s+(.+)",
        "OPEN_YOUTUBE",
        lambda m: {"query": m.group(1).strip()},
    )

    # YouTube with query — "youtube cats", "open youtube and search cats"
    add(
        r"(?:open\s+)?youtube\s+(?:and\s+search\s+(?:for\s+)?|search\s+(?:for\s+)?)?(.+)",
        "OPEN_YOUTUBE",
        lambda m: {"query": m.group(1).strip()},
    )

    # YouTube homepage — "open youtube"
    add(
        r"(?:open|go\s+to)\s+youtube$",
        "OPEN_YOUTUBE",
        lambda m: {"query": ""},
    )

    # Image search — "search images of cats", "show me images of X", "google images X"
    # Must be before SEARCH_GOOGLE so "search images of X" doesn't hit the generic pattern
    add(
        r"(?:search(?:\s+for)?|show(?:\s+me)?|google|find|open)\s+"
        r"(?:images?|pictures?|photos?)\s+(?:of\s+|for\s+)?(.+)",
        "SEARCH_IMAGES",
        lambda m: {"query": m.group(1).strip()},
    )
    add(
        r"google\s+images?\s+(.+)",
        "SEARCH_IMAGES",
        lambda m: {"query": m.group(1).strip()},
    )

    # Open in VS Code — "open nova in vscode", "open X folder in vs code"
    add(
        r"(?:open|launch)\s+(.+?)\s+(?:in|with|using)\s+(?:vs\s*code|vscode|code)",
        "OPEN_IN_VSCODE",
        lambda m: {"path": m.group(1).strip().lower()},
    )

    # ── Search history — MUST be before SEARCH_GOOGLE so "search history" isn't swallowed ──
    add(
        r"(?:what(?:\s+did|\s+have)\s+I\s+(?:last\s+)?search(?:ed|ing)?(?:\s+for)?|"
        r"(?:read|show|display)\s+(?:my\s+)?(?:recent\s+)?search(?:\s+history)?|"
        r"(?:my\s+)?(?:recent\s+)?search\s+history|"
        r"what\s+was\s+(?:my\s+)?last\s+search)",
        "SEARCH_HISTORY_QUERY",
        lambda m: {"keyword": "", "search_type": ""},
    )
    add(
        r"(?:show\s+(?:my\s+)?|what(?:'s|\s+is)\s+(?:my\s+)?|recent\s+)"
        r"(youtube|google|image)\s+(?:search\s+)?history",
        "SEARCH_HISTORY_QUERY",
        lambda m: {"keyword": "", "search_type": m.group(1).strip().lower()},
    )
    add(
        r"(?:find|what\s+was)\s+(?:that\s+)?(.+?)\s+(?:I\s+searched|thing\s+I\s+(?:searched|looked\s+up))",
        "SEARCH_HISTORY_QUERY",
        lambda m: {"keyword": m.group(1).strip(), "search_type": ""},
    )
    add(
        r"^clear\s+(?:my\s+)?search\s+history$",
        "SEARCH_HISTORY_QUERY",
        lambda m: {"keyword": "__clear__", "search_type": ""},
    )

    # Research — before SEARCH_GOOGLE so "research X" isn't swallowed by Gemini
    add(
        r"(?!.*\b(?:auto|convo|conversation|search|research)\s+mode\s*$)"
        r"(?:can\s+you\s+)?(?:research|look\s+into|find\s+(?:out\s+)?(?:everything\s+)?about|"
        r"do\s+(?:some\s+)?research\s+on|investigate|study|gather\s+(?:info|information|data)\s+(?:on|about))"
        r"\s+(?:on\s+|about\s+|into\s+|for\s+)?"
        # Topic ends at any of these clause boundaries (all optional so bare topics still match):
        # - "i have/want/need/am/was", "for my/a", "it's for", "related to it/my"
        # - "my X has/wants/asked" (professor, sir, boss etc. following the topic)
        # - "and save/write/store", "have a usecase", "plan to use"
        r"(.+?)(?:\s*[,.]?\s*(?:"
        r"i\s+(?:have|want|need|am|was|wanna)|"
        r"for\s+(?:my|a)|"
        r"it(?:'?s|\s+is)\s+for|"
        r"related\s+to\s+(?:it|my)|"
        r"and\s+(?:save|write|store)|"
        r"(?:i\s+)?(?:have\s+a\s+use\s*case|plan\s+to\s+use)|"
        r"my\s+\w+\s+(?:has|have|wants?|asked|needs?|told|said)"  # "my sir has asked", "my professor wants"
        r")\s+.*)?$",
        "RESEARCH",
        lambda m: {"topic": m.group(1).strip().rstrip(","), "depth": "standard"},
    )

    # Google search — "search for Python tutorials", "google cats"
    add(
        r"(?:search(?:\s+(?:google|for|the\s+web))?(?:\s+for)?|google)\s+(.+)",
        "SEARCH_GOOGLE",
        lambda m: {"query": m.group(1).strip()},
    )

    # Volume — "set volume to 50", "volume 70", "turn volume up to 80"
    add(
        r"(?:set\s+)?(?:the\s+)?vol(?:ume)?\s+(?:to\s+)?(\d+)(?:\s*%)?",
        "SET_VOLUME",
        lambda m: {"level": int(m.group(1))},
    )

    # Screenshot
    add(
        r"(?:take\s+(?:a\s+)?)?screenshot",
        "SCREENSHOT",
        lambda m: {},
    )

    # Lock
    add(
        r"lock(?:\s+(?:the\s+)?(?:computer|screen|pc|laptop))?",
        "LOCK",
        lambda m: {},
    )

    # Shutdown
    add(
        r"(?:shut\s*down|shutdown|power\s+off)(?:\s+(?:the\s+)?(?:computer|pc|laptop))?",
        "SHUTDOWN",
        lambda m: {},
    )

    # Restart / reboot
    add(
        r"(?:restart|reboot)(?:\s+(?:the\s+)?(?:computer|pc|laptop))?",
        "RESTART",
        lambda m: {},
    )

    # Minimize all
    add(
        r"(?:minimize\s+(?:all(?:\s+windows)?|desktop)|show\s+(?:all\s+windows|desktop))",
        "MINIMIZE_ALL",
        lambda m: {},
    )

    # Protocols — must be before ANSWER so "execute protocol X" doesn't fall through
    add(
        r"(?:execute|run|activate|launch|start)\s+(?:protocol\s+[\"']?(.+?)[\"']?|[\"']?(.+?)[\"']?\s+protocol)\s*$",
        "EXECUTE_PROTOCOL",
        lambda m: {"name": (m.group(1) or m.group(2)).strip().lower()},
    )
    add(
        r"(?:save|add|create|make)\s+(?:a\s+|that\s+as\s+a?\s*|this\s+as\s+a?\s*)?protocol\s+(?:called\s+|named\s+|for\s+)?[\"']?(.+?)[\"']?"
        r"(?:\s+for\s+(?:that|this|what\s+you\s+(?:just\s+)?did))?\s*$",
        "SAVE_PROTOCOL",
        lambda m: {"name": m.group(1).strip().lower()},
    )
    add(
        r"(?:list|show|display)\s+(?:my\s+)?protocols?"
        r"|what(?:'s|\s+are)\s+(?:my\s+)?protocols?",
        "LIST_PROTOCOLS",
        lambda m: {},
    )
    add(
        r"(?:clear|reset|wipe|forget|delete|remove)\s+(?:my\s+)?(?:startup\s+(?:routine|suggestion|pattern|habit)|workspace\s+suggestion|morning\s+routine)",
        "CLEAR_STARTUP",
        lambda m: {},
    )

    # Session memory — explicit save/forget/list commands
    # Must be before ANSWER so "remember that..." doesn't fall through to generic Q&A
    add(
        r"^(?:remember|note|save|store)\s+(?:that\s+|this[:\s]+)?"
        r"(?!.*\bworkspace\b)(?![\w\-]+\.[a-z]{2,}(?:/\S*)?\s+as\s)(?!https?://\S+\s+as\s)(.+)$",
        "SESSION_MEMORY",
        lambda m: {"op": "save", "content": m.group(1).strip()},
    )
    add(
        r"^(?:don'?t\s+forget\s+(?:that\s+)?|make\s+a\s+note\s+(?:that\s+)?)(.+)$",
        "SESSION_MEMORY",
        lambda m: {"op": "save", "content": m.group(1).strip()},
    )
    # Behavioural preferences — "from now on X", "always X", "never X", "I prefer X"
    # Must be before PERSONALITY_CHANGE which also catches these phrases
    add(
        r"^(?:from\s+now\s+on\s+|i\s+(?:prefer|want|like|need)\s+(?:you\s+to\s+)?|"
        r"always\s+|never\s+|i\s+don'?t\s+(?:want|like)\s+(?:you\s+to\s+)?)(.{8,120})$",
        "SESSION_MEMORY",
        lambda m: {"op": "save", "content": m.group(0).strip()},
    )
    add(
        # "forget X" is memory; "delete/remove" only when it names a memory/note
        r"^forget\s+(?!(?:the\s+|my\s+|this\s+)?(?:folder|file|directory)\b)"
        r"(?!.*\s(?:path|location|app|application|protocol|workspace|url)\s*$)"
        r"(?:that\s+)?(?:memory|note|fact|preference)?\s*[:\-]?\s*(.+)$"
        r"|^(?:delete|remove)\s+(?:the\s+|that\s+|this\s+|my\s+)?(?:memory|note|fact|preference)"
        r"\s*(?:about\s+|that\s+)?[:\-]?\s*(.+)$",
        "SESSION_MEMORY",
        lambda m: {"op": "forget", "content": (m.group(1) or m.group(2)).strip()},
    )
    add(
        r"^(?:what\s+do\s+you\s+(?:remember|know)(?:\s+about\s+me)?"
        r"|show\s+(?:my\s+)?(?:memories|saved\s+notes|what\s+you\s+know)"
        r"|list\s+(?:my\s+|all\s+)?memories"
        r"|what\s+(?:do\s+you\s+have\s+saved|have\s+you\s+(?:saved|remembered))"
        r"|what\s+do\s+you\s+know\s+about\s+me"
        r"|show\s+(?:all\s+|my\s+)?memories)\s*[?]?\s*$",
        "SESSION_MEMORY",
        lambda m: {"op": "list", "content": ""},
    )

    # News reader — must be before ANSWER to intercept "what's happening in tech" etc.
    # Pattern A: "what's/what is happening in/with/on X"
    add(
        r"what(?:'s|\s+is)\s+happening\s+(?:in|with|on|around)\s+(?:the\s+)?(.+)",
        "READ_NEWS",
        lambda m: {"topic": m.group(1).strip().lower()},
    )
    # Pattern B: "tell me the tech news", "any market news", "latest AI news", "get me the news"
    # Handles both: topic-before-noun ("tell me the tech news") and topic-after-noun ("news about AI")
    add(
        r"(?:tell\s+me\s+(?:the\s+)?|any\s+|(?:the\s+)?latest\s+|get\s+me\s+(?:the\s+)?)"
        r"(?:(\w+(?:\s+\w+)?)\s+)?"   # optional topic word(s) before noun
        r"(?:news|headlines?|updates?|stories?)"
        r"(?:\s+(?:about|on|in|from)\s+(.+))?",
        "READ_NEWS",
        lambda m: {"topic": (m.group(2) or m.group(1) or "world").strip().lower()},
    )
    # Pattern C: "what are the latest news/headlines [in/about X]"
    add(
        r"what(?:'s|\s+are)\s+(?:the\s+)?(?:latest\s+)?(?:news|headlines?|stories?)"
        r"(?:\s+(?:in|about|on)\s+(.+))?",
        "READ_NEWS",
        lambda m: {"topic": (m.group(1) or "world").strip().lower()},
    )

    # Screen reading — local match so Gemini intent-parse is skipped entirely (saves one API call)
    # Must be before the generic ANSWER pattern to intercept these phrases first.
    add(
        r"(?:"
        # "what's / whats / what is on my screen / page / display"
        r"what(?:'?s|\s+is)\s+(?:on\s+)?(?:my\s+)?(?:screen|page|display)|"
        # "read my/the screen/page"
        r"read\s+(?:my\s+|the\s+)?(?:screen|page)|"
        # "look at my screen / see my screen"
        r"(?:look\s+at|see|check)\s+(?:my\s+)?(?:screen|page|display)|"
        # "read my screen" / "scan my screen"
        r"(?:scan|analyse|analyze)\s+(?:my\s+)?(?:screen|page|display)|"
        # "summarize/summarise what you see / the screen / the page"
        r"summ?a(?:ri[sz]e|ry)\s+(?:what\s+you\s+see|(?:my\s+)?(?:screen|page|display)|the\s+(?:screen|page|results?))|"
        # "what does it say"
        r"what\s+does\s+it\s+say|"
        # "tell me what you see"
        r"tell\s+me\s+what\s+you\s+(?:see|find)|"
        # "what are the results / findings"
        r"what\s+are\s+the\s+(?:results?|findings?)|"
        # "tell me the commands/steps/options/details/results/findings"
        r"tell\s+me\s+(?:all\s+)?(?:the\s+)?(?:commands?|steps?|options?|details?|results?|findings?)|"
        # "describe what's / whats on screen / the screen"
        r"describe\s+(?:what(?:'?s|\s+is)\s+(?:on\s+)?(?:the\s+)?(?:screen|page|display)|(?:my\s+)?(?:screen|page|display))|"
        # "what can you see"
        r"what\s+can\s+you\s+see|"
        # "show me what's / whats on the screen"
        r"show\s+me\s+what(?:'?s|\s+is)\s+(?:on\s+)?(?:the\s+|my\s+)?(?:screen|page|display)|"
        # "explain what's / whats on the screen/page"
        r"explain\s+(?:what(?:'?s|\s+is)\s+(?:on\s+)?(?:the\s+)?(?:screen|page|display)|(?:my\s+)?(?:screen|page))"
        r")",
        "READ_SCREEN",
        lambda m: {"question": "What do you see on the screen?"},
    )

    # ── Workspaces ────────────────────────────────────────────────────────────

    # "run X from workspaces" / "load X from workspaces" — more specific, must be first
    add(
        r"(?:load|run|open|launch)\s+(?:my\s+)?(.+?)\s+from\s+workspaces?",
        "WORKSPACE_LOAD",
        lambda m: {"name": m.group(1).strip()},
    )
    # Load workspace — "load my dev workspace", "open chill setup", "run gaming workspace"
    add(
        r"(?:load|open|launch|start|restore|activate|run)\s+(?:my\s+)?(.+?)\s+workspace",
        "WORKSPACE_LOAD",
        lambda m: {"name": m.group(1).strip()},
    )
    # Save snapshot — "save what I have open as dev", "save current state as morning"
    add(
        r"save\s+(?:what\s+I\s+have\s+open|current\s+state|this\s+state|what(?:'s|\s+is)\s+open)\s+"
        r"(?:as|as\s+my\s+)(.+?)(?:\s+workspace)?\s*$",
        "WORKSPACE_SAVE",
        lambda m: {"name": m.group(1).strip(), "snapshot": True},
    )
    # "save this setup as a workspace called study", "save current windows as workspace study"
    add(
        r"save\s+(?:this|the\s+current|current|my)\s*(?:setup|state|layout|windows|apps)?\s+as\s+"
        r"(?:a\s+|my\s+)?workspace\s+(?:called\s+|named\s+)?(.+?)\s*$",
        "WORKSPACE_SAVE",
        lambda m: {"name": m.group(1).strip(), "snapshot": True},
    )
    # Save/create workspace — "save this as my dev workspace", "create a chill workspace"
    add(
        r"(?:save\s+(?:this\s+as\s+(?:my\s+)?)?|create\s+(?:a\s+)?|make\s+(?:a\s+)?)(.+?)\s+workspace",
        "WORKSPACE_SAVE",
        lambda m: {"name": m.group(1).strip(), "snapshot": False},
    )
    # List workspaces — "list my workspaces", "what workspaces do I have"
    add(
        r"(?:list|show|display|what(?:\s+are|\s+'s))\s+(?:all\s+)?(?:my\s+)?workspaces?",
        "WORKSPACE_OP",
        lambda m: {"op": "list", "name": "", "item_type": "", "item": "", "value": ""},
    )
    # Show one workspace — "show my dev workspace", "what's in chill workspace"
    add(
        r"(?:show(?:\s+me)?|describe|what(?:'s|\s+is)\s+in)\s+(?:my\s+)?(.+?)\s+workspace",
        "WORKSPACE_OP",
        lambda m: {"op": "show", "name": m.group(1).strip(), "item_type": "", "item": "", "value": ""},
    )
    # Delete workspace
    add(
        r"(?:delete|remove)\s+(?:my\s+)?(.+?)\s+workspace",
        "WORKSPACE_OP",
        lambda m: {"op": "delete", "name": m.group(1).strip(), "item_type": "", "item": "", "value": ""},
    )
    # Add item to workspace — "add chrome to dev workspace", "add spotify to chill"
    add(
        r"add\s+(.+?)\s+to\s+(?:my\s+)?(.+?)\s+workspace",
        "WORKSPACE_OP",
        lambda m: {"op": "add", "name": m.group(2).strip(), "item_type": "app",
                   "item": m.group(1).strip(), "value": ""},
    )
    # Remove item from workspace
    add(
        r"remove\s+(.+?)\s+from\s+(?:my\s+)?(.+?)\s+workspace",
        "WORKSPACE_OP",
        lambda m: {"op": "remove item", "name": m.group(2).strip(), "item_type": "app",
                   "item": m.group(1).strip(), "value": ""},
    )

    # ── Quick URLs ────────────────────────────────────────────────────────────

    # Save URL — "remember my dev server is localhost:3000", "save github.com as my repo"
    add(
        r"(?:remember|save|note|keep\s+in\s+mind)\s+(?:that\s+)?(?:my\s+)?(.+?)\s+is\s+(?:at\s+|on\s+)?(https?://\S+|localhost\S*|[\w\-]+\.\w{2,}\S*)",
        "SAVE_URL",
        lambda m: {"name": m.group(1).strip(), "url": m.group(2).strip()},
    )
    add(
        r"save\s+(https?://\S+|localhost\S*|[\w\-]+\.\w{2,}\S*)\s+as\s+(?:my\s+)?(.+)",
        "SAVE_URL",
        lambda m: {"name": m.group(2).strip(), "url": m.group(1).strip()},
    )
    # List saved URLs
    add(
        r"(?:what\s+(?:urls?|sites?|links?)\s+do\s+I\s+have\s+saved|"
        r"(?:list|show)\s+(?:my\s+)?(?:saved\s+)?(?:urls?|sites?|links?|shortcuts?))",
        "URL_OP",
        lambda m: {"op": "list", "name": "", "value": ""},
    )
    # Delete saved URL
    add(
        r"(?:forget|delete|remove)\s+(?:my\s+)?(.+?)\s+(?:url|link|shortcut|site)",
        "URL_OP",
        lambda m: {"op": "delete", "name": m.group(1).strip(), "value": ""},
    )
    # Open a URL and search it — "open github.com and search X", "go to reddit.com and search X"
    # Must be before generic OPEN_URL so it intercepts compound commands
    add(
        r"(?:open|go\s+to|navigate\s+to)\s+"
        r"((?:https?://)?[\w\-]+\.[\w.\-/]+?)"
        r"\s+and\s+search\s+(?:for\s+)?[\"']?(.+?)[\"']?\s*$",
        "OPEN_URL_SEARCH",
        lambda m: {"url": m.group(1).strip(), "query": m.group(2).strip()},
    )

    # Open a file by name — "open resume.pdf", "open the notes.txt file"
    add(
        r"^(?:open|show|launch)\s+(?:the\s+|my\s+)?([^\s/]+\.(?:pdf|txt|md|docx?|xlsx?|pptx?|csv|json|"
        r"py|js|ts|html|png|jpe?g|gif|webp|svg|mp[34]|mkv|wav|flac|zip|odt|ods|epub))(?:\s+file)?\s*$",
        "OPEN_FILE",
        lambda m: {"path": m.group(1).strip()},
    )
    # Open saved URL by name — "open my dev server", "go to my github profile"
    # Strip trailing noise words (profile, page, site, url, link) that aren't part of the saved name
    add(
        r"(?:open|go\s+to|launch)\s+(my\s+.+?)(?:\s+(?:url|site|link|page|profile|account|dashboard))?\s*$",
        "OPEN_URL_SHORTCUT",
        lambda m: {"name": m.group(1).strip()},
    )
    add(
        r"(?:open|go\s+to|launch)\s+(?:the\s+)?(.+?)(?:\s+(?:url|site|link|page|profile|account|dashboard))?\s*$",
        "OPEN_URL_SHORTCUT",
        lambda m: {"name": m.group(1).strip()},
    )

    # ── Mode switching ────────────────────────────────────────────────────────
    # "switch to convo mode", "enable research mode", "set search mode", "auto mode"
    add(
        r"(?:switch\s+to|enable|set|turn\s+on|use|go\s+to|activate)\s+"
        r"(auto|convo|conversation|search|research)\s+mode",
        "SET_MODE",
        lambda m: {"mode": m.group(1).strip().replace("conversation", "convo")},
    )
    add(
        r"^(auto|convo|conversation|search|research)\s+mode$",
        "SET_MODE",
        lambda m: {"mode": m.group(1).strip().replace("conversation", "convo")},
    )
    add(
        r"(?:turn\s+off\s+(?:forced\s+)?mode|disable\s+(?:forced\s+)?mode|back\s+to\s+auto(?:\s+mode)?|reset\s+mode)",
        "SET_MODE",
        lambda m: {"mode": "auto"},
    )

    # ── Personality / tone changes ────────────────────────────────────────────
    # Must be before ANSWER so casual statements don't get answered as questions.

    # "stop calling me Sir", "call me Boss from now on", "don't use Sir"
    add(
        r"(?:stop\s+calling\s+me|(?:don'?t|do\s+not)\s+(?:call|address)\s+me\s+(?:as\s+)?|"
        r"call\s+me|address\s+me\s+as)\s+(\w+)",
        "PERSONALITY_CHANGE",
        lambda m: {"field": "title", "value": m.group(1).strip()},
    )
    # "change my title/name/role to X"  — already in MEMORY_OP patterns but also alias here
    # "be more concise", "be more casual", "always ask before X"
    add(
        r"(?:be\s+(?:more\s+|less\s+)?|always\s+|never\s+|stop\s+being\s+|from\s+now\s+on\s+)(.{5,60})",
        "PERSONALITY_CHANGE",
        lambda m: {"field": m.group(0).strip(), "value": ""},
    )

    # ── Casual location update statements ────────────────────────────────────
    # "I moved internship to desktop", "internship is now at C:/new", "keep X in mind"
    # Must be before MOVE_FILE patterns so they don't trigger a real file move.

    # "I moved X to Y / keep it in mind / update your memory"
    add(
        r"^i\s+(?:just\s+|have\s+|'ve\s+)?(?:moved|put|placed|transferred|relocated)\s+(?:my\s+|the\s+)?(.+?)\s+"
        r"(?:folder\s+)?(?:to|into|onto|on)\s+(?:the\s+|my\s+)?(.+?)(?:\s*[,.]?\s*(?:keep\s+(?:it\s+)?in\s+mind|"
        r"update\s+(?:your\s+)?(?:memory|database)|remember\s+(?:that|it)|note\s+(?:that|it)))?\s*$",
        "MEMORY_OP",
        lambda m: {"store": "locations", "op": "update",
                   "target": m.group(1).strip(), "value": m.group(2).strip(), "extra": {}},
    )
    # "X is now at / in Y", "X folder is now on desktop"
    add(
        r"(.+?)\s+(?:folder\s+)?is\s+now\s+(?:at|in|on|inside)\s+(.+)",
        "MEMORY_OP",
        lambda m: {"store": "locations", "op": "update",
                   "target": m.group(1).strip(), "value": m.group(2).strip(), "extra": {}},
    )
    # "update/change the X path/location to Y"
    add(
        r"(?:update|change|set)\s+(?:the\s+)?(.+?)\s+(?:path|location|folder|directory)\s+to\s+(.+)",
        "MEMORY_OP",
        lambda m: {"store": "locations", "op": "update",
                   "target": m.group(1).strip(), "value": m.group(2).strip(), "extra": {}},
    )

    # ── Memory queries & edits ────────────────────────────────────────────────
    # These must all be before ANSWER so they aren't routed to Gemini as general questions.

    # List all protocols — "what protocols do I have", "list my protocols"
    add(
        r"(?:list|show|display|what(?:'s|\s+are))\s+(?:all\s+)?(?:my\s+)?protocols?",
        "MEMORY_OP",
        lambda m: {"store": "protocols", "op": "list", "target": "", "value": "", "extra": {}},
    )
    # Show one protocol — "show me the work protocol", "what's in my rest protocol"
    add(
        r"(?:show(?:\s+me)?|describe|what(?:'s|\s+is)\s+(?:in\s+)?(?:my\s+)?)\s*(?:the\s+)?(.+?)\s+protocol",
        "MEMORY_OP",
        lambda m: {"store": "protocols", "op": "show", "target": m.group(1).strip(), "value": "", "extra": {}},
    )
    # Delete a protocol — "delete the rest protocol", "remove the work protocol"
    add(
        r"(?:delete|remove)\s+(?:the\s+)?(.+?)\s+protocol",
        "MEMORY_OP",
        lambda m: {"store": "protocols", "op": "delete", "target": m.group(1).strip(), "value": "", "extra": {}},
    )
    # Rename a protocol — "rename work protocol to focus"
    add(
        r"rename\s+(?:the\s+)?(.+?)\s+protocol\s+to\s+(.+)",
        "MEMORY_OP",
        lambda m: {"store": "protocols", "op": "rename", "target": m.group(1).strip(), "value": m.group(2).strip(), "extra": {}},
    )
    # Add step to protocol — "add a step to work protocol" / "add OPEN_APP app=spotify to rest"
    add(
        r"add\s+(?:a\s+)?step\s+to\s+(?:the\s+)?(.+?)\s+protocol(?:\s*[:\-]\s*(.+))?$",
        "MEMORY_OP",
        lambda m: {"store": "protocols", "op": "add step", "target": m.group(1).strip(),
                   "value": (m.group(2) or "").strip(), "extra": {}},
    )
    # Remove step from protocol — "remove step 2 from rest protocol"
    add(
        r"remove\s+step\s+(\d+)\s+from\s+(?:the\s+)?(.+?)\s+protocol",
        "MEMORY_OP",
        lambda m: {"store": "protocols", "op": "remove step", "target": m.group(2).strip(),
                   "value": "", "extra": {"step_number": m.group(1)}},
    )

    # List known locations — "what folders do you know", "show saved locations"
    add(
        r"(?:what\s+folders?|what\s+locations?|what\s+paths?)\s+do\s+you\s+know"
        r"|(?:list|show)\s+(?:saved\s+|learned\s+|known\s+)?(?:locations?|folders?|paths?)",
        "MEMORY_OP",
        lambda m: {"store": "locations", "op": "list", "target": "", "value": "", "extra": {}},
    )
    # Forget a location — "forget the internship path", "remove nova location"
    add(
        # "delete the X folder" is a real delete, so only "forget" may name a folder
        r"^(?:forget\s+(?:the\s+|my\s+)?(.+?)\s+(?:path|location|folder|directory)"
        r"|(?:remove|delete)\s+(?:the\s+|my\s+)?(.+?)\s+(?:path|location))\s*$",
        "MEMORY_OP",
        lambda m: {"store": "locations", "op": "delete", "target": (m.group(1) or m.group(2)).strip(),
                   "value": "", "extra": {}},
    )

    # List learned apps — "what apps do you know", "show learned apps"
    add(
        r"(?:what\s+apps?|what\s+(?:custom\s+)?(?:applications?))\s+do\s+you\s+know"
        r"|(?:list|show)\s+(?:saved\s+|learned\s+|custom\s+)?apps?",
        "MEMORY_OP",
        lambda m: {"store": "apps", "op": "list", "target": "", "value": "", "extra": {}},
    )
    # Forget an app — "forget ravenfield", "remove ravenfield app"
    add(
        r"(?:forget|remove|delete)\s+(?:the\s+)?(.+?)\s+app(?:lication)?",
        "MEMORY_OP",
        lambda m: {"store": "apps", "op": "delete", "target": m.group(1).strip(), "value": "", "extra": {}},
    )

    # Show full profile — "what do you know about me", "show my profile"
    add(
        r"(?:what\s+do\s+you\s+know\s+about\s+me"
        r"|show(?:\s+me)?\s+my\s+profile"
        r"|(?:describe|tell\s+me)\s+(?:my\s+)?profile)",
        "MEMORY_OP",
        lambda m: {"store": "profile", "op": "show", "target": "", "value": "", "extra": {}},
    )
    # List preferences — "what are my preferences", "show my preferences"
    add(
        r"(?:what\s+are|show(?:\s+me)?)\s+my\s+prefs?(?:erences?)?",
        "MEMORY_OP",
        lambda m: {"store": "preferences", "op": "list", "target": "", "value": "", "extra": {}},
    )
    # Add preference — "add a preference: always be concise"
    add(
        r"add\s+(?:a\s+)?(?:preference|pref)\s*[:\-]\s*(.+)",
        "MEMORY_OP",
        lambda m: {"store": "profile", "op": "add preference", "target": "", "value": m.group(1).strip(), "extra": {}},
    )
    # Remove preference — "remove preference 2", "delete preference: be concise"
    add(
        r"(?:remove|delete)\s+(?:preference|pref)\s*(?:number\s*)?(\w.+)",
        "MEMORY_OP",
        lambda m: {"store": "profile", "op": "remove", "target": m.group(1).strip(), "value": "", "extra": {}},
    )
    # Change profile field — "change my title to Boss", "set my name to Reshal"
    add(
        r"(?:change|set|update)\s+my\s+(name|title|role)\s+to\s+(.+)",
        "MEMORY_OP",
        lambda m: {"store": "profile", "op": "set", "target": m.group(1).strip(),
                   "value": m.group(2).strip(), "extra": {}},
    )

    # ── Folder/app location queries ───────────────────────────────────────────
    # "do you know where my X is", "find X", "where is X folder"
    # Must be before ANSWER so they don't get swallowed as generic questions
    add(
        r"(?:do\s+you\s+know\s+where|where(?:'s|\s+is|\s+are)\s+(?:my\s+)?|"
        r"(?:can\s+you\s+)?find\s+(?:my\s+)?|locate\s+(?:my\s+)?)"
        r"(?:the\s+)?(.+?)\s*(?:folder|directory|project|dir)?\s*[?.]?\s*$",
        "FIND_FOLDER",
        lambda m: {"name": m.group(1).strip()},
    )
    # "search for a folder called X" / "look for a folder named X" (typo-tolerant: folde, flder)
    # Must be before SEARCH_GOOGLE so it doesn't get treated as a web search
    add(
        r"(?:search|look)\s+for\s+(?:a\s+)?(?:fold(?:er|e[rs]?)?|dir(?:ectory)?)\s+(?:called|named|with\s+the\s+name)?\s*[\"']?(.+?)[\"']?\s*$",
        "FIND_FOLDER",
        lambda m: {"name": m.group(1).strip().strip('"\'')},
    )

    # Questions — route directly to ANSWER (Gemini will fill response_text via two-pass)
    add(
        r"^(?:what(?:'s|\s+is|\s+are|\s+was|\s+were|\s+does|\s+do|\s+can|\s+will)?|"
        r"who(?:'s|\s+is|\s+are|\s+was)?|"
        r"where(?:'s|\s+is|\s+are)?|"
        r"when(?:\s+is|\s+was|\s+did|\s+does)?|"
        r"why(?:\s+is|\s+does|\s+did|\s+do)?|"
        r"how(?:\s+(?:do|does|did|can|much|many|long|far|old))?|"
        r"tell\s+me\s+(?:about|what)|"
        r"define\s+|"
        r"explain\s+|"
        r"describe\s+)",
        "ANSWER",
        lambda m: {},
    )

    # Create folder — "create folder Projects on desktop", "make a folder called Notes"
    # Also handles "create a folder in X called Y" and "create X inside Y"
    add(
        r"(?:create|make)\s+(?:a\s+)?(?:new\s+)?folder\s+"
        r"(?:in|inside|within)\s+(.+?)\s+(?:called|named)\s+(.+)",
        "CREATE_FOLDER",
        lambda m: {"path": m.group(2).strip(), "parent": m.group(1).strip()},
    )
    add(
        r"(?:create|make)\s+(?:a\s+)?(?:new\s+)?folder\s+(?:called\s+|named\s+)?(.+)",
        "CREATE_FOLDER",
        lambda m: {"path": m.group(1).strip()},
    )

    # Create file — "create file notes.txt on desktop"
    add(
        r"(?:create|make)\s+(?:a\s+)?(?:new\s+)?file\s+(?:called\s+|named\s+)?(.+)",
        "CREATE_FILE",
        lambda m: {"path": m.group(1).strip()},
    )

    # Protocol delete — "delete protocol work", "remove the rest protocol"
    # Must be before generic DELETE so "delete work" doesn't get treated as a file path
    add(
        r"(?:delete|remove)\s+(?:the\s+)?(?:protocol\s+)?(.+?)\s+protocol\s*$"
        r"|(?:delete|remove)\s+protocol\s+(.+)",
        "MEMORY_OP",
        lambda m: {"store": "protocols", "op": "delete",
                   "target": (m.group(1) or m.group(2) or "").strip().lower(),
                   "value": "", "extra": {}},
    )

    # Delete — "delete folder temp", "delete file notes.txt", "delete C:/path/..."
    # Requires explicit folder/file/directory keyword OR a path separator to avoid
    # catching plain names like "delete work" that are meant for protocols/memory
    add(
        r"(?:delete|remove)\s+(?:the\s+)?(?:folder|file|directory)\s+(.+)"
        r"|(?:delete|remove)\s+(.*[/\\].*)",
        "DELETE",
        lambda m: {"path": (m.group(1) or m.group(2) or "").strip()},
    )

    # List files — "list all files in games folder", "show files in downloads"
    add(
        r"(?:list|show|display)\s+(all\s+)?(?:the\s+)?files?\s+(?:in|inside|from)\s+(?:my\s+)?(.+?)(?:\s+folder)?\s*$",
        "LIST_FILES",
        lambda m: {"directory": m.group(2).strip().lower(),
                   "pattern": "*", "show_all": bool(m.group(1))},
    )

    # Clipboard read — "read my clipboard", "what's in my clipboard", "show clipboard"
    add(
        r"(?:read\s+(?:my\s+)?clipboard|what(?:'s|\s+is)\s+in\s+(?:my\s+)?clipboard|show\s+(?:my\s+)?clipboard)",
        "CLIPBOARD_READ",
        lambda m: {},
    )

    # Clipboard search — "search for what I copied", "search my clipboard"
    add(
        r"search\s+(?:for\s+)?(?:what\s+(?:I|i)\s+copied|(?:my\s+)?clipboard(?:\s+contents)?)",
        "CLIPBOARD_SEARCH",
        lambda m: {},
    )

    # Clipboard paste — "paste", "paste into notepad", "paste it in chrome"
    add(
        r"^paste(?:\s+(?:it\s+)?(?:in(?:to)?\s+)?(.+))?$",
        "CLIPBOARD_PASTE",
        lambda m: {"app": (m.group(1) or "").strip()},
    )

    # Clipboard clear — "clear my clipboard", "clear clipboard"
    add(
        r"clear\s+(?:my\s+)?clipboard",
        "CLIPBOARD_CLEAR",
        lambda m: {},
    )

    # Clipboard write — "copy hello world" (must come AFTER clipboard search/clear to avoid collision)
    add(
        r"^copy\s+(?:this\s+|the\s+)?(?:text\s+)?[\"']?(.+?)[\"']?\s*$",
        "CLIPBOARD_WRITE",
        lambda m: {"text": m.group(1).strip()},
    )

    return patterns


def _try_local_match(text: str, patterns: list) -> Optional[dict]:
    """
    Try each compiled regex pattern against the command text.

    Returns:
        Intent dict if matched, None if no pattern matches.
    """
    for compiled, action, extractor in patterns:
        match = compiled.search(text)
        if match:
            params = extractor(match)
            logger.debug(f"Local pattern matched: {action} ← '{text}'")
            return {
                "action": action,
                "parameters": params,
                "needs_response": False,
                "response_text": "",
            }
    return None


def _resolve_fuzzy_params(fuzzy: dict, text: str, patterns: list) -> dict:
    """
    Given a fuzzy match result, attempt to extract proper parameters.

    Strategy:
    - If params already fully resolved (no _raw key), return as-is.
    - If action has a regex pattern for the same action, run it to extract params.
    - Otherwise keep the raw text as the primary param value under the expected key.
    """
    action = fuzzy["action"]
    params = fuzzy.get("parameters", {})

    if "_raw" not in params:
        # params are already clean ({}  or __text__ resolved)
        clean = {k: v for k, v in fuzzy.items() if not k.startswith("_")}
        clean["parameters"] = {k: v for k, v in params.items() if not k.startswith("_")}
        return clean

    # Try the regex patterns for this action to get proper param extraction
    for compiled, pat_action, extractor in patterns:
        if pat_action != action:
            continue
        m = compiled.search(text)
        if m:
            extracted = extractor(m)
            logger.debug(f"Fuzzy→regex param extraction: {action} params={extracted}")
            return {
                "action": action,
                "parameters": extracted,
                "needs_response": False,
                "response_text": "",
                "_fuzzy": True,
                "_confidence": fuzzy.get("_confidence", 0),
            }

    # No regex matched — fall back: use stripped text as the primary value
    from core.intent_matcher import _strip_verb_prefix
    import re as _re
    stripped = _strip_verb_prefix(text)
    # Extra verb strip for workspace/protocol actions: "run gaming workspace" → "gaming"
    if action in ("WORKSPACE_LOAD", "WORKSPACE_SAVE", "EXECUTE_PROTOCOL", "SAVE_PROTOCOL"):
        stripped = _re.sub(
            r"^(?:run|load|open|launch|start|restore|activate|execute|save|create|make)\s+(?:my\s+)?",
            "", stripped, flags=_re.IGNORECASE,
        ).strip()
        stripped = _re.sub(r"\s+(?:workspace|protocol|setup)$", "", stripped, flags=_re.IGNORECASE).strip()
    _PARAM_KEY = {
        "OPEN_APP": "app", "CLOSE_APP": "app", "OPEN_FOLDER": "path",
        "FIND_FOLDER": "name", "CREATE_FOLDER": "path", "OPEN_FILE": "path",
        "OPEN_IN_VSCODE": "path", "DELETE": "path", "MOVE_FILE": "path",
        "SEARCH_GOOGLE": "query", "OPEN_YOUTUBE": "query", "RESEARCH": "topic",
        "READ_NEWS": "topic", "EXECUTE_PROTOCOL": "name", "SAVE_PROTOCOL": "name",
        "WORKSPACE_LOAD": "name", "WORKSPACE_SAVE": "name", "SET_MODE": "mode",
        "OPEN_URL": "name", "OPEN_URL_SHORTCUT": "name", "SAVE_URL": "name",
        "SET_VOLUME": "level",
    }
    key = _PARAM_KEY.get(action, "query")
    return {
        "action": action,
        "parameters": {key: stripped},
        "needs_response": False,
        "response_text": "",
        "_fuzzy": True,
        "_confidence": fuzzy.get("_confidence", 0),
    }


def _needs_gemini(text: str) -> bool:
    """
    Returns True when a command is too ambiguous for regex and should go
    directly to Gemini with rich context instead.

    Regex fast-path is only safe for short, clean, unambiguous commands.
    Anything with pronouns, context clauses, narrative words, or length
    should be resolved by Gemini which has the full conversation context.

    This replaces the fuzzy embedding matcher — which had 17% accuracy on
    ambiguous inputs and was the primary source of wrong routing.
    """
    # Short "I moved X to Y" location statements are exact enough for regex,
    # and the model tends to misread them as "open X".
    if re.match(r"^i\s+(?:just\s+|have\s+|'ve\s+)?(?:moved|put|placed|relocated)\s+[^,]{1,60}"
                r"\s+(?:to|into|onto|on)\s+[^,]{1,40}$", text, re.IGNORECASE):
        return False
    words = text.split()

    # Long commands almost always have structure regex can't parse
    if len(words) > 6:
        return True

    # Pronouns — need context to resolve ("search it", "where is that", "open this")
    if re.search(r'\b(it|that|this)\b', text, re.IGNORECASE):
        return True

    # Comma = preamble + command ("I downloaded X, search it")
    if ',' in text:
        return True

    # A trailing naming clause ("... called study") is part of a clean command
    text = re.sub(r"\s+(?:called|named)\s+[\w.\-']+\s*$", "", text, flags=re.IGNORECASE)

    # Narrative words — user is describing something, not issuing a clean command
    if re.search(
        r'\b(called|named|downloaded|moved|just|was|could|should|maybe|probably'
        r'|might|think|believe|suppose|located|saved|found|put|placed)\b',
        text, re.IGNORECASE,
    ):
        return True

    return False


def _is_rich_command(text: str) -> bool:
    """
    Returns True when the input is long and conversational enough to warrant
    rich_parse() — i.e. it mixes context/preamble with an actual command.

    Fires when ALL of:
    - Length > 50 chars (short commands handled by regex/fuzzy)
    - Contains at least one conversational marker (greeting, transition, time ref)
    - Contains at least one command verb (so it's not pure small talk)
    """
    if len(text) < 50:
        return False

    lower = text.lower()

    _CONVERSATIONAL_MARKERS = re.compile(
        r"\b(?:good\s+(?:morning|afternoon|evening|night)|wake\s+up|hey\s+nova|"
        r"done\s+(?:playing|working|watching|coding|studying)|"
        r"finished\s+(?:playing|working|with)|"
        r"switching\s+to|moving\s+(?:on\s+)?to|have\s+to\s+(?:work|code|study)|"
        r"going\s+to\s+(?:work|code|study|start)|"
        r"for\s+(?:the\s+next\s+)?\d+\s+hours?|"
        r"mind\s+(?:opening|launching|starting)|"
        r"i(?:'m|\s+am)\s+(?:going|about|done|finished|switching)|"
        r"just\s+(?:finished|done|wrapped))\b",
        re.IGNORECASE,
    )

    _COMMAND_VERBS = re.compile(
        r"\b(?:open|launch|start|run|search|play|create|close|show|find|"
        r"execute|load|pull up|bring up|mind opening)\b",
        re.IGNORECASE,
    )

    return bool(_CONVERSATIONAL_MARKERS.search(lower)) and bool(_COMMAND_VERBS.search(lower))


def _is_conversational_followup(text: str, context: "ContextManager") -> bool:
    """
    Returns True when the input is a pure conversational follow-up —
    skip get_intents() and go straight to generate_response().

    Conditions (ALL must be true):
    - Last turn was an ANSWER
    - No command verbs at the start
    - Does NOT contain embedded action intent (command verb anywhere + noun phrase)
    - _needs_gemini() is False — if Gemini is already needed for routing, let it route
    """
    # Must have a prior ANSWER turn to follow up on
    recent = context.get_recent(3)
    last_was_answer = any(e.action == "ANSWER" for e in reversed(recent))
    if not last_was_answer:
        return False

    # If the hybrid filter would send this to Gemini for routing, don't intercept it —
    # let Gemini parse the intent properly instead of treating it as plain conversation.
    if _needs_gemini(text):
        return False

    lower = text.lower().strip()
    words = lower.split()
    if not words:
        return False

    # Command verbs at the start always break out
    command_verbs = {"open", "close", "search", "play", "create", "delete", "move",
                     "launch", "start", "run", "set", "take", "lock", "shutdown",
                     "restart", "list", "show", "find", "save", "load", "add", "remove",
                     "research", "investigate", "study", "look", "gather", "get",
                     "read", "clear", "reset", "forget", "quit", "exit", "nevermind", "nvm"}
    if words[0] in command_verbs:
        return False

    # "can you X", "could you X", "would you X" — polite commands, not conversation
    if words[0] in ("can", "could", "would", "will") and len(words) > 2 and words[2] in command_verbs:
        return False

    # Embedded action verbs anywhere in a short sentence — "I have X, search it",
    # "where is X", "do you know where X is" — these are commands, not conversation
    action_verbs = re.compile(
        r'\b(search|find|open|locate|look\s+for|where\s+is|where\s+are|show\s+me)\b',
        re.IGNORECASE,
    )
    if action_verbs.search(text):
        return False

    return True


if __name__ == "__main__":
    # Quick test of local pattern matching without LLM
    patterns = _build_patterns()
    test_cases = [
        "open chrome",
        "search for Python tutorials",
        "take a screenshot",
        "set volume to 50",
        "lock the computer",
        "create folder Projects on desktop",
        "open youtube",
        "youtube cats videos",
    ]
    print("Testing local pattern matching:\n")
    for cmd in test_cases:
        result = _try_local_match(cmd, patterns)
        if result:
            print(f"  ok  '{cmd}' -> {result['action']} {result['parameters']}")
        else:
            print(f"  --  '{cmd}' -> no match (would go to LLM)")
