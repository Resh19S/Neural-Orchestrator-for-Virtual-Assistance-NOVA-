"""
Input Preprocessor
Normalizes raw user input before regex matching or LLM routing.

Handles:
  - Politeness wrapper stripping ("can you", "could you please", "thanks")
  - Pronoun resolution ("open it", "open that") from recent context
  - Hyphen/underscore/space unification in potential folder/app names
  - Filler word removal at sentence boundaries
  - Intent extraction: strips context/info preamble from compound sentences,
    saves extracted context to session memory + context graph automatically
"""

import re
import logging
from typing import Optional

logger = logging.getLogger(__name__)

# Politeness prefixes to strip from the start of commands
_POLITENESS_PREFIX = re.compile(
    r"^(?:(?:can|could|would|will)\s+you\s+(?:please\s+)?|"
    r"please\s+|"
    r"(?:good\s+)?(?:morning|afternoon|evening|night)\s+nova,?\s*|"  # "good afternoon nova", "morning nova"
    r"(?:good\s+)?(?:morning|afternoon|evening|night),?\s+(?:nova,?\s+)?|"  # "good afternoon, open..."
    r"hey(?:\s+nova)?\s*,?\s+|"
    r"nova[\s,]+)",  # handles "nova," "nova, " "nova " "nova,im" all variants
    re.IGNORECASE,
)

# Politeness suffixes to strip from the end of commands
_POLITENESS_SUFFIX = re.compile(
    r"[,.]?\s*(?:please|thanks|thank\s+you|if\s+you\s+(?:can|could|don't\s+mind))\s*[.!?]?\s*$",
    re.IGNORECASE,
)

# Pronoun references that mean "the last found/opened thing"
_IT_THAT_PATTERN = re.compile(
    r"^(open|launch|show|go\s+to|edit|view)\s+(it|that|this|the\s+(?:folder|file|one|result|thing))\s*"
    r"(?:in\s+(?:vs\s*code|vscode|code))?\s*$",
    re.IGNORECASE,
)

# Inline location pronoun: "make X file in it", "create folder inside that"
_INLINE_IT_PATTERN = re.compile(
    r"\b(?:in|inside|into|within)\s+(it|that|this|there|the\s+(?:folder|directory|one))\s*$",
    re.IGNORECASE,
)

# Subject pronoun: "research on it", "search it", "summarise it"
# Replaces the trailing reference with the last subject.
# EXCLUDED: "more about this/that" — conversational reference to the previous response,
# not a command target. Also excluded: "tell me more" and similar continuations.
_SUBJECT_IT_PATTERN = re.compile(
    r"\b(?:on|about|regarding|for|of)\s+(it|that|the\s+(?:topic|subject|thing|one))\s*$"
    r"|^(?:(?:try\s+)?(?:search(?:ing)?(?:\s+for)?|google|look\s+up|research|summarise|summarize))"
    r"\s+(it|that|this|the\s+(?:topic|subject|thing|same\s+topic))\s*$",
    re.IGNORECASE,
)
# Guards against over-substitution: if the command contains "more" before the pronoun,
# it's a conversational continuation ("explain more about this") — skip substitution.
_SUBJECT_MORE_GUARD = re.compile(
    r"\bmore\b.+\b(?:this|that|it)\b|\b(?:explain|elaborate|tell\s+me|go\s+on|continue)\b",
    re.IGNORECASE,
)

# Common command verbs — used to correct first-word typos from Whisper
# Only the leading verb is corrected; the rest of the command is untouched.
_COMMAND_VERBS = [
    "open", "close", "search", "find", "list", "create", "make", "delete",
    "move", "run", "launch", "start", "load", "save", "read", "show",
    "play", "set", "lock", "take", "restart", "shutdown", "minimize",
]


