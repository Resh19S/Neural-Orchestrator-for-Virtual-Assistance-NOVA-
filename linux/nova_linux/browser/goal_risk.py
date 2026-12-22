"""Risk check for a whole browser goal before it is handed to a browser agent.

Once a goal is handed off, NOVA cannot vet each click the browser agent makes,
so the check happens here, on the goal text, in plain code (not an LLM prompt).
It errs towards asking: a goal that mentions a risky thing at all, even
"don't buy anything", asks for confirmation. A false alarm costs one "yes";
a missed one could send a message or spend money.
"""

import re
from dataclasses import dataclass

from nova_linux.types import Decision, Risk

# Category -> (what to tell the user, pattern). Order is the order shown to the user.
CATEGORIES: dict[str, tuple[str, re.Pattern]] = {
    "login": ("sign in or use your accounts", re.compile(
        r"\b(log\s?-?in|sign\s?-?in|sign\s?-?up|create\s+(?:an?\s+)?account|register|passwords?|"
        r"credentials?|2fa|otp|one[\s-]time\s+code|verification\s+code|"
        r"my\s+(?:e-?mail|inbox|gmail|account|orders?|bank|profile|messages|dms|cart|subscriptions?|bookings?))\b", re.I)),
    "payment": ("spend money", re.compile(
        r"\b(buy|purchas\w*|(?<!in\s)order(?!\s+(?:of|by)\b)|checkout|pay|payments?|card\s+details|credit\s+card|"
        r"subscribe|donate|booking|reserve|reservation|transfer\s+money|send\s+money|"
        r"book\s+(?:a|an|the|me|my|tickets?|flights?|hotels?|rooms?|tables?|appointments?|seats?))\b", re.I)),
    "message": ("send or post something as you", re.compile(
        r"\b(send|reply|respond|tweet|publish|upload|dm|"
        r"post\s+(?:a|an|it|this|that|on|to|my|the|in)|message\s+(?:him|her|them|my)|"
        r"e-?mail\s+(?:him|her|them|to)|comment\s+(?:on|that)|leave\s+a\s+(?:comment|review)|"
        r"write\s+a\s+review|share\s+(?:it|this|that|the|my)|like\s+(?:the|this|my|their)\s+post|"
        r"follow\s+(?:him|her|them|this|that|the)\s+(?:account|page|channel|user)|invite)\b", re.I)),
    "account_change": ("change or delete account data", re.compile(
        r"\b(delete|remove|cancel|unsubscribe|deactivate|close\s+my|change\s+(?:my\s+)?(?:password|settings|email|address)|"
        r"update\s+my|accept|decline)\b", re.I)),
    "submit": ("submit a form", re.compile(
        r"\b(submit|fill\s+(?:out|in)|apply\s+(?:for|to)|sign\s+(?:the|a)\s+petition|enter\s+my)\b", re.I)),
    "download": ("download or install files", re.compile(r"\b(download|install)\b", re.I)),
}


@dataclass(frozen=True)
class GoalRisk:
    """Result of checking one goal: the risky categories found, in display order."""

    categories: tuple[str, ...]

    @property
    def risky(self) -> bool:
        return bool(self.categories)

    def describe(self) -> str:
        return ", ".join(CATEGORIES[c][0] for c in self.categories)


def check_goal(goal: str) -> GoalRisk:
    """Find every risky category the goal text mentions."""
    return GoalRisk(tuple(name for name, (_, pat) in CATEGORIES.items() if pat.search(goal or "")))


def assess_goal(goal: str, planner_flag: str = "") -> Decision:
    """SAFE for read-only browsing, CONFIRM when the goal could log in, pay, post, change or submit.

    `planner_flag` lets the planner raise the risk with its own reason. It can
    only add a confirmation, never remove one the rules found.
    """
    if not (goal or "").strip():
        return Decision(Risk.BLOCK, "browser task without a goal")
    found = check_goal(goal)
    reasons = []
    if found.risky:
        reasons.append(f"the browser may need to {found.describe()}")
    if planner_flag:
        reasons.append(planner_flag)
    if reasons:
        return Decision(Risk.CONFIRM, f"'{goal}': " + "; ".join(reasons))
    return Decision(Risk.SAFE)
