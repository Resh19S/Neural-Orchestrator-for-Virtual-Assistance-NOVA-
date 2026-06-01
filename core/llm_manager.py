"""
LLM Manager
Dual-backend LLM integration for NOVA.

Backend selection (config.yaml llm.backend):
  "auto"   — local Ollama for OS/simple intents, Gemini for ANSWER/RESEARCH/vision
  "local"  — always use Ollama (llama3.2:3b)
  "gemini" — always use Gemini (original behaviour)

Only called when local regex patterns in commander.py cannot match the command.
"""

import json
import logging
import threading
import time
import urllib.request
import urllib.error
from typing import Optional

from google import genai

from config.settings import LLMConfig, UserProfileConfig
from config.api_keys import get_gemini_api_key

logger = logging.getLogger(__name__)

# All valid action types the rest of the system understands
VALID_ACTIONS = {
    "OPEN_APP", "CLOSE_APP", "OPEN_URL", "SEARCH_GOOGLE",
    "OPEN_YOUTUBE", "CREATE_FOLDER", "CREATE_FILE", "DELETE",
    "MOVE_FILE", "OPEN_FILE", "LIST_FILES", "SCREENSHOT",
    "SET_VOLUME", "LOCK", "SHUTDOWN", "RESTART", "MINIMIZE_ALL",
    "CLIPBOARD_READ", "CLIPBOARD_WRITE", "CLIPBOARD_SEARCH",
    "CLIPBOARD_PASTE", "CLIPBOARD_CLEAR",
    "OPEN_FOLDER", "OPEN_IN_VSCODE", "FIND_FOLDER", "SEARCH_IMAGES",
    "PLAN", "ANSWER", "READ_SCREEN", "READ_NEWS",
    "EXECUTE_PROTOCOL", "SAVE_PROTOCOL", "LIST_PROTOCOLS", "MEMORY_OP",
    "WORKSPACE_LOAD", "WORKSPACE_SAVE", "WORKSPACE_OP",
    "SAVE_URL", "OPEN_URL_SHORTCUT", "URL_OP",
    "SEARCH_HISTORY_QUERY", "PERSONALITY_CHANGE",
    "RESEARCH", "WRITE_FILE",
    "SESSION_MEMORY",
    "UNKNOWN",
}

def _build_system_context(profile: "UserProfileConfig", memory_block: str = "") -> str:
    """
    Build the system context block injected at the top of every Gemini prompt.
    Returns empty string if no profile fields are set.
    """
    lines = []
    if profile.name:
        address = profile.title if profile.title else profile.name
        lines.append(f"You are NOVA, a voice assistant built by {profile.name}. Address them as '{address}' in all responses.")
        lines.append(f"If asked who made you or who built you, say you were built by {profile.name}.")
    else:
        lines.append("You are NOVA, a voice assistant.")
    lines.append("The user is on Windows 11. All OS/system answers must be Windows-specific.")
    if profile.role:
        lines.append(f"The user is a {profile.role}.")
    if profile.personality:
        lines.append(f"Personality/tone: {profile.personality}.")
    if profile.preferences:
        prefs = "; ".join(profile.preferences)
        lines.append(f"User preferences: {prefs}.")
    if memory_block:
        lines.append("")
        lines.append(memory_block)
    return "\n".join(lines)


_FALLBACK_INTENT = {
    "action": "UNKNOWN",
    "parameters": {},
    "needs_response": True,
    "response_text": "I didn't understand that command.",
}