def _correct_verb_typo(text: str) -> str:
    """
    If the first word looks like a typo of a known command verb (edit distance 1),
    replace it. Only touches the first word — never alters the rest of the command.
    Whisper commonly transposes/drops letters in short words: 'oprn', 'seach', 'opne'.
    """
    words = text.split()
    if not words:
        return text
    first = words[0].lower()
    if first in _COMMAND_VERBS:
        return text  # already correct, skip
    if len(first) < 3:
        return text  # too short to correct safely
    from core.spell import is_word
    if is_word(first):
        return text  # a real word ("how", "now", "who") is not a misspelled verb

    def _edit_distance_1(a: str, b: str) -> bool:
        if abs(len(a) - len(b)) > 1:
            return False
        if len(a) == len(b):
            # substitution or transposition
            diffs = [(i, x, y) for i, (x, y) in enumerate(zip(a, b)) if x != y]
            if len(diffs) == 1:
                return True  # one substitution
            if len(diffs) == 2:
                i, j = diffs[0][0], diffs[1][0]
                return j == i + 1 and a[i] == b[j] and a[j] == b[i]  # adjacent swap
            return False
        if len(a) > len(b):
            a, b = b, a
        return any(b[:i] + b[i+1:] == a for i in range(len(b)))

    for verb in _COMMAND_VERBS:
        if _edit_distance_1(first, verb):
            words[0] = verb
            return " ".join(words)
    return text


# Detects vscode intent in "open it in vscode" style
_IN_VSCODE_PATTERN = re.compile(
    r"\bin\s+(?:vs\s*code|vscode|code)\s*$",
    re.IGNORECASE,
)

# ── Intent extractor patterns ─────────────────────────────────────────────────
# Matches preamble clauses that carry context but wrap a real command.
# Each pattern: (context_group, command_group) — both may be None if not captured.

# "I'll be working on X today, <command>"
# "I'm going to work on X, <command>"
# Also matches Whisper no-apostrophe variants: "ill be", "im going to"
# Context clause ends at: ", <cmd_verb>", "so <cmd_verb>", "today so/and <cmd_verb>"
_WORKING_ON_RE = re.compile(
    r"^i(?:'?ll| will| am| m going to| plan to)\s+(?:be\s+)?"
    r"(?:work(?:ing)?|focus(?:ing)?|start(?:ing)?|continu(?:e|ing))\s+on\s+(?:the\s+)?"
    r"(.+?)"  # context: project/task name
    r"(?:\s+today)??"  # optional "today"
    r"(?:[,;]\s*|\s+so\s+|\s+and\s+)"  # separator
    r"(?:can\s+you\s+|could\s+you\s+|will\s+you\s+|please\s+)?"
    r"((?:open|close|run|launch|search|play|create|find|show|set|take|read|load|execute).+)$",
    re.IGNORECASE,
)

# "just a heads up / by the way — <context>, also <command>"
# Note: "since we're on the topic" is excluded — it has no context clause, just command
_HEADS_UP_RE = re.compile(
    r"^(?:just\s+(?:a\s+)?(?:heads?\s+up|so\s+you\s+know|fyi|to\s+let\s+you\s+know)"
    r"|by\s+the\s+way"
    r"|also[,\s]|oh\s+and[,\s])"
    r"[,\s]+(.+?)(?:[,;]\s*(?:also\s+|and\s+)?(.+))?$",
    re.IGNORECASE,
)

# "today I want to / today let's <command>" — no context, just softened command
_TODAY_RE = re.compile(
    r"^(?:today\s+(?:i\s+(?:want|need|would\s+like)\s+(?:to\s+|you\s+to\s+)"
    r"|let(?:'s|\s+us)\s+|we\s+(?:should|need\s+to)\s+)|"
    r"right\s+now\s+(?:i\s+(?:want|need)\s+(?:to\s+)?|(?:can\s+you\s+)?)|"
    r"quickly[,\s]+)(.+)$",
    re.IGNORECASE,
)

