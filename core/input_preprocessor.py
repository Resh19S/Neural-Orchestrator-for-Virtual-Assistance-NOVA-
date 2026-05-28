"""
Input Preprocessor
Normalizes raw user input before regex matching or LLM routing.

Handles:
  - Politeness wrapper stripping ("can you", "could you please", "thanks")
  - Pronoun resolution ("open it", "open that") from recent context
  - Hyphen/underscore/space unification in potential folder/app names
  - Filler word removal at sentence boundaries
"""

import re
import logging
from typing import Optional

logger = logging.getLogger(__name__)

# Politeness prefixes to strip from the start of commands
_POLITENESS_PREFIX = re.compile(
    r"^(?:(?:can|could|would|will)\s+you\s+(?:please\s+)?|"
    r"please\s+|"
    r"hey(?:\s+nova)?,?\s+|"
    r"nova,?\s+)",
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

# Subject pronoun: "research on it", "search it", "tell me more about that", "summarise it"
# The whole trailing reference is replaced with the last subject
_SUBJECT_IT_PATTERN = re.compile(
    r"\b(?:on|about|regarding|for|of)\s+(it|that|this|the\s+(?:topic|subject|thing|one))\s*$"
    r"|^(?:search(?:\s+for)?|google|look\s+up|research|summarise|summarize|explain|"
    r"tell\s+me\s+(?:more\s+)?about|look\s+into|find\s+out\s+about|read\s+about|more\s+on)\s+"
    r"(it|that|this|the\s+(?:topic|subject|thing|same\s+topic))\s*$",
    re.IGNORECASE,
)

# Detects vscode intent in "open it in vscode" style
_IN_VSCODE_PATTERN = re.compile(
    r"\bin\s+(?:vs\s*code|vscode|code)\s*$",
    re.IGNORECASE,
)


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

    # 1. Strip politeness wrappers
    result = _POLITENESS_PREFIX.sub("", result).strip()
    result = _POLITENESS_SUFFIX.sub("", result).strip()

    # 2. Resolve pronoun references ("open it", "make file in it", etc.)
    if context_manager is not None:
        resolved = _resolve_pronoun(result, context_manager)
        if resolved and resolved != result:
            logger.debug(f"Pronoun resolved: '{result}' → '{resolved}'")
            result = resolved

    # 3. Normalize hyphens/underscores to spaces in name-like tokens
    # Only applies to tokens that look like folder/file names (not URLs or paths)
    if not re.match(r'^[a-zA-Z]:[/\\]', result) and "://" not in result:
        result = _normalize_name_separators(result)

    logger.debug(f"Preprocessed: '{text}' → '{result}'")
    return result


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
        # Replaces "it/that" with the subject of the last command
        if _SUBJECT_IT_PATTERN.search(text):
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
    abs_match = re.search(r'[A-Za-z]:[/\\][^\s,]+', message)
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
        # Replace hyphens and underscores with spaces in name tokens
        tok = tok.replace("-", " ").replace("_", " ")
        normalized.append(tok)

    result = " ".join(normalized)
    # Collapse any double spaces created by the substitution
    return re.sub(r"  +", " ", result).strip()
