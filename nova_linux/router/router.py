"""Brain layer: try cheap tiers first (pattern, then semantic, then LLM)."""

import dataclasses
import logging
from typing import Callable, Optional, Sequence

from nova_linux.router import patterns
from nova_linux.types import Action

logger = logging.getLogger(__name__)

Tier = Callable[[str], Optional[Action]]


class Router:
    """Runs tiers in order and returns the first Action produced.

    A tier that raises is logged and skipped, so a broken model tier
    never takes down the fast path.
    """

    def __init__(self, tiers: Optional[Sequence[tuple[str, Tier]]] = None):
        self.tiers: list[tuple[str, Tier]] = list(tiers) if tiers is not None else [("pattern", patterns.match)]

    def route(self, text: str) -> Optional[Action]:
        for name, tier in self.tiers:
            try:
                action = tier(text)
            except Exception as exc:  # noqa: BLE001 - tiers are pluggable
                logger.warning("router tier %s failed: %s", name, exc)
                continue
            if action is not None:
                return dataclasses.replace(action, source=name)
        return None