# Connector words that join context clause to command clause
_CONTEXT_CONNECTORS = re.compile(
    r"[,;]\s*(?:so\s+(?:can\s+you\s+|could\s+you\s+|will\s+you\s+|please\s+)?|"
    r"(?:can|could|will|would)\s+you\s+(?:please\s+)?|"
    r"also\s+|and\s+(?:also\s+)?|please\s+)",
    re.IGNORECASE,
)


def extract_intent(text: str) -> tuple[str, Optional[str]]:
    """
    Split a compound sentence into (command, context_info).

    Returns:
        (command, context) where:
          - command is the actionable part to route through NOVA
          - context is the informational part to save (or None)

    Examples:
        "I'll be working on Nova today, open nova folder"
          → ("open nova folder", "working on Nova today")

        "just a heads up I moved internship to desktop, open it"
          → ("open it", "I moved internship to desktop")

        "quickly open chrome"
          → ("open chrome", None)

        "open nova folder"
          → ("open nova folder", None)   ← no change, pass through
    """
    stripped = text.strip()

    # Pattern 1: "I'll be working on X [, command]"
    m = _WORKING_ON_RE.match(stripped)
    if m:
        context_part = m.group(1).strip() if m.group(1) else None
        command_part = m.group(2).strip() if m.group(2) else None
        if context_part and command_part:
            return command_part, f"working on {context_part}"
        elif context_part:
            # Pure context statement, no embedded command
            return stripped, f"working on {context_part}"

    # Pattern 2: "heads up / by the way [, context, command]"
    m = _HEADS_UP_RE.match(stripped)
    if m:
        context_part = m.group(1).strip() if m.group(1) else None
        command_part = m.group(2).strip() if m.group(2) else None
        if context_part and command_part:
            return command_part, context_part
        elif context_part:
            return stripped, context_part

    # Pattern 3: "today I want to / right now / quickly <command>"
    m = _TODAY_RE.match(stripped)
    if m and m.group(1):
        return m.group(1).strip(), None

    # Pattern 4: generic "context clause, command clause" split on connector
    # Only fires when the text is long enough to suggest a preamble
    if len(stripped) > 40 and _CONTEXT_CONNECTORS.search(stripped):
        parts = _CONTEXT_CONNECTORS.split(stripped, maxsplit=1)
        if len(parts) == 2:
            left, right = parts[0].strip(), parts[1].strip()
            # Left is context if it doesn't look like a command by itself
            _CMD_STARTERS = re.compile(
                r"^(?:open|close|search|play|create|delete|move|launch|run|set|"
                r"take|lock|shutdown|restart|list|show|find|save|load|research|"
                r"read|clear|forget|remember|note)\b",
                re.IGNORECASE,
            )
            if not _CMD_STARTERS.match(left) and _CMD_STARTERS.match(right):
                return right, left

    return stripped, None


def preprocess(text: str, context_manager=None) -> str:
    """
    Normalize a raw user input string.

    Args:
        text: Raw input from the user.
        context_manager: ContextManager instance for pronoun resolution (optional).

    Returns:
        Cleaned, normalized string ready for regex matching or LLM routing.
    """
    if not text or not text.strip():
        return text

    result = text.strip()

    # 0. Intent extraction — strip context preamble, save it to memory/graph
    # Only runs on longer inputs to avoid false splits on short commands
    if len(result) > 25:
        clean_cmd, context_info = extract_intent(result)
        if context_info and clean_cmd != result:
            logger.debug(f"Intent extracted: context='{context_info[:60]}' cmd='{clean_cmd[:60]}'")
            result = clean_cmd
            # Save extracted context asynchronously — never blocks
            _save_extracted_context(context_info)

    # 1. Strip politeness wrappers
    result = _POLITENESS_PREFIX.sub("", result).strip()
    result = _POLITENESS_SUFFIX.sub("", result).strip()
    from core.casual import strip_fillers
    result = strip_fillers(result)

    # 1b. Correct first-word verb typos from Whisper (e.g. "oprn" → "open")
    corrected = _correct_verb_typo(result)
    if corrected != result:
        logger.debug(f"Verb typo corrected: '{result}' → '{corrected}'")
        result = corrected

    # 2. Resolve pronoun references ("open it", "make file in it", etc.)
    if context_manager is not None:
        resolved = _resolve_pronoun(result, context_manager)
        if resolved and resolved != result:
            logger.debug(f"Pronoun resolved: '{result}' → '{resolved}'")
            result = resolved

    # 3. Normalize hyphens/underscores to spaces in name-like tokens
    # Only applies to tokens that look like folder/file names (not URLs or paths)
    if not re.match(r'^(?:[a-zA-Z]:[/\\]|/|~/)', result) and "://" not in result:
        result = _normalize_name_separators(result)

    logger.debug(f"Preprocessed: '{text}' → '{result}'")
    return result