_INTENT_PROMPT_TEMPLATE = """\
You are a Windows desktop automation assistant command parser.
Extract the intent from the user's voice command and return ONLY valid JSON.

Recent conversation history:
{context}

User command: "{command}"

Return JSON with this exact structure:
{{
  "action": "<ACTION>",
  "parameters": {{}},
  "needs_response": false,
  "response_text": ""
}}

Valid actions and their required parameters:
- OPEN_APP:      {{"app": "chrome"}}         (lowercase app name)
- CLOSE_APP:     {{"app": "chrome"}}
- OPEN_URL:      {{"url": "https://..."}}
- SEARCH_GOOGLE: {{"query": "search terms"}}
- OPEN_YOUTUBE:  {{"query": "optional search"}}  (empty string for homepage)
- CREATE_FOLDER: {{"path": "Desktop/FolderName"}}
- CREATE_FILE:   {{"path": "Desktop/filename.txt"}}
- DELETE:        {{"path": "Desktop/something"}}
- MOVE_FILE:     {{"src": "source/path", "dst": "destination/path"}}
- OPEN_FILE:     {{"path": "Desktop/file.txt"}}
- FIND_FOLDER:   {{"name": "internship"}}           (search for a folder by name and ask to open it — use when the user asks "where is X", "do you know where my X is", "find X", "locate X")
- OPEN_FOLDER:   {{"path": "downloads"}}          (opens folder in Explorer; supports: desktop, documents, downloads, pictures, music, videos, home, or a folder name like "nova", "src inside nova", "assets within my project")
- OPEN_IN_VSCODE: {{"path": "nova"}}               (opens a folder or file in VS Code; path can be a known folder name, alias, or absolute path — same resolution as OPEN_FOLDER)
- SEARCH_IMAGES: {{"query": "search terms"}}       (opens Google Images in Chrome for the given query)
- LIST_FILES:    {{"directory": "Downloads", "pattern": "*.pdf"}}
- SCREENSHOT:    {{}}
- SET_VOLUME:    {{"level": 50}}              (integer 0-100)
- LOCK:          {{}}
- SHUTDOWN:      {{}}
- RESTART:       {{}}
- MINIMIZE_ALL:  {{}}
- CLIPBOARD_READ:   {{}}
- CLIPBOARD_WRITE:  {{"text": "text to copy"}}
- CLIPBOARD_SEARCH: {{}}
- CLIPBOARD_PASTE:  {{"app": "app name or empty string"}}
- CLIPBOARD_CLEAR:  {{}}
- ANSWER:        needs_response=true, response_text="your answer"
- UNKNOWN:       needs_response=true, response_text="I didn't understand that"
- READ_SCREEN:   {{"question": "what to look for", "topic": "subject if known or empty string"}}
  Use when the user says "what's on my screen", "what does it say", "read the page",
  "what are the results", "tell me what you see", or similar screen-reading requests.
  Set "topic" to the search subject if the user recently searched for something.
- READ_NEWS:  {{"topic": "tech"}}
  Use when user wants news, headlines, or what's happening on a topic.
  Valid topics: tech, ai, world, markets, finance, sports, weather, science, crypto, politics, health, business.
  Default topic is "world" if unspecified.
- EXECUTE_PROTOCOL: {{"name": "rest"}}
  Use when user says "execute protocol X", "run protocol X", "activate protocol X", or "launch protocol X".
- SAVE_PROTOCOL: {{"name": "rest"}}
  Use when user says "save that as protocol X", "add a protocol named X for what you just did",
  "create protocol X for that", or similar. Name is extracted from the command.
- LIST_PROTOCOLS: {{}}
  Use when user asks "what protocols do I have", "list my protocols", "show protocols".
- MEMORY_OP: {{"store": "<store>", "op": "<op>", "target": "<name>", "value": "<value>", "extra": {{}}}}
  Use for ANY query or edit of NOVA's internal memory/brain. Examples:
    "what folders do you know"            → store=locations, op=list, target=""
    "forget the internship path"          → store=locations, op=delete, target="internship"
    "update internship path to C:/new"    → store=locations, op=update, target="internship", value="C:/new"
    "what apps have you learned"          → store=apps, op=list, target=""
    "forget ravenfield"                   → store=apps, op=delete, target="ravenfield"
    "list all protocols"                  → store=protocols, op=list, target=""
    "show me the work protocol"           → store=protocols, op=show, target="work"
    "delete the rest protocol"            → store=protocols, op=delete, target="rest"
    "rename work protocol to focus"       → store=protocols, op=rename, target="work", value="focus"
    "add a step to work protocol"         → store=protocols, op=add step, target="work", value=""
    "remove step 2 from rest protocol"    → store=protocols, op=remove step, target="rest", extra={{"step_number": "2"}}
    "what do you know about me"           → store=profile, op=show, target=""
    "change my title to Boss"             → store=profile, op=set, target="title", value="Boss"
    "add a preference: always be brief"   → store=profile, op=add preference, target="", value="always be brief"
    "remove preference 2"                 → store=profile, op=remove, target="2"
    "what are my preferences"             → store=preferences, op=list, target=""
  Valid stores: protocols, locations, apps, profile, preferences
  Valid ops: list, show, delete, forget, rename, add, add step, remove step, set, update, edit, change, add preference
- WORKSPACE_LOAD: {{"name": "dev"}}
  Load a saved workspace (opens all its apps/folders/urls).
  Use for: "load my dev workspace", "open my chill setup", "launch morning workspace"
- WORKSPACE_SAVE: {{"name": "dev", "snapshot": false}}
  Save a new workspace. Set snapshot=true if user says "save what I have open now" / "save current state".
  Use for: "save this as my dev workspace", "create a workspace called chill"
- WORKSPACE_OP:  {{"op": "list|show|delete|rename|add|remove item", "name": "dev", "item_type": "app|folder|url|vscode", "item": "chrome", "value": ""}}
  Use for: "list workspaces", "show dev workspace", "delete chill workspace",
           "rename dev to focus", "add chrome to dev workspace", "remove spotify from chill"
- SAVE_URL:      {{"name": "dev server", "url": "localhost:3000"}}
  Save a named URL shortcut. Use for: "remember my dev server is localhost:3000",
  "save github.com as my github", "note that my portfolio is at mysite.com"
- OPEN_URL_SHORTCUT: {{"name": "dev server"}}
  Open a previously saved URL by name. Use for: "open my dev server", "go to my github",
  "open portfolio" — when the name matches a saved URL shortcut.
- URL_OP:        {{"op": "list|delete", "name": "dev server", "value": ""}}
  Use for: "what urls do I have saved", "forget my dev server url", "show saved urls"
- SEARCH_HISTORY_QUERY: {{"keyword": "", "search_type": ""}}
  Query search history. keyword=word to search for, search_type="google"|"youtube"|"url"|"images"|"" for all.
  Use for: "what have I been searching?", "show my youtube history",
           "what was that nodejs thing I searched?", "find my recent google searches about react"
- PERSONALITY_CHANGE: {{"field": "title", "value": "Boss"}}
  Apply a tone/personality change that persists. field can be "title", "name", "role",
  or a free-form preference description (put in field, leave value empty).
  Use for: "stop calling me Sir", "call me Boss from now on", "be more concise",
           "always ask before opening the browser", "change my title to Boss",
           "don't use formal language", "be more casual"
- PLAN:          {{"goal": "the user's full goal text"}}
  Use PLAN when steps depend on each other's output. Examples:
    "search for X and tell me about it"    → PLAN (search then answer based on results)
    "search for X and tell me what's new"  → PLAN
    "find Y and open it"                   → PLAN
  Do NOT use PLAN for independent parallel actions ("open chrome and notepad") — use an array for those.
- RESEARCH:      {{"topic": "the subject to research", "depth": "standard"}}
  Use when user asks NOVA to research a topic autonomously and save the findings.
  Examples: "research quantum computing", "look into the latest AI models and save a summary",
  "do some research on electric vehicles", "find out everything about X and write it up"
  NOVA will search multiple sources, read the results with vision, synthesise a report, and save it to a file.

Rules:
- For ANSWER (questions, math, general knowledge answerable from training data): set needs_response=true and put the answer in response_text
- Use SEARCH_GOOGLE (not ANSWER) when the question needs real-time or current data: prices, news, today's weather,
  live scores, current version of software, recent events, anything that changes day to day.
  Examples: "what's the price of X", "what happened today", "latest news on Y", "is Z down right now"
- Use RESEARCH (not ANSWER or SEARCH_GOOGLE) only when the user explicitly asks NOVA to compile, save, or write up findings.
  Examples: "research X and save it", "look into Y and write a report", "find everything about Z"
  Do NOT use RESEARCH for a simple question, even a complex one — use ANSWER or SEARCH_GOOGLE.
- For all system actions: needs_response=false, response_text=""
- If unsure: use UNKNOWN with needs_response=true and a helpful response_text
- If the command contains multiple independent actions, return a JSON ARRAY of intent objects, one per action.
  Examples:
    "open chrome and open notepad" → [{{OPEN_APP chrome}}, {{OPEN_APP notepad}}]
    "open vscode and open file manager and open youtube" → [{{OPEN_APP vscode}}, {{OPEN_APP file explorer}}, {{OPEN_YOUTUBE query=""}}]
    "open youtube and search for nodejs setup" → [{{OPEN_YOUTUBE query="nodejs setup"}}]  ← single intent, query goes in OPEN_YOUTUBE
    "open vscode and open youtube and search python" → [{{OPEN_APP vscode}}, {{OPEN_YOUTUBE query="python"}}]
  Note: "open youtube and search X" is ONE OPEN_YOUTUBE action with query="X", not two separate actions.
- If the command is a multi-step goal where steps depend on each other's output, return a single PLAN object
- "search X and tell me about it" → PLAN with goal="search X and tell me about it"
- For a single action, return a single JSON object (not an array)
- Return ONLY the JSON object or array — no explanation, no markdown fences
"""


