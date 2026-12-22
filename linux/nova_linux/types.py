"""Shared value types for NOVA Linux."""

from dataclasses import dataclass, field
from enum import Enum


class Risk(str, Enum):
    """How an action must be treated before it runs."""

    SAFE = "safe"
    CONFIRM = "confirm"   # ask the user first
    BLOCK = "block"       # never run


@dataclass(frozen=True)
class Action:
    """One thing NOVA can do. `source` records which tier produced it."""

    name: str
    params: dict = field(default_factory=dict)
    source: str = "plan"


@dataclass(frozen=True)
class Decision:
    """Outcome of a risk check. `guard` means: run the close-guard around this action."""

    risk: Risk
    reason: str = ""
    guard: bool = False