def _save_extracted_context(context_info: str) -> None:
    """
    Save extracted context to session memory, context graph, and — if the
    context encodes a structured action (location update, preference) — dispatch
    that action directly so learned_locations.json / config actually gets updated.
    Fire-and-forget, never blocks the command pipeline.
    """
    def _save():
        try:
            from core.session_memory import remember
            from core import context_graph as cg

            # Always save as plain text context
            remember(context_info, memory_type="context")

            # Update context graph focus if a project is mentioned
            hint = cg.infer_focus_from_path(context_info)
            if hint:
                cg.update_focus(hint)

            # Try to dispatch the context as a structured action —
            # e.g. "I moved internship to desktop" → MEMORY_OP locations update
            # This is what actually writes learned_locations.json
            try:
                from core.commander import _build_patterns, _try_local_match
                patterns = _build_patterns()
                intent = _try_local_match(context_info, patterns)
                if intent and intent.get("action") in (
                    "MEMORY_OP", "SESSION_MEMORY",
                ):
                    # Lazy import to avoid circular — commander imports preprocessor
                    import core.commander as _cmd_mod
                    # Only dispatch if a Commander singleton exists (NOVA is running)
                    commander = getattr(_cmd_mod, "_active_commander", None)
                    if commander is not None:
                        result = commander._dispatch(intent, context_info)
                        logger.debug(
                            f"Context action dispatched: {intent['action']} → "
                            f"{'ok' if result.success else 'fail'}: {result.message[:60]}"
                        )
            except Exception as e:
                logger.debug(f"Context action dispatch skipped: {e}")

        except Exception as e:
            logger.debug(f"_save_extracted_context error: {e}")

    import threading
    threading.Thread(target=_save, daemon=True, name="ctx-save").start()


def _resolve_pronoun(text: str, context_manager) -> Optional[str]:
    """
    Replace pronoun references with the actual target from recent context.

    Handles two forms:
      - "open it" / "show that"  → full replacement
      - "make file in it" / "create folder inside that" → inline substitution
    """
    # Form 1: simple "open it" / "show that folder"
    match = _IT_THAT_PATTERN.match(text)
    if not match:
        # Form 2: subject pronoun — "research on it", "tell me more about that"
        # Replaces "it/that" with the subject of the last command.
        # Guard: skip if this looks like a conversational continuation ("explain more about this").
        if _SUBJECT_IT_PATTERN.search(text) and not _SUBJECT_MORE_GUARD.search(text):
            subject = context_manager.get_last_subject() if hasattr(context_manager, "get_last_subject") else ""
            if subject:
                def _sub_subject(m):
                    before = text[: m.start()].rstrip()
                    if before:
                        return before + " " + subject
                    # Whole text matched (e.g. "research it") — verb is inside the match
                    # Extract the verb from the match and keep it
                    verb_match = re.match(
                        r"^(\w+(?:\s+\w+)*?)\s+(?:it|that|this|the\s+\w+)\s*$",
                        m.group(0), re.IGNORECASE,
                    )
                    verb = verb_match.group(1) if verb_match else ""
                    return (verb + " " + subject).strip()
                replaced = _SUBJECT_IT_PATTERN.sub(_sub_subject, text).strip()
                if replaced != text:
                    logger.debug(f"Subject pronoun resolved: '{text}' -> '{replaced}'")
                    return replaced

        # Form 3: inline location pronoun — "make file in it", "create folder inside that"
        inline = _INLINE_IT_PATTERN.search(text)
        if not inline:
            return None
        path = _get_last_folder(context_manager)
        if not path:
            return None
        replaced = _INLINE_IT_PATTERN.sub(f"in {path}", text).strip()
        return replaced if replaced != text else None

    verb = match.group(1).strip().lower()
    wants_vscode = bool(_IN_VSCODE_PATTERN.search(text))

    path = _get_last_folder(context_manager)
    if not path:
        return None

    if wants_vscode:
        return f"open {path} in vscode"
    elif verb in ("open", "launch", "go to", "show"):
        return f"open {path}"
    else:
        return f"{verb} {path}"