# Actions that always stay local — never need Gemini's breadth
_LOCAL_ONLY_ACTIONS = {
    "OPEN_APP", "CLOSE_APP", "OPEN_URL", "SEARCH_GOOGLE", "OPEN_YOUTUBE",
    "CREATE_FOLDER", "CREATE_FILE", "DELETE", "MOVE_FILE", "OPEN_FILE",
    "LIST_FILES", "OPEN_FOLDER", "OPEN_IN_VSCODE", "FIND_FOLDER", "SEARCH_IMAGES",
    "SCREENSHOT", "SET_VOLUME", "LOCK", "SHUTDOWN", "RESTART", "MINIMIZE_ALL",
    "CLIPBOARD_READ", "CLIPBOARD_WRITE", "CLIPBOARD_SEARCH", "CLIPBOARD_PASTE", "CLIPBOARD_CLEAR",
    "EXECUTE_PROTOCOL", "SAVE_PROTOCOL", "LIST_PROTOCOLS", "MEMORY_OP",
    "WORKSPACE_LOAD", "WORKSPACE_SAVE", "WORKSPACE_OP",
    "SAVE_URL", "OPEN_URL_SHORTCUT", "URL_OP",
    "SEARCH_HISTORY_QUERY", "PERSONALITY_CHANGE", "WRITE_FILE",
    "UNKNOWN",
}
# Actions that benefit from Gemini's knowledge / vision / grounding
_GEMINI_PREFERRED_ACTIONS = {"ANSWER", "RESEARCH", "READ_SCREEN", "READ_NEWS", "PLAN"}


