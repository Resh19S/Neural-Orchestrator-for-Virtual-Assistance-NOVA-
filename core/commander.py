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
from core.intent_matcher import get_matcher
import system_control.apps as apps
import system_control.browser as browser
import system_control.clipboard as clipboard_ctrl
import system_control.file_manager as file_manager
import system_control.windows_control as windows_control
import system_control.news_sources as news_sources
import system_control.web_reader as web_reader
import core.protocol_manager as protocol_manager
import core.app_memory as app_memory
import core.memory_manager as memory_manager
import core.search_history as search_history
import core.workspace_manager as workspace_manager
import core.quick_urls as quick_urls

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
        self.tracker = BehaviorTracker()
        self._intent_matcher = get_matcher()
        import threading as _t
        _t.Thread(target=self._intent_matcher.warmup, daemon=True, name="intent-matcher-warmup").start()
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
                        subprocess.Popen(["explorer.exe", path])
                    return CommandResult(True, f"Opened + learned: {path}", True, f"Got it. Opened and I'll remember that for next time.")
                else:
                    return CommandResult(False, f"Path not found: {path}", True, f"That path doesn't seem to exist. Try again?")
            else:
                return CommandResult(False, "Couldn't parse path", True, "I didn't quite catch that path. Can you type it like C:/folder/subfolder?")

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
                                     f"Sure, what's the full path to the exe? I'll save it.")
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
                                     f"Say 'yes' to open in browser or give me the full path to the exe.")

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
                    return CommandResult(False, f"Path not found: {parsed}", True, f"That path doesn't seem to exist, Sir. Try again with the full path like C:/folder/app.exe")
            else:
                return CommandResult(False, "Couldn't parse exe path", True, "I didn't catch that. Give me the full path like C:/Games/game.exe")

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
                    _sp.Popen(["notepad.exe", path])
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
                        subprocess.Popen(["explorer.exe", result["found"]])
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

            # Special case: user just gave us the name for a new protocol
            if pme["op"] == "create_protocol_name":
                protocol_name = text.strip().lower()
                import core.protocol_manager as _pm
                _pm.save(protocol_name, [])
                msg = f"Protocol '{protocol_name}' created. Run some commands then say 'save protocol {protocol_name}' to add steps to it."
                return CommandResult(True, msg, True, msg)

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
            suggestions = self.tracker.get_startup_suggestion()
            if suggestions:
                self._pending_suggestions = suggestions
                apps_str = format_suggestion_prompt(suggestions)
                speech = f"Hey. Based on your recent sessions, want me to set up your usual workspace? That's {apps_str}."
                return CommandResult(True, "Startup suggestion offered", True, speech)
            # No startup pattern yet — answer the greeting briefly (1-2 sentences max)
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
                    subprocess.Popen(["explorer.exe", self._last_folder_context])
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

        # 1. Local patterns — only for single-action commands.
        # Compound "and" commands always go to Gemini so it can return multiple intents.
        has_conjunction = bool(re.search(r'\band\b', text, re.IGNORECASE))

        local_intent = None
        if not has_conjunction:
            local_intent = _try_local_match(text, self._patterns)
            if local_intent is not None and local_intent.get("action") == "ANSWER":
                local_intent = None  # let LLM fill the actual answer via two-pass get_intents()

        # 1b. Fuzzy embedding match — fires when regex found nothing.
        #     Handles typos, synonyms, missing apostrophes, alternate phrasing.
        if local_intent is None and not has_conjunction:
            fuzzy = self._intent_matcher.match(text)
            if fuzzy is not None:
                local_intent = _resolve_fuzzy_params(fuzzy, text, self._patterns)
                # Sanity check: if resolved param value is suspiciously long (>40 chars)
                # it means the whole sentence was passed as a name/query — the fuzzy
                # matcher matched on a fragment but extracted the full text. Discard
                # and let rich parse or LLM handle it properly.
                if local_intent is not None:
                    params = local_intent.get("parameters", {})
                    for v in params.values():
                        if isinstance(v, str) and len(v) > 40:
                            logger.debug(f"Fuzzy match discarded — param too long ({len(v)} chars), likely full sentence")
                            local_intent = None
                            break

        # 2. No local match — decide which Gemini path to take.
        if local_intent is None:
            # ── Forced mode override (set via HUD settings tab) ──────────────
            forced = (self._hud.forced_mode if self._hud else "auto")
            if forced == "convo":
                context_str = self.context.get_context_string()
                response = self.llm.generate_response(text, context_str)
                return CommandResult(True, f"Answer: {response}", True, response)
            elif forced == "search":
                return self._do_search_google(text)
            elif forced == "research":
                return self._do_research(text)
            # "auto" — fall through to normal routing

            # Rich parse — fires BEFORE conversational follow-up check.
            # Long conversational inputs with transitional markers must be parsed
            # for actions even when the previous turn was ANSWER.
            if _is_rich_command(text):
                logger.debug(f"Rich parse triggered for: '{text[:60]}'")
                context_str = self.context.get_context_string()
                rich = self.llm.rich_parse(text, context_str)
                if rich:
                    result = self._handle_rich_parse(rich, text)
                    if result is not None:
                        return result
                    # None = nothing actionable, fall through

            # Conversational follow-up shortcut: saves one API call when the user
            # is clearly continuing a conversation (no command verb, last turn was ANSWER).
            # Only fires when: no conjunction, local patterns found nothing, NOT a rich command.
            if not has_conjunction and _is_conversational_followup(text, self.context):
                logger.debug(f"Conversational follow-up — skipping intent parse")
                context_str = self.context.get_context_string()
                response = self.llm.generate_response(text, context_str)
                return CommandResult(True, f"Answer: {response}", True, response)

            logger.debug(f"No local match for: '{text}', sending to LLM")
            context_str = self.context.get_context_string()
            intents = self.llm.get_intents(text, context_str)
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
                                  "RESEARCH", "WRITE_FILE", "SESSION_MEMORY"):
                    self.tracker.record(action, params)
            if not r.success:
                break

        # 4. Aggregate into a single CommandResult
        final = results[-1]
        final.success = all(r.success for r in results)
        final.end_session = any(r.end_session for r in results)
        return final

    def _dispatch(self, intent: dict, original_text: str) -> CommandResult:
        """
        Route intent to the correct system_control function.
        Wraps every call so failures return CommandResult instead of raising.
        """
        action = intent.get("action", "UNKNOWN")
        params = intent.get("parameters", {})
        needs_response = intent.get("needs_response", False)
        response_text = intent.get("response_text", "")

        logger.debug(f"Dispatching action: {action}, params: {params}")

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
                return self._do_set_volume(params.get("level", 50))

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
                return self._do_save_protocol(params.get("name", ""))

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
        if success:
            search_history.record(query, "google")
            self._last_search_query = query
            import time as _t; self._last_search_time = _t.time()
            return CommandResult(True, f"Searching Google: '{query}'", True, "Searching now. Say 'what's on my screen' if you want me to read the results.")
        return CommandResult(False, "Browser search failed", True, "Couldn't open the browser.")

    def _do_open_youtube(self, query: str) -> CommandResult:
        success = browser.open_youtube(query if query else None)
        if not success:
            return CommandResult(False, "YouTube failed to open", True, "Couldn't open YouTube.")

        if query:
            import time
            import pyautogui
            time.sleep(3.5)
            _focus_window_by_title("YouTube")
            time.sleep(0.4)
            # Click the first video thumbnail relative to the Chrome window bounds.
            # YouTube search: first result thumbnail is at ~55% from left, ~35% from top
            # of the browser window content area (accounts for sidebar + address bar).
            rect = _get_window_rect("YouTube")
            if rect:
                wx, wy, ww, wh = rect
                cx = wx + int(ww * 0.55)
                cy = wy + int(wh * 0.35)
            else:
                # Fallback: full screen percentages
                sw, sh = pyautogui.size()
                cx, cy = int(sw * 0.55), int(sh * 0.35)
            pyautogui.click(cx, cy)
            search_history.record(query, "youtube")
            return CommandResult(True, f"Playing YouTube: '{query}'", True, f"Playing {query} on YouTube.")

        return CommandResult(True, "Opening YouTube")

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

        display = file_manager.get_path_display(path)
        confirmed = self._ask_confirmation(f"Delete {display}?")
        if not confirmed:
            return CommandResult(False, f"Deletion cancelled: {display}", True, "Deletion cancelled.")

        success = file_manager.delete_file_or_folder(path)
        if success:
            return CommandResult(True, f"Deleted: {display}")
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
                subprocess.Popen(["explorer.exe", remembered])
                self._last_folder_context = remembered
                from core import context_graph as _cg
                _cg.update_focus(_cg.infer_focus_from_path(remembered) or path, remembered)
                return CommandResult(True, f"Opened folder: {remembered}")
            else:
                location_memory.forget(path)

        # 2. Known location aliases and absolute paths — try directly
        path_lower = path.strip().lower()
        is_absolute = re.match(r'^[a-zA-Z]:[/\\]', path) or path.startswith(("/", "\\"))
        is_alias = path_lower in ("desktop", "documents", "downloads", "pictures", "music", "videos", "home")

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
            filename = path.split("\\")[-1].split("/")[-1]
            return CommandResult(True, f"Screenshot saved: {filename}", True, f"Screenshot saved. Say 'open it' to view it.")
        return CommandResult(False, "Screenshot failed", True, "Couldn't take a screenshot.")

    def _do_set_volume(self, level) -> CommandResult:
        try:
            level = int(level)
        except (ValueError, TypeError):
            level = 50
        level = max(0, min(100, level))
        success = windows_control.set_volume(level)
        if success:
            return CommandResult(True, f"Volume set to {level}%")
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
            return CommandResult(True, "Shutdown in 10 seconds (run 'shutdown /a' to cancel)")
        return CommandResult(False, "Shutdown failed", True, "Couldn't initiate shutdown.")

    def _do_restart(self) -> CommandResult:
        confirmed = self._ask_confirmation("Restart the computer?")
        if not confirmed:
            return CommandResult(False, "Restart cancelled", True, "Restart cancelled.")
        success = windows_control.restart()
        if success:
            return CommandResult(True, "Restart in 10 seconds (run 'shutdown /a' to cancel)")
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

        # Only focus browser and wait if we're actually reading search results
        if effective_topic and recent_search:
            focused = any(_focus_window_by_title(b) for b in ("Chrome", "Opera", "Edge", "Firefox", "Brave"))
            if focused:
                _time.sleep(1.5)

        answer = self.llm.read_screen(question, topic=effective_topic)
        return CommandResult(True, f"Screen read: {question[:50]}", True, answer)

    def _do_read_news(self, topic: str) -> CommandResult:
        import time as _time
        if not topic:
            topic = "world"

        url, name = news_sources.resolve_news_source(topic)
        if not browser.open_url(url):
            return CommandResult(False, "Couldn't open news source", True, "I couldn't open the news page.")

        # Wait for page to load — heavy JS news sites (worldmonitor.app etc) need
        # longer than a static page. Focus browser first so the tab is active.
        for _b in ("Chrome", "Opera", "Edge", "Firefox", "Brave"):
            if _focus_window_by_title(_b): break
        _time.sleep(8.0)

        frames = web_reader.capture_scroll_screenshots(scroll_steps=5)
        if not frames:
            return CommandResult(False, "No screenshots captured", True, "I couldn't capture the news page.")

        summary = self.llm.read_multi_screen(
            frames,
            question=f"What are the top stories?",
            topic=topic,
            mode="news",
        )
        return CommandResult(True, f"News briefing: {name}", True, summary)

    def _do_execute_protocol(self, name: str) -> CommandResult:
        if not name:
            return CommandResult(False, "No protocol name given", True, "Which protocol should I run?")

        steps = protocol_manager.get(name)
        if steps is None:
            available = protocol_manager.list_protocols()
            hint = f"Available: {', '.join(available)}." if available else "You have no protocols saved yet."
            return CommandResult(False, f"Protocol not found: '{name}'", True, f"I don't have a protocol called {name}. {hint}")

        logger.info(f"Executing protocol '{name}' ({len(steps)} steps)")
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

    def _do_save_protocol(self, name: str) -> CommandResult:
        if not name:
            return CommandResult(False, "No protocol name given", True, "What should I call this protocol?")

        if not self._last_intents:
            return CommandResult(False, "Nothing to save", True,
                                 "I don't have a recent command to save as a protocol. Run something first.")

        steps = protocol_manager.steps_from_intents(self._last_intents)
        if not steps:
            return CommandResult(False, "No saveable steps", True,
                                 "The last command didn't have any saveable steps.")

        ok = protocol_manager.save(name, steps)
        if ok:
            desc = ", ".join(s["action"] for s in steps)
            return CommandResult(True, f"Protocol saved: '{name}' ({desc})", True,
                                 f"Got it. Protocol {name} saved with {len(steps)} step{'s' if len(steps) != 1 else ''}.")
        return CommandResult(False, f"Couldn't save protocol '{name}'", True, "There was a problem saving the protocol.")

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
            if self._pending_memory_edit:
                logger.warning("Commander: overwriting pending_memory_edit with new protocol create request")
            self._pending_memory_edit = {"store": store, "op": "create_protocol_name", "target": "", "extra": extra}
            return CommandResult(True, "Awaiting protocol name", True,
                                 "What should I call the new protocol?")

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
            import subprocess as _sp
            from pathlib import Path as _P
            if _P(folder).exists():
                _sp.Popen(["explorer.exe", folder])
                opened.append(folder)
        for url in ws.get("urls", []):
            browser.open_url(url)
            opened.append(url)
        for path in ws.get("vscode", []):
            apps.open_in_vscode(path)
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
            if learned_path.startswith("shell:"):
                _sp.Popen(["start", "", learned_path], shell=True)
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

        # 4. Filesystem search — discovers desktop/store apps not in whitelist.
        #    Only runs after URL lookup fails, so "my github" never reaches here.
        logger.info(f"Searching filesystem for app: '{name}'")
        found_path = apps.find_app_exe(name)
        if found_path:
            import subprocess as _sp
            try:
                if found_path.startswith("shell:"):
                    _sp.Popen(["start", "", found_path], shell=True)
                else:
                    _sp.Popen([found_path])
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
            pass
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
        Autonomous intelligent research pipeline:
          1. Ask Gemini to plan the research strategy (which queries + what source type)
          2. For each source: Google search → optionally click into the top result
          3. Scroll-capture and read each page with Gemini Vision
          4. Synthesise all raw findings into a structured report
          5. Save to ~/research/<topic>.txt and offer to open it
        """
        import time as _time
        from pathlib import Path as _Path
        from system_control.web_reader import capture_scroll_screenshots, click_top_result

        if not topic:
            return CommandResult(False, "No topic", True, "What topic should I research?")

        from core import context_graph as _cg
        _thread_id = _cg.add_pending_thread(f"Research on: {topic}")
        logger.info(f"Research started: '{topic}'")

        # ── Step 1: Gemini decides the research strategy ──────────────────────
        plan = self.llm.plan_research(topic)
        logger.info(f"Research plan for '{topic}': {plan}")

        collected: list[str] = []

        # ── Step 2: execute each source in the plan ───────────────────────────
        for source in plan:
            query       = source.get("query", topic)
            hint        = source.get("source_hint", "results")
            why         = source.get("why", "")

            # Search Google
            browser.open_url(f"https://www.google.com/search?q={query.replace(' ', '+')}")
            _time.sleep(3.5)
            for _b in ("Chrome", "Opera", "Edge", "Firefox", "Brave"):
                if _focus_window_by_title(_b): break
            _time.sleep(0.5)

            try:
                if hint != "results":
                    # Read the search results page first (titles + snippets)
                    frames = capture_scroll_screenshots(scroll_steps=1, scroll_amount=-400, wait_between=0.4)
                    snippets = self.llm.read_multi_screen(
                        frames,
                        question=f"List the titles and brief descriptions of search results for: {query}",
                        topic=topic,
                        mode="research",
                    )
                    if snippets and "couldn't" not in snippets.lower():
                        collected.append(f"[Search results for: {query}]\n{snippets}")

                    # Click into the top result and read the actual page
                    clicked = click_top_result(source_hint=hint)
                    if clicked:
                        _time.sleep(4.0)   # wait for article to load
                        for _b in ("Chrome", "Opera", "Edge", "Firefox", "Brave"):
                            if _focus_window_by_title(_b): break
                        _time.sleep(0.3)
                        article_frames = capture_scroll_screenshots(
                            scroll_steps=3, scroll_amount=-600, wait_between=0.7
                        )
                        article_text = self.llm.read_multi_screen(
                            article_frames,
                            question=f"Extract all key facts, data, and insights about: {topic}",
                            topic=topic,
                            mode="research",
                        )
                        if article_text and "couldn't" not in article_text.lower():
                            collected.append(f"[Article ({hint}) for: {query} — {why}]\n{article_text}")
                else:
                    # results mode: just read the search page, no click-through
                    frames = capture_scroll_screenshots(scroll_steps=2, scroll_amount=-500, wait_between=0.5)
                    chunk = self.llm.read_multi_screen(
                        frames,
                        question=f"What are the key findings visible about: {topic}?",
                        topic=topic,
                        mode="research",
                    )
                    if chunk and "couldn't" not in chunk.lower():
                        collected.append(f"[Results page for: {query}]\n{chunk}")

            except Exception as e:
                logger.warning(f"Research source failed (query='{query}', hint={hint}): {e}")

        if not collected:
            return CommandResult(False, "Research failed — no data captured", True,
                "I ran the searches but couldn't read any results. Try again in a moment.")

        # ── Step 3: synthesise ────────────────────────────────────────────────
        raw_data = "\n\n".join(collected)
        report = self.llm.synthesise_research(topic, raw_data)

        # ── Step 4: save to ~/research/<topic>.txt ────────────────────────────
        safe_name = "".join(c if c.isalnum() or c in " _-" else "_" for c in topic).strip().replace(" ", "_")
        research_dir = _Path.home() / "research"
        research_dir.mkdir(exist_ok=True)
        out_path = research_dir / f"{safe_name}.txt"
        out_path.write_text(report, encoding="utf-8")

        display = file_manager.get_path_display(str(out_path))
        self._last_research_path = str(out_path)
        _cg.resolve_thread(_thread_id)

        title = (getattr(getattr(self.llm, "_user_profile", None), "title", None) or "sir")
        speech = (
            f"Research complete, {title}. "
            f"I went through {len(collected)} sources and saved everything to {display}. "
            f"Want me to open it so you can review?"
        )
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

            # When READ_SCREEN follows a browser action in a plan, focus the
            # browser and wait for the page to fully render before capturing.
            if step["action"] == "READ_SCREEN" and i > 1:
                import time
                for _browser in ("Chrome", "Opera", "Edge", "Firefox", "Brave"):
                    if _focus_window_by_title(_browser):
                        break
                time.sleep(3.5)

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

def _get_window_rect(title_fragment: str) -> tuple[int, int, int, int] | None:
    """
    Return (x, y, width, height) of the first visible window matching title_fragment.
    Returns None if not found or win32gui unavailable.
    """
    try:
        import win32gui
        matches = []

        def _enum(hwnd, results):
            if win32gui.IsWindowVisible(hwnd) and title_fragment.lower() in win32gui.GetWindowText(hwnd).lower():
                results.append(hwnd)

        win32gui.EnumWindows(_enum, matches)
        if matches:
            left, top, right, bottom = win32gui.GetWindowRect(matches[0])
            return left, top, right - left, bottom - top
    except Exception as e:
        logger.warning(f"Could not get window rect for '{title_fragment}': {e}")
    return None


def _focus_window_by_title(title_fragment: str) -> bool:
    """
    Bring the first window whose title contains title_fragment to the foreground.
    Falls back to a no-op if win32gui is unavailable.
    """
    try:
        import win32gui
        import win32con

        def _enum(hwnd, results):
            if win32gui.IsWindowVisible(hwnd) and title_fragment.lower() in win32gui.GetWindowText(hwnd).lower():
                results.append(hwnd)

        matches = []
        win32gui.EnumWindows(_enum, matches)
        if matches:
            hwnd = matches[0]
            win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
            win32gui.SetForegroundWindow(hwnd)
            return True
    except Exception as e:
        logger.warning(f"Could not focus window '{title_fragment}': {e}")
    return False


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

    # Close app — "close chrome", "quit spotify", "exit notepad"
    add(
        rf"(?:close|quit|exit|kill|stop)\s+\b({known_apps})\b",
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
        r"(?:can\s+you\s+)?(?:research|look\s+into|find\s+(?:out\s+)?(?:everything\s+)?about|"
        r"do\s+(?:some\s+)?research\s+on|investigate|study|gather\s+(?:info|information|data)\s+(?:on|about))"
        r"\s+(?:on\s+|about\s+|into\s+|for\s+)?(.+?)(?:\s+and\s+(?:save|write|store)\s+.*)?$",
        "RESEARCH",
        lambda m: {"topic": m.group(1).strip(), "depth": "standard"},
    )

    # Google search — "search for Python tutorials", "google cats"
    add(
        r"(?:search(?:\s+(?:google|for|the\s+web))?(?:\s+for)?|google)\s+(.+)",
        "SEARCH_GOOGLE",
        lambda m: {"query": m.group(1).strip()},
    )

    # Volume — "set volume to 50", "volume 70", "turn volume up to 80"
    add(
        r"(?:set\s+)?(?:the\s+)?volume\s+(?:to\s+)?(\d+)(?:\s*%)?",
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
        r"^(?:remember|note|save|store)\s+(?:that\s+|this[:\s]+)?(.+)$",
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
        r"^(?:forget|delete|remove)\s+(?:that\s+)?(?:memory|note|fact|preference)?\s*[:\-]?\s*(.+)$",
        "SESSION_MEMORY",
        lambda m: {"op": "forget", "content": m.group(1).strip()},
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

    # Load workspace — "load my dev workspace", "open chill setup", "launch morning workspace"
    add(
        r"(?:load|open|launch|start|restore|activate)\s+(?:my\s+)?(.+?)\s+workspace",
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

    # Open saved URL by name — "open my dev server", "go to my github profile"
    # Strip trailing noise words (profile, page, site, url, link) that aren't part of the saved name
    add(
        r"(?:open|go\s+to|launch)\s+(my\s+.+?)(?:\s+(?:url|site|link|page|profile|account|dashboard))?\s*$",
        "OPEN_URL_SHORTCUT",
        lambda m: {"name": m.group(1).strip()},
    )
    add(
        r"(?:open|go\s+to|launch)\s+(.+?)(?:\s+(?:url|site|link|page|profile|account|dashboard))?\s*$",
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
        r"(?:i\s+)?(?:moved?|put|placed?|transferred?|relocated?)\s+(?:my\s+)?(.+?)\s+"
        r"(?:folder\s+)?(?:to|into|onto)\s+(.+?)(?:\s*[,.]?\s*(?:keep\s+(?:it\s+)?in\s+mind|"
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
        r"(?:forget|remove|delete)\s+(?:the\s+)?(.+?)\s+(?:path|location|folder|directory)",
        "MEMORY_OP",
        lambda m: {"store": "locations", "op": "delete", "target": m.group(1).strip(), "value": "", "extra": {}},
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
        r"|(?:delete|remove)\s+(.+[/\\].+)",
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
    stripped = _strip_verb_prefix(text)
    _PARAM_KEY = {
        "OPEN_APP": "app", "CLOSE_APP": "app", "OPEN_FOLDER": "path",
        "FIND_FOLDER": "name", "CREATE_FOLDER": "path", "OPEN_FILE": "path",
        "OPEN_IN_VSCODE": "path", "DELETE": "path", "MOVE_FILE": "path",
        "SEARCH_GOOGLE": "query", "OPEN_YOUTUBE": "query", "RESEARCH": "topic",
        "READ_NEWS": "topic", "EXECUTE_PROTOCOL": "name", "SAVE_PROTOCOL": "name",
        "WORKSPACE_LOAD": "name", "WORKSPACE_SAVE": "name", "SET_MODE": "mode",
        "OPEN_URL": "name", "OPEN_URL_SHORTCUT": "name", "SAVE_URL": "name",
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
    Returns True when the input looks like a conversational follow-up rather
    than a command — meaning we can skip get_intents() and go straight to
    generate_response(), saving one API call.

    Conditions (all must be true):
    - Last turn was an ANSWER (not a file op, app launch, etc.)
    - No command verbs at the start of the sentence
    - No question-word openers (those still go through the ANSWER path)
    """
    # Must have a prior ANSWER turn to follow up on
    recent = context.get_recent(3)
    last_was_answer = any(e.action == "ANSWER" for e in reversed(recent))
    if not last_was_answer:
        return False

    lower = text.lower().strip()

    # Command verbs always break out of conversational mode — they're system actions
    command_verbs = {"open", "close", "search", "play", "create", "delete", "move",
                     "launch", "start", "run", "set", "take", "lock", "shutdown",
                     "restart", "list", "show", "find", "save", "load", "add", "remove",
                     "research", "investigate", "study", "look", "gather", "get",
                     "read", "clear", "reset", "forget", "quit", "exit", "nevermind", "nvm"}
    first_word = lower.split()[0] if lower.split() else ""
    if first_word in command_verbs:
        return False

    # Question words are fine as follow-ups ("what did you mean?", "why?", "how does that work?")
    # BUT only when they're clearly conversational, not commands disguised as questions.
    # We already excluded command verbs above, so reaching here with a question word is safe.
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