def _get_last_folder(context_manager) -> Optional[str]:
    """Return the path/name from the most recent folder/file action in context."""
    try:
        recent = context_manager.get_recent(5)
    except Exception:
        return None

    resolvable_actions = {
        "OPEN_FOLDER", "OPEN_IN_VSCODE", "FIND_FOLDER",
        "OPEN_FILE", "OPEN_APP", "CREATE_FOLDER",
    }

    for entry in reversed(recent):
        if getattr(entry, "action", "") not in resolvable_actions:
            continue
        result_msg = getattr(entry, "result_message", "") or ""
        path = _extract_path_from_message(result_msg)
        if path:
            return path

    return None


def _extract_path_from_message(message: str) -> Optional[str]:
    """
    Pull a path or name out of a CommandResult message string.
    e.g. "Opened folder: C:/projects/NOVA" → "C:/projects/NOVA"
         "Found: C:/games/Ravenfield"       → "C:/games/Ravenfield"
         "Opened internship"                → "internship"
    """
    # Absolute path pattern
    abs_match = re.search(r'(?:[A-Za-z]:[/\\]|(?<![\w.])/(?:home|mnt|tmp|media)/|~/)[^,]+?(?=$|[,;]|\s\(|\s(?:→|->)\s)', message)
    if abs_match:
        return abs_match.group(0).rstrip(".,;:")

    # "Opened X" / "Found X" / "Created X" style messages
    label_match = re.search(
        r'(?:Opened|Found|Created|Launched|Opened in VS Code)[:\s]+(.+)',
        message, re.IGNORECASE
    )
    if label_match:
        return label_match.group(1).strip().rstrip(".,;:")

    return None


def _normalize_name_separators(text: str) -> str:
    """
    Unify hyphens and underscores in name-like tokens to spaces so that
    'claude-automations', 'claude_automations', and 'claude automations'
    all resolve the same way in memory lookups.

    Only applies to tokens that are clearly name-like (no slashes, no dots
    that look like file extensions or domain names).
    """
    # Split into tokens, normalize separators only in name-like tokens
    tokens = text.split()
    normalized = []
    for tok in tokens:
        # Skip tokens that look like paths, URLs, or file extensions
        if "/" in tok or "\\" in tok or "://" in tok:
            normalized.append(tok)
            continue
        # Skip tokens with dots that look like domains or filenames (e.g. github.com, notes.txt)
        if re.search(r'\.[a-z]{2,4}$', tok, re.IGNORECASE):
            normalized.append(tok)
            continue
        # Replace hyphens with spaces in name tokens (underscores are kept:
        # "old_stuff" is almost always a literal file/folder name)
        tok = tok.replace("-", " ")
        normalized.append(tok)

    result = " ".join(normalized)
    # Collapse any double spaces created by the substitution
    return re.sub(r"  +", " ", result).strip()