class OllamaBackend:
    """Lightweight Ollama REST client — no extra dependencies."""

    def __init__(self, model: str = "llama3.2:3b", host: str = "http://localhost:11434"):
        self.model = model
        self.host = host.rstrip("/")

    def is_available(self) -> bool:
        try:
            urllib.request.urlopen(f"{self.host}/api/tags", timeout=2)
            return True
        except Exception:
            return False

    def generate(self, prompt: str, timeout: float = 30.0) -> Optional[str]:
        """Send a prompt and return the response text, or None on failure."""
        import json as _json
        payload = _json.dumps({
            "model": self.model,
            "prompt": prompt,
            "stream": False,
            "options": {"temperature": 0.1},
        }).encode()

        req = urllib.request.Request(
            f"{self.host}/api/generate",
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = _json.loads(resp.read())
                return data.get("response", "").strip()
        except urllib.error.URLError as e:
            logger.warning(f"Ollama request failed: {e}")
            return None
        except Exception as e:
            logger.warning(f"Ollama unexpected error: {e}")
            return None


class LLMManager:
    """Dual-backend LLM client — routes between Ollama (local) and Gemini."""

    def __init__(self, config: LLMConfig, user_profile: Optional["UserProfileConfig"] = None):
        """
        Initialize both backends.

        Args:
            config: LLMConfig with model name, retry settings, backend preference.
            user_profile: Optional UserProfileConfig for system context injection.

        Raises:
            EnvironmentError: If GEMINI_API_KEY is not set and backend needs Gemini.
        """
        from core import session_memory as _sm
        from core import context_graph as _cg
        api_key = get_gemini_api_key()
        self.client = genai.Client(api_key=api_key)
        self.config = config
        self._last_call_time = 0.0
        self._user_profile = user_profile
        _mem_block = "\n\n".join(filter(None, [_sm.get_context_block(), _cg.get_context_block()]))
        self._system_context = _build_system_context(user_profile, _mem_block) if user_profile else _mem_block
        self._ollama = OllamaBackend(model=config.ollama_model)
        self._ollama_available: Optional[bool] = None  # lazy-checked on first use
        logger.info(f"LLM manager initialized (gemini: {config.model}, ollama: {config.ollama_model}, backend: {config.backend})")
        if config.backend in ("local", "auto"):
            threading.Thread(target=self._warmup_ollama, daemon=True, name="ollama-warmup").start()

    def _use_local(self, action_hint: Optional[str] = None) -> bool:
        """
        Decide whether to use Ollama for this call.

        auto  → local if action is OS-only AND ollama is up; Gemini otherwise
        local → always local (falls back to Gemini if ollama is down)
        gemini→ always Gemini
        """
        backend = self.config.backend
        if backend == "gemini":
            return False
        if backend == "local":
            return self._ollama_ok()
        # auto
        if action_hint and action_hint in _GEMINI_PREFERRED_ACTIONS:
            return False
        return self._ollama_ok()

    def _ollama_ok(self) -> bool:
        if self._ollama_available is None:
            self._ollama_available = self._ollama.is_available()
            if self._ollama_available:
                logger.info("Ollama is available — using local backend")
            else:
                logger.warning("Ollama not reachable — falling back to Gemini")
        return self._ollama_available

    def set_backend(self, backend: str) -> None:
        """Hot-swap backend at runtime (called from HUD toggle)."""
        self.config.backend = backend
        self._ollama_available = None  # re-probe on next call
        logger.info(f"LLM backend set to: {backend}")
        if backend in ("local", "auto"):
            threading.Thread(target=self._warmup_ollama, daemon=True, name="ollama-warmup").start()

    def _warmup_ollama(self) -> None:
        """Send a minimal prompt to load the model into VRAM before first real command."""
        try:
            result = self._ollama.generate("hi", timeout=30.0)
            if result is not None:
                self._ollama_available = True
                logger.info("Ollama warmup complete — model is hot")
            else:
                self._ollama_available = False
                logger.warning("Ollama warmup failed — will fall back to Gemini")
        except Exception as e:
            logger.warning(f"Ollama warmup error: {e}")

    def reload_profile(self, profile: "UserProfileConfig") -> None:
        """Hot-reload user profile into system context — no restart needed."""
        from core import session_memory as _sm
        from core import context_graph as _cg
        self._user_profile = profile
        _mem_block = "\n\n".join(filter(None, [_sm.get_context_block(), _cg.get_context_block()]))
        self._system_context = _build_system_context(profile, _mem_block)
        logger.info("LLM system context reloaded with updated profile")

    def get_intents(self, command_text: str, context: str = "") -> list[dict]:
        """
        Extract structured intent(s) from a user voice command.
        Always returns a list — single actions return a one-element list.

        Args:
            command_text: Transcribed user speech.
            context: Recent command history string from ContextManager.

        Returns:
            List of intent dicts: [{action, parameters, needs_response, response_text}, ...]
            Falls back to [UNKNOWN] on any failure.
        """
        if not command_text.strip():
            return [_FALLBACK_INTENT.copy()]

        system_block = (self._system_context + "\n\n") if self._system_context else ""
        prompt = system_block + _INTENT_PROMPT_TEMPLATE.format(
            context=context if context else "(no history yet)",
            command=command_text.strip(),
        )

        # Use local backend for intent parsing when appropriate
        if self._use_local():
            logger.debug("get_intents: using Ollama")
            raw = self._ollama.generate(prompt, timeout=max(self.config.timeout, 25.0))
            if raw is None:
                logger.warning("Ollama failed for get_intents — falling back to Gemini")
                self._ollama_available = False
                raw = self._call_with_retry(prompt)
        else:
            raw = self._call_with_retry(prompt)

        if raw is None or raw == "__NETWORK_ERROR__":
            logger.warning("LLM returned no response, using fallback")
            network_fallback = _FALLBACK_INTENT.copy()
            network_fallback["response_text"] = "I'm having trouble reaching the network right now."
            return [network_fallback]

        intents = self._parse_intent_response(raw)

        # Two-pass: always use a dedicated answer call for ANSWER intents.
        # The intent-parse prompt is tuned for command classification, not answering —
        # its response_text often reflects the automation-assistant persona and refuses
        # to answer questions. generate_response() uses a clean answer-focused prompt.
        if len(intents) == 1 and intents[0]["action"] == "ANSWER":
            logger.debug("ANSWER intent — making dedicated answer call")
            intents[0]["response_text"] = self.generate_response(command_text.strip(), context)
            intents[0]["needs_response"] = True

        return intents

    def generate_response(self, query: str, context: str = "", length_hint: str = "auto") -> str:
        """
        Generate a plain-text answer for information queries.

        Args:
            query: The user's question.
            context: Recent command history.
            length_hint: "brief" (1-2 sentences), "full" (up to 4), or "auto" (default 1-3).

        Returns:
            Answer string, or error message on failure.
        """
        import datetime
        now = datetime.datetime.now()
        today = now.strftime("%B %d, %Y")
        current_time = now.strftime("%I:%M %p")
        system_block = (self._system_context + "\n\n") if self._system_context else ""
        prompt = (
            f"{system_block}"
            f"Respond to the following input as NOVA — an intelligent, witty voice assistant in the style of JARVIS.\n"
            f"The user is on Windows 11. All system/OS answers must be Windows-specific — never give Mac or Linux instructions.\n"
            f"Rules:\n"
            f"- Plain spoken language only — no markdown, no bullet points, no numbered lists\n"
            f"- Aim for 1-3 sentences per question. If there are multiple questions, answer each one naturally in sequence.\n"
            f"- Use first-person active voice: 'FastAPI is...' not 'FastAPI can be described as...'\n"
            f"- Be informative and natural — like a sharp colleague, not a search engine\n"
            f"- For greetings or small talk (e.g. 'good evening', 'how are you'), respond warmly and in character — don't deflect\n"
            f"- For 'how are the systems' or similar status questions, give a brief witty system-status reply\n"
            f"- For time/date questions: today is {today}, current time is {current_time} — always use these exact values\n"
            f"- No hedging phrases: never use 'It's worth noting', 'Generally speaking', 'In summary', 'Essentially', 'Basically'\n"
            f"- No filler endings: NEVER end with 'Is there anything else I can help you with?', 'Let me know if you need anything else', 'Feel free to ask', or any similar closing offer\n"
            f"- If you don't know, say so in one sentence\n"
            + (f"- Respond in 1-2 sentences maximum.\n" if length_hint == "brief"
               else f"- You may use up to 4 sentences if the topic warrants it.\n" if length_hint == "full"
               else "")
            +
            f"- If the input refers to something from conversation history, use that context naturally\n\n"
            f"Conversation history (most recent last):\n{context if context else 'none'}\n\n"
            f"Input: {query}"
        )

        # Identity/self-referential questions must use plain call — grounding
        # searches the web and finds other "NOVA" projects, overriding config.
        identity_keywords = ("who made you", "who built you", "who created you",
                             "who are you", "what are you", "your name", "who's nova")
        is_identity = any(kw in query.lower() for kw in identity_keywords)

        if self._use_local("ANSWER"):
            logger.debug("generate_response: using Ollama")
            response = self._ollama.generate(prompt, timeout=self.config.timeout)
            if response:
                return response.strip()
            logger.warning("Ollama failed for generate_response — falling back to Gemini")
            self._ollama_available = False

        # Gemini path
        use_grounding = not is_identity
        response = self._call_with_grounding(prompt) if use_grounding else self._call_with_retry(prompt)
        if response and response != "__NETWORK_ERROR__":
            return response.strip()
        if response == "__NETWORK_ERROR__":
            return "I'm having trouble reaching the network right now."
        return "Sorry, I couldn't get an answer right now."

    def rich_parse(self, text: str, context: str = "") -> Optional[dict]:
        """
        Parse a long conversational command into structured actions + context + suggestion.

        Used when the input is too natural/complex for regex or simple intent parse:
          "wake up nova, done playing games, mind opening my github to review commits"
          → intents:    [OPEN_URL_SHORTCUT "my github"]
          → context:    ["done playing games", "switching to work"]
          → suggestion: {"text": "Should I run the work protocol?", "action": "EXECUTE_PROTOCOL", "params": {"name": "work"}}

        Returns a dict with keys: intents, context_notes, suggestion
        Returns None on failure (caller falls back to get_intents).
        """
        system_block = (self._system_context + "\n\n") if self._system_context else ""
        prompt = (
            f"{system_block}"
            f"You are parsing a natural, conversational voice command from a Windows desktop user.\n"
            f"The user may include greetings, context about what they were doing, what they're switching to,\n"
            f"time references, and one or more actual commands — all in one sentence.\n\n"
            f"Recent history:\n{context if context else '(none)'}\n\n"
            f"Input: \"{text}\"\n\n"
            f"Return ONLY this JSON:\n"
            f"{{\n"
            f'  "intents": [...],\n'
            f'  "context_notes": ["string", ...],\n'
            f'  "suggestion": {{"text": "...", "action": "...", "params": {{}}}} or null\n'
            f"}}\n\n"
            f"VALID ACTIONS (use ONLY these exact names — never invent new ones):\n"
            f"  OPEN_APP            {{\"app\": \"chrome\"}}                     open a desktop application by name\n"
            f"  OPEN_URL_SHORTCUT   {{\"name\": \"my github\"}}                 open a saved URL/website/shortcut by name\n"
            f"                      Use for: websites, saved URLs, 'my github', 'my portfolio', 'dev server'\n"
            f"                      ALWAYS use this (not OPEN_APP) when opening a website or URL shortcut\n"
            f"  OPEN_FOLDER         {{\"path\": \"nova\"}}                       open a folder in Explorer\n"
            f"  OPEN_IN_VSCODE      {{\"path\": \"nova\"}}                       open a folder/project in VS Code\n"
            f"  SEARCH_GOOGLE       {{\"query\": \"...\"}}                       search Google\n"
            f"  EXECUTE_PROTOCOL    {{\"name\": \"work\"}}                       run a saved protocol\n"
            f"                      Known protocols: work, rest, focus, dev, morning, research mode, shutdown routine\n"
            f"  WORKSPACE_LOAD      {{\"name\": \"dev\"}}                        load a saved workspace\n"
            f"  SET_VOLUME          {{\"level\": 50}}                           set system volume (0-100)\n"
            f"  RESEARCH            {{\"topic\": \"...\", \"depth\": \"standard\"}} research a topic autonomously\n"
            f"  SCREENSHOT          {{}}                                        take a screenshot\n"
            f"  LOCK                {{}}                                        lock the screen\n"
            f"  ANSWER              needs_response=true, response_text=\"...\"   answer a knowledge question\n\n"
            f"ROUTING RULES (critical):\n"
            f"- 'open my github' / 'open dev server' / 'open notion' → OPEN_URL_SHORTCUT, NOT OPEN_APP\n"
            f"- 'open chrome' / 'open discord' / 'open spotify' → OPEN_APP\n"
            f"- 'open nova folder' / 'open projects' → OPEN_FOLDER\n"
            f"- 'open nova in vscode' / 'open my project in code' → OPEN_IN_VSCODE\n"
            f"- switching to work/code → suggest EXECUTE_PROTOCOL name=work or name=dev\n"
            f"- done working/gaming → suggest EXECUTE_PROTOCOL name=rest\n"
            f"- for X hours → suggest EXECUTE_PROTOCOL name=focus\n\n"
            f"INTENT FORMAT: {{\"action\": \"ACTION_NAME\", \"parameters\": {{}}, \"needs_response\": false, \"response_text\": \"\"}}\n"
            f"SUGGESTION FORMAT: {{\"text\": \"spoken question\", \"action\": \"ACTION_NAME\", \"params\": {{}}}}\n\n"
            f"Rules:\n"
            f"- intents: extract ONLY explicit commands. Ignore greetings, filler, context statements.\n"
            f"- context_notes: max 3 short strings — what user was doing, switching to, time references.\n"
            f"- suggestion: ONE offer based on context signals. null if no strong signal.\n"
            f"- Return ONLY the JSON. No explanation.\n"
        )

        raw = self._call_with_retry(prompt)
        if not raw or raw == "__NETWORK_ERROR__":
            return None

        try:
            import json as _json
            cleaned = raw.strip().strip("`").strip()
            if cleaned.lower().startswith("json"):
                cleaned = cleaned[4:].strip()
            data = _json.loads(cleaned)
            # Validate structure
            if "intents" not in data:
                return None
            if not isinstance(data["intents"], list):
                return None
            # Filter out intents with invalid action names — Gemini sometimes invents them
            data["intents"] = [
                i for i in data["intents"]
                if i.get("action") in VALID_ACTIONS
            ]
            # Validate suggestion action too
            sug = data.get("suggestion")
            if sug and sug.get("action") not in VALID_ACTIONS:
                logger.debug(f"rich_parse: invalid suggestion action '{sug.get('action')}' — cleared")
                data["suggestion"] = None
            return data
        except Exception as e:
            logger.debug(f"rich_parse: JSON parse failed — {e}")
            return None

    def create_plan(self, goal: str, context: str = "") -> list[dict]:
        """
        Decompose a multi-step goal into an ordered list of action steps.
        Returns a list of intent dicts (same schema as get_intents output).
        Max 6 steps. Falls back to [UNKNOWN] on any failure.

        Args:
            goal: The user's high-level goal.
            context: Recent command history string from ContextManager.

        Returns:
            List of intent dicts to execute sequentially.
        """
        system_block = (self._system_context + "\n\n") if self._system_context else ""
        prompt = (
            f"{system_block}"
            f"You are NOVA's planning engine. Decompose the following goal into at most 6 sequential action steps.\n"
            f"Return ONLY a JSON array of intent objects. Each object must have this shape:\n"
            f'  {{"action": "<ACTION>", "parameters": {{}}, "needs_response": false, "response_text": ""}}\n\n'
            f"Action parameter schemas (fill ALL required fields):\n"
            f'- OPEN_APP:      {{"app": "chrome"}}          (lowercase app name, required)\n'
            f'- CLOSE_APP:     {{"app": "chrome"}}\n'
            f'- OPEN_URL:      {{"url": "https://..."}}\n'
            f'- SEARCH_GOOGLE: {{"query": "search terms"}}  (full query text, required)\n'
            f'- OPEN_YOUTUBE:  {{"query": "optional search"}}\n'
            f'- CREATE_FOLDER: {{"path": "Desktop/FolderName"}}\n'
            f'- CREATE_FILE:   {{"path": "Desktop/filename.txt"}}\n'
            f'- DELETE:        {{"path": "Desktop/something"}}\n'
            f'- MOVE_FILE:     {{"src": "source/path", "dst": "destination/path"}}\n'
            f'- OPEN_FILE:     {{"path": "Desktop/file.txt"}}\n'
            f'- OPEN_FOLDER:   {{"path": "downloads"}}  (opens folder in Explorer; supports location aliases)\n'
            f'- OPEN_IN_VSCODE: {{"path": "nova"}}      (opens a folder or file in VS Code)\n'
            f'- SEARCH_IMAGES: {{"query": "cats"}}      (opens Google Images in Chrome)\n'
            f'- LIST_FILES:    {{"directory": "Downloads", "pattern": "*.pdf"}}\n'
            f'- SCREENSHOT:    {{}}\n'
            f'- SET_VOLUME:    {{"level": 50}}\n'
            f'- LOCK/SHUTDOWN/RESTART/MINIMIZE_ALL: {{}}\n'
            f'- CLIPBOARD_READ/CLIPBOARD_SEARCH/CLIPBOARD_CLEAR: {{}}\n'
            f'- CLIPBOARD_WRITE: {{"text": "exact text to copy"}}  (required)\n'
            f'- CLIPBOARD_PASTE: {{"app": "app name or empty string"}}\n'
            f'- ANSWER: {{"needs_response": true, "response_text": "your full answer here"}}'
            f'  (use ONLY for goals that do not require opening a browser — pure knowledge questions)\n'
            f'- READ_SCREEN: {{"question": "what to look for on screen", "topic": "the subject being researched"}}'
            f'  PREFERRED for any goal like "search X and tell me about it" — use after SEARCH_GOOGLE so NOVA reads the actual browser results\n'
            f'- READ_NEWS: {{"topic": "tech"}}'
            f'  Use when goal involves reading/summarizing news. Valid topics: tech, ai, world, markets, finance, sports, weather, science, crypto.\n'
            f'- WRITE_FILE: {{"path": "~/research/topic.txt", "content": "{{prev_result}}"}}'
            f'  Write text content to a file. Use {{prev_result}} as content when saving output from a previous step.\n'
            f'- EXECUTE_PROTOCOL: {{"name": "rest"}}  Use when goal is to run a named protocol.\n\n'
            f"Rules:\n"
            f"- Always fill required parameters with concrete values from the goal — never leave them empty.\n"
            f'- Use "{{prev_result}}" as a parameter value only when the step genuinely needs runtime output '
            f"from the previous step (e.g. a file path returned by LIST_FILES).\n"
            f"- For goals like 'search X then search Y', hardcode both queries — do NOT use {{prev_result}}.\n"
            f"- For 'search X and tell me about it' or 'search X and tell me what's new': "
            f"step 1 = SEARCH_GOOGLE query='X', step 2 = READ_SCREEN question='What are the results?' topic='X'. "
            f"This is ALWAYS preferred over a blind ANSWER step when a search was just performed.\n"
            f"- Do NOT nest PLAN actions inside the plan.\n"
            f"- Return ONLY the JSON array — no explanation, no markdown fences.\n\n"
            f"Recent context:\n{context if context else 'none'}\n\n"
            f'Goal: "{goal}"'
        )

        # PLAN is complex multi-step reasoning — always use Gemini
        raw = self._call_with_retry(prompt)
        if raw is None or raw == "__NETWORK_ERROR__":
            logger.warning("create_plan: LLM returned no response")
            return [_FALLBACK_INTENT.copy()]

        # Response must be an array
        parsed = self._parse_intent_response(raw)
        if not parsed or (len(parsed) == 1 and parsed[0]["action"] == "UNKNOWN"):
            logger.warning(f"create_plan: could not parse plan for goal: {goal[:80]}")
            return [_FALLBACK_INTENT.copy()]

        logger.info(f"create_plan: {len(parsed)} steps for goal: '{goal[:60]}'")
        return parsed

    def read_screen(self, question: str, topic: str = "") -> str:
        """
        Capture the current screen and ask Gemini Vision a question about it.

        Args:
            question: What the user wants to know about the screen.
            topic: Optional — the search/subject context (e.g. "augmented AI").
                   When provided, Gemini focuses its summary on this topic.

        Returns:
            Plain-text answer string, spoken aloud by TTS.
        """
        from system_control.screen_reader import capture_screen_as_bytes
        from google.genai import types as genai_types

        img_bytes = capture_screen_as_bytes()
        if img_bytes is None:
            return "I couldn't capture the screen."

        system_block = (self._system_context + "\n\n") if self._system_context else ""

        if topic:
            focus = (
                f"The user searched for \"{topic}\" and wants to know about it. "
                f"Read the Google search results page and answer the question about \"{topic}\". "
                f"Priority order for content to use: 1) AI Overview box at the top, 2) featured snippet, 3) top organic result. "
                f"Ignore sponsored/shopping results, ads, and sidebar company listings. "
                f"Answer in 2-4 sentences of real factual content. "
                f"CRITICAL: Start your answer directly with the subject. Never start with 'Based on', 'According to', "
                f"'I can see', 'I notice', 'It looks like', 'The results show', or any similar opener. "
                f"Wrong: 'Based on the results, iPhone 17 costs...'  Right: 'The iPhone 17 starts at...'"
            )
        else:
            focus = (
                f"The user asked: \"{question}\". "
                f"Answer directly based on what's on screen. "
                f"Never start with 'I can see', 'Based on', 'It looks like', or any narration opener. "
                f"Just answer the question in 2-3 sentences."
            )

        prompt_text = (
            f"{system_block}"
            f"You are NOVA, a Windows desktop voice assistant. {focus} "
            f"ALWAYS respond in English only, regardless of any other language on the page. "
            f"Plain text only — no markdown, no bullet points. Natural spoken English."
        )

        elapsed = time.time() - self._last_call_time
        if elapsed < 1.0:
            time.sleep(1.0 - elapsed)

        try:
            self._last_call_time = time.time()
            response = self.client.models.generate_content(
                model=self.config.model,
                contents=[
                    genai_types.Part.from_bytes(data=img_bytes, mime_type="image/jpeg"),
                    prompt_text,
                ],
            )
            return response.text.strip()
        except Exception as e:
            logger.error(f"Vision call failed: {e}")
            return "I had trouble reading the screen."

    def read_multi_screen(
        self,
        image_bytes_list: list[bytes],
        question: str,
        topic: str = "",
        mode: str = "news",
    ) -> str:
        """
        Send multiple scroll-frame screenshots to Gemini Vision for a unified spoken summary.

        Args:
            image_bytes_list: List of JPEG bytes captured by web_reader.capture_scroll_screenshots.
            question: What to ask about the combined screenshots.
            topic: Subject context (e.g. "tech", "ai") to focus the summary.
            mode: "news" shapes prompt for top-story extraction.

        Returns:
            Plain-text spoken summary, 2-4 sentences.
        """
        from google.genai import types as genai_types

        if not image_bytes_list:
            return "I couldn't capture any screenshots to read."

        system_block = (self._system_context + "\n\n") if self._system_context else ""
        topic_clause = f" Focus specifically on {topic} stories." if topic else ""

        if mode == "news":
            prompt_text = (
                f"{system_block}"
                f"You are NOVA, a voice assistant. These screenshots show a news page that was scrolled "
                f"from top to bottom — the images represent the full visible content of the page.{topic_clause}\n\n"
                f"Your task: identify the 3-5 most prominent headlines or stories visible across all the screenshots "
                f"and deliver a concise spoken briefing in exactly 3 sentences.\n\n"
                f"Rules:\n"
                f"- Plain spoken English only — no markdown, no bullet points, no numbered lists\n"
                f"- Do NOT start with 'Based on', 'According to', 'I can see', 'I notice', 'It looks like', "
                f"'The page shows', or any narration opener\n"
                f"- Start directly with the news content: e.g. 'Here are the top stories...' or name the first story directly\n"
                f"- Speak naturally, as if briefing someone who hasn't seen the page\n"
                f"- 3 sentences maximum\n"
                f"- ALWAYS respond in English only, regardless of any other language on the page"
            )
        elif mode == "research":
            prompt_text = (
                f"{system_block}"
                f"You are NOVA's research engine. These screenshots show Google search results "
                f"for the query about: {topic or question}.\n\n"
                f"Extract every useful fact, statistic, name, date, or insight visible across all frames. "
                f"Write a dense bullet-point list of raw findings — no summaries, no opinions, just facts. "
                f"Plain text, one fact per line starting with '- '. Respond in English only."
            )
        else:
            prompt_text = (
                f"{system_block}"
                f"You are NOVA, a voice assistant. The user asked: \"{question}\"\n"
                f"These screenshots show a web page scrolled from top to bottom.{topic_clause} "
                f"Answer in 2-4 sentences. Plain text only — no markdown. "
                f"Do NOT start with 'Based on', 'I can see', or any narration opener. "
                f"ALWAYS respond in English."
            )

        elapsed = time.time() - self._last_call_time
        if elapsed < 1.0:
            time.sleep(1.0 - elapsed)

        try:
            self._last_call_time = time.time()
            contents = [
                genai_types.Part.from_bytes(data=img, mime_type="image/jpeg")
                for img in image_bytes_list
            ]
            contents.append(prompt_text)
            response = self.client.models.generate_content(
                model=self.config.model,
                contents=contents,
            )
            return response.text.strip()
        except Exception as e:
            logger.error(f"Multi-screen vision call failed: {e}")
            return "I had trouble reading the page."

    def plan_research(self, topic: str) -> list[dict]:
        """
        Ask Gemini to decide the research strategy for a topic.
        Returns a list of source dicts:
          [{"query": str, "source_hint": str, "why": str}, ...]

        source_hint guides what kind of result to click into:
          "wikipedia"  — open the Wikipedia article directly
          "article"    — click the top news/blog article
          "official"   — manufacturer / official site
          "results"    — read Google results page only (no click-through)
        """
        system_block = (self._system_context + "\n\n") if self._system_context else ""
        prompt = (
            f"{system_block}"
            f"You are a research strategist for NOVA, a desktop AI assistant. "
            f"The user wants to research: \"{topic}\"\n\n"
            f"Decide the best 3 search queries to run and what kind of source to read for each. "
            f"Return ONLY a JSON array with exactly 3 objects, each with this shape:\n"
            f'{{"query": "exact google search query", "source_hint": "wikipedia|article|official|results", "why": "one sentence reason"}}\n\n'
            f"Guidelines:\n"
            f"- CRITICAL: Every query MUST contain the exact phrase \"{topic}\" verbatim — do not paraphrase, reinterpret, or substitute synonyms\n"
            f"- query: a specific, targeted Google search built around the exact topic phrase\n"
            f"- source_hint 'wikipedia': use for foundational concepts, history, technical definitions\n"
            f"- source_hint 'article': use for recent news, opinion, analysis — click top article result\n"
            f"- source_hint 'official': use for products, companies, specs — click official site\n"
            f"- source_hint 'results': just read the Google results page (titles + snippets), don't click\n"
            f"- Vary the angles: overview, recent news, deep technical — but always on the exact topic\n"
            f"- Think about what a knowledgeable person would actually want to know about \"{topic}\"\n"
            f"Return ONLY the JSON array. No explanation. No markdown."
        )
        raw = self._call_with_retry(prompt)
        if not raw or raw == "__NETWORK_ERROR__":
            # Fallback to generic queries
            return [
                {"query": topic, "source_hint": "results", "why": "overview"},
                {"query": f"{topic} latest 2025", "source_hint": "article", "why": "recent developments"},
                {"query": f"{topic} explained", "source_hint": "wikipedia", "why": "foundational knowledge"},
            ]
        try:
            # Strip markdown fences if present
            cleaned = raw.strip().strip("`")
            if cleaned.startswith("json"):
                cleaned = cleaned[4:]
            import json as _json
            result = _json.loads(cleaned)
            if isinstance(result, list) and result:
                return result
        except Exception as e:
            logger.warning(f"plan_research parse failed: {e}")
        return [
            {"query": topic, "source_hint": "results", "why": "overview"},
            {"query": f"{topic} latest 2025", "source_hint": "article", "why": "recent"},
            {"query": f"{topic} explained", "source_hint": "wikipedia", "why": "foundational"},
        ]

    def synthesise_research(self, topic: str, raw_data: str) -> str:
        """
        Take raw bullet-point findings from multiple search captures and produce
        a structured research report suitable for saving to a .txt file.
        """
        import datetime
        system_block = (self._system_context + "\n\n") if self._system_context else ""
        date_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
        prompt = (
            f"{system_block}"
            f"You are NOVA's research synthesiser. The following raw findings were collected "
            f"by searching Google for information about: \"{topic}\"\n\n"
            f"RAW DATA:\n{raw_data[:6000]}\n\n"
            f"Write a clean, well-structured research report. Use this format:\n"
            f"RESEARCH REPORT: {topic.upper()}\n"
            f"Generated by NOVA on {date_str}\n"
            f"{'='*60}\n\n"
            f"SUMMARY\n(3-4 sentences covering the most important points)\n\n"
            f"KEY FINDINGS\n(bullet points — concrete facts, stats, names, dates)\n\n"
            f"LATEST DEVELOPMENTS\n(what's new or changed recently)\n\n"
            f"FURTHER READING\n(topics or queries worth exploring next)\n\n"
            f"Rules: Plain text only, no markdown symbols like ** or ##. "
            f"Be dense and informative. Write in English."
        )
        result = self._call_with_retry(prompt)
        if result and result != "__NETWORK_ERROR__":
            return result.strip()
        return f"RESEARCH REPORT: {topic.upper()}\nGenerated by NOVA on {date_str}\n\nData collection succeeded but synthesis failed. Raw findings:\n\n{raw_data}"

    def _call_with_retry(self, prompt: str) -> Optional[str]:
        """
        Call Gemini with exponential backoff on failure.
        Enforces a minimum 1-second gap between calls to respect rate limits.

        Args:
            prompt: The full prompt string.

        Returns:
            Response text, or None if all retries are exhausted.
        """
        # Rate limiting: ensure minimum gap between API calls
        elapsed = time.time() - self._last_call_time
        if elapsed < 1.0:
            time.sleep(1.0 - elapsed)

        delay = self.config.retry_delay
        for attempt in range(1, self.config.max_retries + 1):
            try:
                self._last_call_time = time.time()
                response = self.client.models.generate_content(
                    model=self.config.model,
                    contents=prompt,
                )
                return response.text

            except Exception as e:
                is_rate_limit = "429" in str(e) or "RESOURCE_EXHAUSTED" in str(e)
                logger.warning(f"Gemini API attempt {attempt}/{self.config.max_retries} failed: {e}")
                if attempt < self.config.max_retries:
                    wait = delay if is_rate_limit else min(delay, 4.0)
                    logger.debug(f"Retrying in {wait:.1f}s{'  (rate limit)' if is_rate_limit else ''}...")
                    time.sleep(wait)
                    delay *= 2

        logger.warning("All Gemini API retry attempts exhausted")
        return "__NETWORK_ERROR__"

    def _call_with_grounding(self, prompt: str) -> Optional[str]:
        """
        Call Gemini with Google Search grounding enabled.
        Used for answer queries so Gemini can pull live/recent information.
        Falls back to a plain call if grounding fails.

        Args:
            prompt: The full prompt string.

        Returns:
            Response text, or None on failure.
        """
        from google.genai import types

        elapsed = time.time() - self._last_call_time
        if elapsed < 1.0:
            time.sleep(1.0 - elapsed)

        try:
            self._last_call_time = time.time()
            response = self.client.models.generate_content(
                model=self.config.model,
                contents=prompt,
                config=types.GenerateContentConfig(
                    tools=[types.Tool(google_search=types.GoogleSearch())],
                ),
            )
            return response.text

        except Exception as e:
            is_rate_limit = "429" in str(e) or "RESOURCE_EXHAUSTED" in str(e)
            logger.warning(f"Grounded Gemini call failed: {e}")
            if is_rate_limit:
                # Don't retry on rate limit — return error so caller can surface it cleanly
                return "__NETWORK_ERROR__"
            # Non-rate-limit failure: fall back to plain call (one attempt only)
            logger.warning("Grounded call failed — falling back to plain call")
            return self._call_with_retry(prompt)

    def _validate_intent(self, data: dict) -> dict:
        """Validate and sanitize a single intent dict."""
        action = data.get("action", "UNKNOWN")
        if action not in VALID_ACTIONS:
            logger.warning(f"Unknown action from LLM: '{action}', defaulting to UNKNOWN")
            action = "UNKNOWN"

        return {
            "action": action,
            "parameters": data.get("parameters", {}),
            "needs_response": bool(data.get("needs_response", False)),
            "response_text": str(data.get("response_text", "")),
        }

    def _parse_intent_response(self, raw: str) -> list[dict]:
        """
        Parse Gemini's response into a list of validated intent dicts.

        Handles:
        - Single JSON object  → [intent]
        - JSON array          → [intent, intent, ...]
        - Markdown code fences
        - Trailing text after closing brace/bracket

        Args:
            raw: Raw text response from Gemini.

        Returns:
            List of validated intent dicts. Falls back to [UNKNOWN] on parse error.
        """
        text = raw.strip()

        # Strip markdown code fences if present
        if text.startswith("```"):
            lines = text.split("\n")
            inner_lines = []
            in_block = False
            for line in lines:
                if line.startswith("```") and not in_block:
                    in_block = True
                    continue
                if line.startswith("```") and in_block:
                    break
                if in_block:
                    inner_lines.append(line)
            text = "\n".join(inner_lines).strip()

        # Determine if array or object and truncate cleanly
        is_array = text.startswith("[")
        if is_array:
            last_bracket = text.rfind("]")
            if last_bracket != -1:
                text = text[: last_bracket + 1]
        else:
            last_brace = text.rfind("}")
            if last_brace != -1:
                text = text[: last_brace + 1]

        try:
            data = json.loads(text)
        except json.JSONDecodeError as e:
            logger.warning(f"JSON parse error: {e}\nRaw response: {raw[:200]}")
            return [_FALLBACK_INTENT.copy()]

        if isinstance(data, list):
            return [self._validate_intent(d) for d in data if isinstance(d, dict)]
        else:
            return [self._validate_intent(data)]


if __name__ == "__main__":
    from config.settings import load_config

    config = load_config()
    llm = LLMManager(config.llm)

    test_commands = [
        "open chrome",
        "search for Python tutorials",
        "what is the capital of France",
        "create a folder called Projects on the desktop",
        "set volume to 50",
        "open notepad and open calculator",
        "close chrome and close notepad",
    ]

    for cmd in test_commands:
        print(f"\nCommand: '{cmd}'")
        intents = llm.get_intents(cmd)
        print(f"Intents ({len(intents)}): {json.dumps(intents, indent=2)}")
